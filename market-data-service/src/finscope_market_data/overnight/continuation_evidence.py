"""Use last week's sealed panel and only feature vectors verifiable against the original forecast."""
from collections import OrderedDict
from datetime import date, timedelta
import gzip
import hashlib
import io
import json
import logging
import math
from threading import Lock

from finscope_market_data.overnight import continuation, morning_move, regime_evidence, regime_model
from finscope_market_data.overnight.direction_dataset import FEATURES, direction_features
from finscope_market_data.overnight.engine import group_bars, input_fingerprint
from finscope_market_data.overnight.joint_dataset import JointProfile
from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.v2_evidence import FAMILIES

logger = logging.getLogger(__name__)
_TRAINING = Lock()
_MODELS = OrderedDict()


def training_panel(raw, holding, *, include_open=False):
    """Read joint_worker's first two arrays, one JSON object at a time, in joint_store's compact format."""
    panel = {'tradeRows': [], 'directionRows': []}
    decoder = json.JSONDecoder()
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        buffer, offset = '', 0

        def refill():
            nonlocal buffer, offset
            # Each object is a single security/session. Bound retries on malformed JSON.
            chunk = stream.read(256 * 1024)
            if not chunk or len(buffer) - offset > 1024 * 1024:
                raise ValueError('Invalid weekly training panel')
            buffer, offset = buffer[offset:] + chunk.decode('ascii'), 0

        def consume(token):
            nonlocal offset
            while len(buffer) - offset < len(token):
                refill()
            if not buffer.startswith(token, offset):
                return False
            offset += len(token)
            return True

        for key, prefix in [('tradeRows', '{"tradeRows":['), ('directionRows', ',"directionRows":[')]:
            if not consume(prefix):
                # Older archives may have a different key order or JSON whitespace.
                return json.loads(gzip.decompress(raw))
            if consume(']'):
                continue
            while True:
                try:
                    row, offset = decoder.raw_decode(buffer, offset)
                except json.JSONDecodeError:
                    refill()
                    continue
                if key == 'directionRows' or (not holding and (
                        row['target'] == '10:00' or (include_open and row['target'] == 'OPEN'))):
                    panel[key].append(row)
                if consume(']'):
                    break
                if not consume(','):
                    raise ValueError('Missing weekly training row separator')
        # Check the gzip checksum even though we do not materialize the remaining research arrays.
        while stream.read(256 * 1024):
            pass
    return panel


def cached_model(db, identifier, profile, through):
    # Serialize large panel decompressions. Retain only fitted coefficients and summary statistics.
    key = identifier, profile, through
    with _TRAINING:
        if key not in _MODELS:
            raw, context, universe = db.execute("""SELECT panel, json_extract(payload,'$.context'),
                json_extract(payload,'$.universeFingerprint') FROM overnight_joint_artifact WHERE id=?""",
                (identifier,)).fetchone()
            holding = profile.startswith('AFTER_CLOSE_HOLDING|')
            panel = training_panel(raw, False, include_open=not holding)
            model = continuation.train(panel, through, holding)
            if model and not holding:
                try:
                    model['morningModel'] = morning_move.train(panel, through)
                except Exception as error:
                    logger.exception('Opening half-hour training unavailable for %s', profile)
                    model['morningError'] = type(error).__name__
            if model and context and universe:
                try:
                    model['regimeModel'] = regime_model.train(panel, through, json.loads(context), universe)
                except Exception as error:
                    logger.exception('Weekly regime training unavailable for %s', profile)
                    model['regimeError'] = type(error).__name__
            _MODELS[key] = model
            if len(_MODELS) > 9:
                _MODELS.popitem(last=False)
        _MODELS.move_to_end(key)
        return _MODELS[key]


def compatible(extra, key, cost, version=continuation.VERSION):
    if not extra or extra.get('version') != version or cost is None:
        return False
    day, cutoff = key
    mode = 'AFTER_CLOSE_HOLDING' if cutoff == '15:00' else 'TAIL_ENTRY'
    monday = date.fromisoformat(day)
    monday -= timedelta(days=monday.weekday())
    created = extra.get('createdAt', '')
    return (extra.get('profile') == JointProfile(mode, cutoff, cost).key and bool(extra.get('artifactId'))
            and str(monday - timedelta(days=7)) <= created < str(monday)
            and extra.get('labelsThrough', '9999') < created)


def weekly_model(db, decision, profile):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='overnight_joint_artifact'").fetchone():
        return None
    monday = decision.date() - timedelta(days=decision.weekday())
    record = db.execute("""SELECT id, created_at, labels_through, length(panel),
            json_extract(payload,'$.closeDirection.features')
        FROM overnight_joint_artifact WHERE profile_key=? AND created_at>=? AND created_at<?
        AND coalesce(json_extract(payload,'$.trainingStatus'),'COMPLETED')='COMPLETED'
        ORDER BY created_at DESC,id LIMIT 1""",
        (profile, str(monday - timedelta(days=7)), str(monday))).fetchone()
    if not record:
        return None
    identifier, created, through, size, features = record
    # Purged snapshots contain just a tombstone. Never silently switch to an earlier release.
    if size < 1024 or through >= created or not features or json.loads(features) != list(FEATURES):
        return None
    model = cached_model(db, identifier, profile, through)
    if not model:
        return None
    return model, {'artifactId': identifier, 'createdAt': created, 'labelsThrough': through, 'profile': profile}


def morning_matches(study, key, cost):
    value = study.get('morningMove')
    source = study.get('continuation')
    return (isinstance(source, dict) and source.get('version') == continuation.VERSION
            and morning_move.valid(value, study.get('tailCalibration'))
            and compatible(value, key, cost, morning_move.VERSION)
            and all(value[k] == source.get(k)
                    for k in ('artifactId', 'profile', 'createdAt', 'labelsThrough')))


def archived_vector(db, decision, report, fingerprint):
    """Recreate the original decision vector even when minute caches have since been revised."""
    record = db.execute('SELECT inputs FROM overnight_prediction WHERE id=?', (report['id'],)).fetchone()
    if not record or not record[0]:
        return None
    try:
        inputs = json.loads(record[0])
        if not isinstance(inputs, list) or input_fingerprint(inputs) != report['inputFingerprint']:
            return None
        # Only the last six complete sessions and decision bars enter this feature set.
        start = str(decision.date() - timedelta(days=21))
        bars = [MinuteBar.model_validate(r) for r in inputs if r['ended_at'] >= start]
    except (KeyError, TypeError, ValueError):
        logger.warning('Invalid archived minutes for report %s', report['id'])
        return None
    if (not bars or bars[-1].ended_at != decision
            or any(a.ended_at >= b.ended_at for a, b in zip(bars, bars[1:]))
            or bars[-1].close != report['closeDirection'].get('referencePrice')):
        return None
    x = direction_features(group_bars(bars), decision.date(), report['cutoff'], report['instrumentCode'])
    return x if valid_vector(x, fingerprint) else None


def vector(db, decision, item, cost):
    record = db.execute('SELECT payload FROM overnight_prediction WHERE id=?', (item['reportId'],)).fetchone()
    if not record:
        return None
    report = json.loads(record[0])
    joint = report.get('jointResearch') or {}
    direction = report.get('closeDirection') or {}
    day, cutoff, code = decision.date(), decision.strftime('%H:%M'), item['code']
    deadline = decision.replace(hour=18) if cutoff == '15:00' else decision + timedelta(minutes=5)
    mode = 'AFTER_CLOSE_HOLDING' if cutoff == '15:00' else 'TAIL_ENTRY'
    if (report.get('mode') != mode or report.get('id') != item['reportId'] or report.get('instrumentCode') != code
            or report.get('signalDate') != str(day) or report.get('cutoff') != cutoff
            or report.get('costBps') != cost or report.get('evidenceKind') != 'FORWARD'
            or joint.get('cohort') != 'AUTOMATIC' or report.get('dataThrough') != decision.isoformat()
            or not decision.isoformat() <= report.get('generatedAt', '') < deadline.isoformat()):
        return None
    fingerprint = next((m.get('featureFingerprint') for m in direction.get('freshModels') or []
                        if m.get('group') == 'FRESH'), None)
    x = joint.get('continuationFeatures')
    if x is not None:
        return x if valid_vector(x, fingerprint) else None
    if not fingerprint:
        return None
    if report.get('inputFingerprint'):
        # A failed archive check must not be masked by a later cache refresh.
        return archived_vector(db, decision, report, fingerprint)
    for table in ('overnight_effective_minute', 'overnight_historical_minute'):
        records = db.execute(f"""SELECT payload FROM {table}
            WHERE code=? AND ended_at BETWEEN ? AND ? ORDER BY ended_at""",
            (code, str(day - timedelta(days=21)), decision.isoformat()))
        bars = group_bars([MinuteBar.model_validate_json(raw) for raw, in records])
        bar = bars.get(day, {}).get(cutoff)
        if bar and bar.close == direction.get('referencePrice'):
            x = direction_features(bars, day, cutoff, code)
            if valid_vector(x, fingerprint):
                return x
    return None


def valid_vector(x, fingerprint):
    return (isinstance(x, list) and len(x) == len(FEATURES)
            and all(isinstance(v, (int, float)) and math.isfinite(v) for v in x)
            and (not fingerprint or hashlib.sha256(json.dumps(x, allow_nan=False).encode()).hexdigest() == fingerprint))


def reorder(rows, live):
    forecasts = {r['code']: r['forecasts'].get('10:00', {}) for r in live}
    family = max(FAMILIES, key=lambda f: sum(f in x for x in forecasts.values()))
    base = sorted([r for r in rows if family in forecasts[r['code']]],
                  key=lambda r: (-forecasts[r['code']][family], r['code']))
    # Retain the exact original slot for every unverified security, even in a partially covered window.
    ranked = iter(sorted([r for r in base if 'score' in r], key=lambda r: (-r['score'], r['code'])))
    return [next(ranked) if 'score' in r else r for r in base]


def predict(db, decision, live, cost, *, experiments=None):
    cutoff = decision.strftime('%H:%M')
    holding = cutoff == '15:00'
    profile = JointProfile('AFTER_CLOSE_HOLDING' if holding else 'TAIL_ENTRY', cutoff, cost)
    fitted = weekly_model(db, decision, profile.key)
    if fitted is None:
        return None
    model, source = fitted
    vectors = {}
    rows = []
    for item in live:
        row = {'code': item['code'], 'reportId': item['reportId'], 'calibrated': item['up'],
               'watch': item['up'] >= .5, 'fallback': True}
        x = vector(db, decision, item, cost)
        if x is not None:
            vectors[item['reportId']] = x
            z = continuation.scale([continuation.inputs(x)], model)
            probability = float(continuation.probability(z, model)[0])
            # A supplement can only add a name. Preserve both probabilities for independent evaluation.
            supplement = item['up'] < .5 and probability >= model['audit']['threshold']
            row.update(calibrated=probability, watch=row['watch'] or supplement, supplement=supplement,
                       fallback=False, drawdown=x[19], last15=x[1], relativeAmount=math.exp(x[22]))
            if model['ranker'] is not None:
                row['score'] = float(model['ranker'].predict(z)[0])
        rows.append(row)
    if not holding and experiments is not None and experiments.get('tailCalibration'):
        if model.get('morningError'):
            experiments['morningError'] = model['morningError']
        if model.get('morningModel'):
            try:
                morning = morning_move.predict(model['morningModel'], source, experiments['tailCalibration'], vectors)
                if morning:
                    experiments['morningMove'] = morning
            except Exception as error:
                logger.exception('Opening half-hour forecast unavailable at %s', decision)
                experiments['morningError'] = type(error).__name__
    if experiments is not None and model.get('regimeError'):
        experiments['regimeError'] = model['regimeError']
    if experiments is not None and model.get('regimeModel'):
        try:
            experiments['regime'] = regime_evidence.predict(db, decision, live, vectors, model['regimeModel'], source)
        except Exception as error:
            logger.exception('Regime estimates unavailable at %s', decision)
            experiments['regimeError'] = type(error).__name__
    result = {'version': continuation.VERSION, **source, **model['audit'], 'direction': {'rows': rows}}
    if not holding and model['ranker'] is not None:
        result['ranking'] = reorder(rows, live)
    return result
