"""Freeze the previous tail cohorts before requesting any of today's opening quotes."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
import json
import logging

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import opening_activity, opening_ceiling, opening_direction, opening_extremes
from finscope_market_data.overnight import morning_pool, morning_price_marks, opening_activity_shift, opening_liquidity
from finscope_market_data.overnight import morning_postclose_review as postclose
from finscope_market_data.overnight import opening_location_forward as location
from finscope_market_data.overnight import opening_resolution, opening_shape, opening_update as model
from finscope_market_data.overnight import opening_flat, opening_flat_history, opening_gap, opening_marks
from finscope_market_data.overnight import opening_persistence
from finscope_market_data.overnight import tail_selection_review as review
from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.source_comparison import on_time
from finscope_market_data.overnight.tail_selection import CUTOFFS, MIN_PEERS
from finscope_market_data.overnight.v2_evidence import exit_action, first_labels, read_panel

logger = logging.getLogger(__name__)
BATCH = 6
# The provider can publish a 09:35 timestamp while still revising that bar.
# Prepare the plan as before, but let the opening print settle before requesting it.
QUOTE_DELAY_SECONDS = 20


def bounds(day):
    return datetime.fromisoformat(f'{day}T{model.START}:03'), datetime.fromisoformat(f'{day}T{model.DEADLINE}')


def quote_start(day):
    return datetime.fromisoformat(f'{day}T{model.START}').replace(second=QUOTE_DELAY_SECONDS)


def plan_key(day):
    return f'opening|{day}'


def quote_key(day, code):
    return f'{plan_key(day)}|{code}'


def seal(value):
    return {**value, 'fingerprint': digest(value)}


def intact(value):
    return value.get('fingerprint') == digest({k: v for k, v in value.items() if k != 'fingerprint'})


def cohorts(db, day, *, priors=None):
    signal = previous_session(date.fromisoformat(day))
    if not signal:
        return {}
    keys = [(str(signal), c) for c in CUTOFFS]
    # At midnight no outcome from the session being predicted can enter the reference.
    prior = read_panel(db, datetime.fromisoformat(day), window_keys=keys)
    result = {}
    for key in keys:
        _, cutoff = key
        live = prior.get(key, [])
        if not live:
            continue
        raw = db.execute('SELECT payload FROM overnight_automation_job WHERE key=?',
                         (f'{signal}|TAIL|{cutoff}',)).fetchone()
        job = json.loads(raw[0])
        if job.get('mode') != 'TAIL_ENTRY' or not on_time(job, datetime.fromisoformat('T'.join(key))):
            continue
        family, rows = review.reference(db, key)
        if not rows or not review.reference_matches(family, rows, live):
            continue
        costs = {r['costBps'] for r in live}
        if len(costs) != 1:
            continue
        result[cutoff] = {'signalDate': str(signal), 'costBps': costs.pop(), 'family': family,
                          'rows': [{k: r[k] for k in ('code', 'name', 'reportId', 'expected')} for r in rows]}
    if priors is not None:
        priors.collect(day, result, prior)
    return result


def codes(cohorts):
    return sorted({r['code'] for group in cohorts.values() for r in group['rows']})


def sources_match(plan, groups, priors):
    if groups != plan['groups']:
        return False
    cohort = plan.get('cohortModel') or {}
    fusion = cohort.get('fusion') or {}
    if fusion and fusion.get('paired') != priors.paired_codes(plan['day']):
        return False
    for fit, values in ((cohort.get('balance'), priors.spreads), (cohort.get('confirmation'), priors.curves),
                        (fusion.get('spread'), priors.mixed_spreads), (fusion.get('curve'), priors.mixed_curves)):
        if fit:
            expected = {c: value for (day, c), value in values.items() if day == plan['day']}
            if fit['references'] != expected:
                return False
    return True


def read(db, key):
    row = db.execute('SELECT payload FROM overnight_automation_meta WHERE key=?', (key,)).fetchone()
    return json.loads(row[0]) if row else None


def valid_plan(plan, day, through):
    start, end = bounds(day)
    fit = plan['model']
    cohort = plan.get('cohortModel')
    balance = cohort.get('balance') if cohort else None
    confirmation = cohort.get('confirmation') if cohort else None
    fusion = cohort.get('fusion') if cohort else None
    rebound = cohort.get('rebound') if cohort else None
    persistence = cohort.get('persistence') if cohort else None
    gap = cohort.get('gap') if cohort else None
    flat = cohort.get('flat') if cohort else None
    extremes = plan.get('extremeModel')
    activity = plan.get('activityModel')
    typical = activity.get('typical') if activity else None
    shape = activity.get('shape') if activity else None
    resolution = shape.get('resolution') if isinstance(shape, dict) else None
    selection = plan.get('directionSelection')
    return (plan['version'] == model.VERSION and plan['origin'] == 'FORWARD' and plan['day'] == day
            and intact(plan) and start <= datetime.fromisoformat(plan['frozenAt']) < min(end, through)
            and ('quoteNotBefore' not in plan or plan['quoteNotBefore'] == quote_start(day).isoformat())
            and ('priceMarkVersion' not in plan or plan['priceMarkVersion'] == opening_marks.VERSION)
            and (balance is None or (balance.get('version') == opening_direction.BALANCED_VERSION
                 and balance.get('cohortId') == cohort['trainingId']))
            and (confirmation is None or (balance is not None
                 and confirmation.get('version') == opening_direction.CONFIRMED_VERSION
                 and confirmation.get('cohortId') == cohort['trainingId']))
            and (fusion is None or (confirmation is not None and isinstance(fusion.get('paired'), list)
                 and all(fusion.get(key, {}).get('version') == opening_direction.FUSED_VERSION
                         and fusion[key].get('cohortId') == cohort['trainingId']
                         and all(code in fusion[key].get('references', {}) for code in fusion['paired'])
                         for key in ('spread', 'curve'))))
            and (rebound is None or (fusion is not None
                 and opening_direction.valid_rebound(rebound, cohort['trainingId'])))
            and (persistence is None or (rebound is not None and opening_persistence.valid(
                 persistence, day, cohort['trainingId'], codes(plan['groups']))))
            and (gap is None or (persistence is not None and opening_gap.valid(
                 gap, day, codes(plan['groups']), cohort['trainingId'])))
            and (flat is None or (gap is not None and opening_flat.valid(flat, cohort)))
            and (typical is None or (cohort is not None and typical.get('version') == opening_activity.TYPICAL_VERSION
                 and typical.get('cohortId') == cohort['trainingId']))
            and (selection is None or (activity is not None and cohort is not None
                 and selection['field'] in opening_direction.available_fields(cohort, activity, fit)
                 and (selection['through'] is None or selection['through'] < day)))
            and (activity is None or (cohort is not None and activity.get('version') == opening_activity.VERSION
                 and activity.get('cohortId') == cohort['trainingId']))
            and (not activity or 'shape' not in activity
                 or opening_shape.valid(shape, activity, codes(plan['groups'])))
            and (not shape or 'resolution' not in shape
                 or opening_resolution.valid(resolution, cohort, shape))
            and (not resolution or 'flatHistory' not in resolution or opening_flat_history.valid(
                 resolution['flatHistory'], day, codes(plan['groups']), cohort['trainingId']))
            and (not resolution or 'activityShiftVersion' not in resolution
                 or ('flatHistory' in resolution and resolution['activityShiftVersion'] == opening_activity_shift.VERSION))
            and (not resolution or 'activityQuotaVersion' not in resolution
                 or ('activityShiftVersion' in resolution
                     and resolution['activityQuotaVersion'] == opening_liquidity.ACTIVITY_VERSION))
            and (not activity or 'ceiling' not in activity or (fit and fit.get('moveBlendVersion') == model.BLEND_VERSION
                 and activity['ceiling'] and activity['ceiling'] == opening_ceiling.freeze(plan['groups'], activity, gap)))
            and (extremes is None or (fit is not None and cohort is not None
                 and extremes.get('version') == opening_extremes.VERSION
                 and extremes.get('trainingId') == fit['trainingId']))
            and (cohort is None or (fit is not None and cohort['version'] == opening_direction.VERSION
                 and cohort['days'] == model.CALIBRATION_DAYS and cohort['start'] == fit['calibrationStart']
                 and cohort['through'] == fit['through']))
            and (fit is None or (fit.get('moveBlendVersion', model.BLEND_VERSION) == model.BLEND_VERSION
                 and fit['start'] <= fit['trainingThrough'] < fit['calibrationStart']
                 <= fit['through'] < day and fit['days'] >= model.TRAIN_DAYS + model.CALIBRATION_DAYS)))


def history_check(activity, code, bar, previous, *, replay_history=None):
    """Use the sealed plan. Only a separately labelled replay can supply missing flags."""
    resolution = activity['shape']['resolution']
    flags = resolution.get('flatHistory', replay_history)['references'][code]
    limits = activity.get('ceiling', {}).get('references', {}).get(code)
    return opening_flat_history.evaluate(flags, bar, limits, resolution['prior']['flatRate'], previous)


def activity_shift(activity, code, bar, score, previous):
    limits = activity.get('ceiling', {}).get('references', {}).get(code)
    return opening_activity_shift.predict(previous, bar, score, activity['references'].get(code), limits)


def _shape_forecasts(plan, code, bar, limits, values):
    activity = plan['activityModel']
    shape = activity['shape']
    score = opening_shape.score(shape, code, bar, limits)
    if score is not None:
        values[opening_shape.SCORE] = score
    resolution = shape.get('resolution')
    if not resolution:
        return
    values[opening_resolution.FIELD] = opening_resolution.predict(resolution, values['probability'], bar, score, limits)
    if 'flatHistory' not in resolution:
        return
    history = history_check(activity, code, bar, values[opening_resolution.FIELD])
    values[opening_flat_history.FIELD] = history[opening_flat_history.FIELD]
    if resolution.get('activityShiftVersion') != opening_activity_shift.VERSION:
        return
    shifted = activity_shift(activity, code, bar, score, values[opening_flat_history.FIELD])
    values[opening_activity_shift.FIELD] = shifted
    if resolution.get('activityQuotaVersion') == opening_liquidity.ACTIVITY_VERSION:
        gap = plan['cohortModel'].get('gap') or {}
        prior = gap.get('references', {}).get(code)
        values[opening_liquidity.SCORE] = opening_liquidity.score(
            shifted, bar, score, activity['references'].get(code), prior[1] if prior else None, limits)


def forecast(plan, code, bar):
    values = model.predict(plan['model'], bar)
    if plan.get('cohortModel'):
        values['cohortProbability'] = opening_direction.predict(plan['cohortModel'], bar)
        if plan['cohortModel'].get('balance'):
            values.update(opening_direction.horizon_probabilities(plan['cohortModel'], code, bar))
        if plan.get('activityModel'):
            values['activityProbability'] = opening_activity.predict(
                plan['activityModel'], code, bar, values['cohortProbability'])
            ceiling = plan['activityModel'].get('ceiling')
            if ceiling:
                values[opening_ceiling.FIELD] = opening_ceiling.predict(
                    ceiling['references'].get(code), bar, values[model.BLEND])
            if plan['activityModel'].get('shape'):
                limits = ceiling['references'].get(code) if ceiling else None
                _shape_forecasts(plan, code, bar, limits, values)
            typical = plan['activityModel'].get('typical')
            if typical:
                values[opening_direction.TYPICAL] = opening_activity.predict_typical(
                    typical, code, bar, values[opening_direction.COHORT])
    if plan.get('extremeModel'):
        values.update(opening_extremes.predict(plan['extremeModel'], bar))
    if plan.get('directionSelection'):
        values[opening_direction.BASE] = values['probability']
        values['probability'] = values[plan['directionSelection']['field']]
    return values


def verified_quote(plan, code, record, through):
    received = datetime.fromisoformat(record['receivedAt'])
    frozen = datetime.fromisoformat(record['frozenAt'])
    bar = MinuteBar.model_validate(record['bar'])
    _, end = bounds(plan['day'])
    # Old forward plans only recorded receipt time. Keep those seals verifiable.
    if 'quoteNotBefore' in plan or 'requestedAt' in record:
        try:
            requested = datetime.fromisoformat(record.get('requestedAt', ''))
            if not max(quote_start(plan['day']), datetime.fromisoformat(plan['frozenAt'])) <= requested <= received:
                return False
        except (TypeError, ValueError):
            return False
    if (record['source'] not in ('EASTMONEY_5M_RAW', 'SINA_5M_RAW')
            or not datetime.fromisoformat(plan['frozenAt']) <= received <= frozen < min(through, end)
            or not model.usable(bar, plan['day'], model.START) or record['planId'] != plan['fingerprint']
            or record['code'] != code or not intact(record)):
        return False
    values = forecast(plan, code, bar)
    optional = (*opening_direction.FIELDS, *opening_extremes.FIELDS, opening_shape.SCORE, opening_resolution.FIELD,
                opening_flat_history.FIELD, opening_activity_shift.FIELD, opening_liquidity.SCORE)
    if any((k in record) != (k in values) for k in optional):
        return False
    return all(type(record.get(k)) in (int, float) and abs(record[k] - v) <= 1.e-12 for k, v in values.items())


def exit_price(entry, net, cost):
    return entry * (1 + net + cost / 10000)


def _calibration_day(db, trade, through, groups, plan, priors, by_cutoff):
    # Each list can have a different entry price and fee. Reconcile raw exits first.
    exits = {}
    for cutoff, group in groups.items():
        for candidate in group['rows']:
            labels = {'id': candidate['reportId'], 'targetDate': trade}
            prices = {}
            outcomes = first_labels(db, labels, through, entry_prices=prices)
            entry = prices.get(model.TARGET)
            if model.TARGET not in outcomes or not entry or entry <= 0:
                continue
            close = exit_price(entry, outcomes[model.TARGET][1], group['costBps'])
            if close > 0:
                exits.setdefault(candidate['code'], {})[cutoff] = close

    # Some read-only research snapshots predate corporate-action verification.
    has_actions = exits and db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='overnight_action_verification'").fetchone()
    rows, votes = [], {}
    for code, closes in exits.items():
        quote = None
        if plan and plan['model']:
            quote = read(db, quote_key(trade, code))
            if not quote or not verified_quote(plan, code, quote, through):
                continue
            first = MinuteBar.model_validate(quote['bar'])
        else:
            first = model.archived_open(db, code, trade)
        if not first:
            continue
        moves = {round(close / first.close - 1, 12) for close in closes.values()}
        if len(moves) != 1:
            # Neither list should influence calibration or model choice on a disputed label.
            continue
        action = exit_action(db, code, trade, through)[0] if has_actions else 'UNKNOWN'
        if action == 'EX_DATE':
            continue
        move = moves.pop()
        rows.append((trade, code, model.features(first), move))
        position = opening_direction.opening_position(first)
        if position is not None:
            priors.opening_positions[trade, code] = position
        if by_cutoff is not None and action == 'VERIFIED' and quote and opening_direction.BASE in quote:
            probabilities = {k: quote[k] for k in opening_direction.FIELDS if k in quote}
            votes[code] = (trade, code, move, probabilities)

    # Keep each list's own order and eligibility. A sole valid exit must not vote on both lists.
    if votes:
        for cutoff, group in groups.items():
            for candidate in group['rows']:
                code = candidate['code']
                if code in votes and cutoff in exits[code]:
                    by_cutoff.setdefault(cutoff, []).append(votes[code])
    return rows


def calibration(db, day, *, minimum_days=model.CALIBRATION_DAYS, by_cutoff=None, priors=None):
    """Use actual past candidate lists, not the pre-selection returns of today's winners."""
    if priors is None:
        priors = opening_direction.HorizonInputs()
    cursor = date.fromisoformat(day)
    through = datetime.fromisoformat(day)
    sessions = []
    for _ in range(60):
        cursor = previous_session(cursor)
        if not cursor:
            break
        trade = str(cursor)
        groups = cohorts(db, trade, priors=priors)
        plan = read(db, plan_key(trade))
        if plan and (not valid_plan(plan, trade, through) or not sources_match(plan, groups, priors)):
            continue
        rows = _calibration_day(db, trade, through, groups, plan, priors, by_cutoff)
        if len(rows) >= MIN_PEERS:
            sessions.append(rows)
            if len(sessions) == model.CALIBRATION_DAYS:
                break
    return [row for batch in sessions for row in batch] if len(sessions) >= minimum_days else []


def fit_cohort(db, day, names, holdout, priors, history, *, minimum_days=model.CALIBRATION_DAYS):
    cohort = opening_direction.fit(holdout, day, minimum_days=minimum_days, priors=priors, history=history)
    if cohort and cohort.get('persistence'):
        cohort['gap'] = opening_gap.freeze(db, day, names, cohort['trainingId'])
    return cohort


def prepare(db, day):
    priors = opening_direction.HorizonInputs()
    groups = cohorts(db, day, priors=priors)
    names = codes(groups)
    by_cutoff = {}
    holdout = calibration(db, day, by_cutoff=by_cutoff, priors=priors) if len(names) >= MIN_PEERS else []
    fit = None
    if holdout:
        split = min(r[0] for r in holdout)
        # Read once. Keep the original training split, including its 180-day lookback.
        history = list(model.history(db, names, day, start=model.history_start(split)))
        training = [row for row in history if row[0] < split]
        fit = model.fit(training + holdout, day)
    plan = {'version': model.VERSION, 'day': day, 'groups': groups, 'model': fit}
    if fit:
        plan['cohortModel'] = fit_cohort(db, day, names, holdout, priors, history)
        if plan['cohortModel']:
            plan['activityModel'] = opening_activity.fit(db, holdout, names, day, plan['cohortModel'])
            if plan['activityModel']:
                resolution = plan['activityModel'].get('shape', {}).get('resolution')
                if resolution:
                    moves = ((d, c, y) for d, c, _, y in history)
                    resolution['flatHistory'] = opening_flat_history.freeze(
                        day, names, moves, plan['cohortModel']['trainingId'])
                    resolution['activityShiftVersion'] = opening_activity_shift.VERSION
                    resolution['activityQuotaVersion'] = opening_liquidity.ACTIVITY_VERSION
                ceiling = opening_ceiling.freeze(groups, plan['activityModel'], plan['cohortModel'].get('gap'))
                if ceiling:
                    plan['activityModel']['ceiling'] = ceiling
                forward = {}
                for cutoff in CUTOFFS:
                    for row in by_cutoff.get(cutoff, ()):
                        forward.setdefault(row[:2], row)
                plan['directionSelection'] = opening_direction.select(
                    forward.values(), day, by_cutoff=by_cutoff,
                    fields=opening_direction.available_fields(plan['cohortModel'], plan['activityModel'], fit))
            plan['extremeModel'] = opening_extremes.fit(training + holdout, day)
    return plan


def snapshot(plan, code, bar, source, requested, received, frozen):
    return seal({'planId': plan['fingerprint'], 'code': code, 'source': source,
                 'requestedAt': requested.isoformat(), 'receivedAt': received.isoformat(), 'frozenAt': frozen.isoformat(),
                 'bar': bar.model_dump(mode='json'), **forecast(plan, code, bar)})


class OpeningWindow:
    def __init__(self, service, store):
        self.service = service
        self.store = store
        self.attempts = {}
        self.day = None
        self.complete = False
        self.location_day = None

    @staticmethod
    def _pending_exit(db, identifier, code, cutoff, due, now, *, needs_mark):
        result = db.execute('SELECT payload FROM overnight_prediction WHERE id=?', (identifier,)).fetchone()
        if not result:
            return None
        report = json.loads(result[0])
        request = report.get('request')
        if (report.get('targetDate') != str(now.date()) or report.get('instrumentCode') != code
                or report.get('id') != identifier or report.get('cutoff') != cutoff
                or report.get('signalDate') != str(previous_session(now.date())) or report.get('mode') != 'TAIL_ENTRY'
                or report.get('evidenceKind') != 'FORWARD' or not isinstance(request, dict)
                or any(request.get(k) != report[k] for k in ('instrumentCode', 'mode', 'cutoff', 'signalDate'))
                or (not needs_mark and model.TARGET in first_labels(db, report, now))):
            return None
        # Count actual post-maturity fetches, not cached recomputations or pre-open retries.
        attempts, last = db.execute('''SELECT COUNT(*), MAX(observed_at) FROM overnight_outcome
            WHERE prediction_id=? AND observed_at BETWEEN ? AND ?
            AND json_extract(payload,'$.quoteRefreshAt')>=?''',
            (identifier, due.isoformat(), now.isoformat(), due.isoformat())).fetchone()
        if attempts >= 3 or (last and now - datetime.fromisoformat(last) < timedelta(minutes=2)):
            return None
        return attempts, report

    @staticmethod
    def _opening_exits(db, day, now):
        plan = read(db, plan_key(day))
        if not plan or not plan.get('model') or not valid_plan(plan, day, now):
            return {}
        needs_mark = {}
        for code in codes(plan['groups']):
            try:
                record = read(db, quote_key(day, code))
                if record and verified_quote(plan, code, record, now):
                    needs_mark[code] = 'priceMarkVersion' in plan and not db.execute(
                        'SELECT 1 FROM overnight_automation_meta WHERE key=?',
                        (opening_marks.key(day, code),)).fetchone()
            except (KeyError, ValueError, TypeError):
                logger.warning('Invalid frozen opening quote for %s on %s', code, day, exc_info=True)
        return {(row['reportId'], row['code'], cut): needs_mark[row['code']]
                for cut, group in plan['groups'].items() for row in group['rows'] if row['code'] in needs_mark}

    @staticmethod
    def _add_mark_targets(db, targets, day, cohorts, price_key):
        for cut, pool in cohorts.items():
            for row in pool['rows']:
                code = row['code']
                if not db.execute('SELECT 1 FROM overnight_automation_meta WHERE key=?',
                                  (price_key(day, code),)).fetchone():
                    targets[row['reportId'], code, cut] = True

    def pending_exits(self, now):
        """All comparisons share each report's retry budget, even without a 09:35 quote."""
        day = str(now.date())
        due, end = opening_marks.bounds(day)
        if not due <= now < end:
            return []
        with self.service.store.connect() as db:
            db.execute('BEGIN')
            try:
                targets = self._opening_exits(db, day, now)
            except (AttributeError, KeyError, TypeError, ValueError):
                logger.warning('Invalid opening plan for %s', day, exc_info=True)
                targets = {}
            self._add_mark_targets(db, targets, day, morning_pool.price_cohorts(db, now), morning_price_marks.key)
            extra = postclose.cohorts(db, self.service.store.path, now)
            self._add_mark_targets(db, targets, day, extra, postclose.key)
            pending = []
            for (identifier, code, cut), needed in targets.items():
                try:
                    result = self._pending_exit(db, identifier, code, cut, due, now, needs_mark=needed)
                except (AttributeError, KeyError, TypeError, ValueError):
                    logger.warning('Invalid exit report for %s on %s at %s', code, day, cut, exc_info=True)
                    continue
                if result:
                    pending.append(result)
            return [report for _, report in sorted(pending, key=lambda item: item[0])]

    def freeze_marks(self, requested, fresh):
        """Only fresh settlement responses can supply a mark, including during a priority retry delay."""
        day = str(requested.date())
        start, end = opening_marks.bounds(day)
        if not start <= requested < end:
            return
        try:
            self._freeze_opening_marks(day, requested, end, fresh)
        except (AttributeError, KeyError, TypeError, ValueError):
            logger.warning('Invalid opening plan for %s', day, exc_info=True)
        extra = {}
        try:
            with self.service.store.connect() as db:
                db.execute('BEGIN')
                cohorts = morning_pool.price_cohorts(db, requested)
                extra = postclose.cohorts(db, self.service.store.path, requested)
            morning_price_marks.capture(self.store, self.service.clock, requested, fresh, cohorts)
        except Exception:
            logger.exception('Could not freeze the opening-to-ten price comparison on %s', day)
        try:
            if extra:
                morning_price_marks.capture(self.store, self.service.clock, requested, fresh, extra,
                                            price_key=postclose.key)
        except Exception:
            logger.exception('Could not freeze the post-close comparison on %s', day)

    def _freeze_opening_marks(self, day, requested, end, fresh):
        plan = self.store.get(plan_key(day))
        if not plan or not plan.get('priceMarkVersion') or not valid_plan(plan, day, requested):
            return
        names = set(codes(plan['groups']))
        for code, batch in fresh.items():
            if code not in names:
                continue
            try:
                bar = opening_marks.target(batch, day)
                quote = self.store.get(quote_key(day, code))
                if bar and quote and verified_quote(plan, code, quote, requested):
                    self.store.freeze_window(opening_marks.key(day, code), self.service.clock, requested, end,
                        lambda at: opening_marks.snapshot(quote, bar, batch.source, requested, at))
            except (KeyError, TypeError, ValueError):
                logger.warning('Invalid opening mark for %s on %s', code, day, exc_info=True)

    def _fetch(self, plan, code, start, end):
        clock = self.service.clock
        requested = clock()
        if not max(start, datetime.fromisoformat(plan['frozenAt'])) <= requested < end:
            return
        try:
            bars = self.service.provider.fetch(code, requested)
            received = clock()
            if not requested <= received < end:
                return
            matching = [bar for bar in bars if bar.ended_at == start.replace(second=0)]
            if len(matching) != 1 or not model.usable(matching[0], plan['day'], model.START):
                return
            if bars.source not in ('EASTMONEY_5M_RAW', 'SINA_5M_RAW'):
                return
            self.store.freeze_window(quote_key(plan['day'], code), clock, received, end,
                lambda at: snapshot(plan, code, matching[0], bars.source, requested, received, at))
        except Exception:
            logger.exception('Could not freeze opening update for %s on %s', code, plan['day'])

    def _reserve_location(self, day, now, start, end):
        if self.location_day == day:
            return
        with self.service.store.connect() as db:
            db.execute('BEGIN')
            plan = read(db, plan_key(day))
            if (not plan or not plan.get('model') or not valid_plan(plan, day, now)
                    or read(db, location.key(day)) is not None):
                self.location_day = day
                return
            quotes = {}
            for code in codes(plan['groups']):
                quote = read(db, quote_key(day, code))
                if quote is None:
                    continue
                if not verified_quote(plan, code, quote, now):
                    return
                quotes[code] = quote
            if not quotes or any(opening_liquidity.SCORE not in q for q in quotes.values()):
                self.location_day = day
                return
            prior = location.history(db, day, quotes)
        value = location.reserve(plan, quotes, prior)
        if value:
            self.store.freeze_window(location.key(day), self.service.clock, start, end,
                                     lambda at: seal({**value, 'frozenAt': at.isoformat()}))
        self.location_day = day

    def tick(self, now):
        day = str(now.date())
        ready, deadline = location.bounds(day)
        if ready <= now < deadline:
            try:
                self._reserve_location(day, now, ready, deadline)
            except Exception:
                logger.exception('Could not freeze opening location study on %s', day)
            return
        start, end = bounds(day)
        if not start <= now < end or (day == self.day and self.complete):
            return
        if self.day != day:
            self.day = day
            self.attempts.clear()
            self.complete = False
        earliest = quote_start(day)
        plan = self.store.get(plan_key(day))
        if plan is None:
            with self.service.store.connect() as db:
                db.execute('BEGIN')
                value = prepare(db, day)
            plan = self.store.freeze_window(plan_key(day), self.service.clock, start, end,
                lambda at: seal({**value, 'origin': 'FORWARD', 'frozenAt': at.isoformat(),
                                 'quoteNotBefore': earliest.isoformat(), 'priceMarkVersion': opening_marks.VERSION}))
        if not plan or not plan.get('model'):
            self.complete = bool(plan)
            return
        if (not intact(plan) or plan['day'] != day or plan['version'] != model.VERSION
                or plan['origin'] != 'FORWARD' or not start <= datetime.fromisoformat(plan['frozenAt']) < end
                or ('quoteNotBefore' in plan and plan['quoteNotBefore'] != earliest.isoformat())):
            raise ValueError('Opening plan mismatch')
        if not earliest <= self.service.clock() < end:
            return
        with self.service.store.connect() as db:
            existing = {k for k, in db.execute('SELECT key FROM overnight_automation_meta WHERE key GLOB ?',
                                               (quote_key(day, '*'),))}
        pending = [code for code in codes(plan['groups']) if quote_key(day, code) not in existing
                   and self.attempts.get(code, 0) < 3]
        # Rotate failures behind untried names. Existing records survive retries and restarts.
        pending.sort(key=lambda code: self.attempts.get(code, 0))
        if not pending:
            self.complete = True
            return
        with ThreadPoolExecutor(max_workers=3, thread_name_prefix='overnight-opening') as pool:
            for code in pending[:BATCH]:
                self.attempts[code] = self.attempts.get(code, 0) + 1
                pool.submit(self._fetch, plan, code, earliest, end)
