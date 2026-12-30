"""Persist immutable research versions and independently funded forward accounts."""
import asyncio
from bisect import bisect_right
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
from functools import lru_cache
import hashlib
import json
import logging
import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator

from finscope_market_data.models import DataCapability, MinutePriceBar, StockSymbol
from finscope_market_data.providers.base import ProviderError
from finscope_market_data.discovery import daily_matrix
from .opening_feed import OpeningFeed
from . import cross_opening_log
from . import classic_study, classic_universe, learning, managed_portfolio, performance, portfolio_signals, portfolio_orders
from .. import financial_statistics, panel_statistics, research_panel
from . import asset_pricing, strategy_context, strategy_feedback
from . import account_risk, allocation_view, autonomous_quant, capital_policy, capital_study, parameter_grid, strategy_basket, walk_forward
from . import desk_replay, daily_python, continuous_comparison, allocation_observation, allocation_replay, execution_quality, alpha, alpha_outcomes, investment_budget, investment_journal
from .alpha import FrozenAlpha
from .classic_components import RESEARCH_FAMILIES, selection_clock
from .live_allocation import LiveAllocation
from .classic_recipe import ClassicRequest
from .tail_experiment import RidgeRequest
from .timeframes import ForwardFeatures
from .datasets import ResearchDatasets
from . import attribution, cross_targets, decision_inputs, forward_attribution, ledger_factor_risk
from . import minute_continuity, minute_poll, minute_sources, minute_watch, performance_ledger
from .actions import read_actions, verified_dates
from .action_history import ActionHistoryCache
from .engine import RANKED_ENGINE, INTERVAL, SHANGHAI, Rule, advance, money, new_book, synchronize_signals, valid_bar

from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.overnight.engine import expected_times

from .research import JobRequest, PythonRule, ResearchJobs
from .python_runtime import PythonStrategy

log = logging.getLogger(__name__)


class ExecutionLesson(BaseModel):
    caseId: str = Field(min_length=1, max_length=160)
    source: Literal["ai", "rule"]
    asOf: str = Field(max_length=50)
    text: str = Field(min_length=1, max_length=1200)


class Review(BaseModel):
    executionLesson: ExecutionLesson | None = None
    at: str = Field(max_length=50)
    text: str = Field(min_length=1, max_length=6000)
    model: str = Field(max_length=200)


class Research(BaseModel):
    rule: Rule | PythonRule
    pool: Literal["DISCOVERY", "WATCHLIST", "COHORT"]
    source: str = Field(max_length=500)
    capital: float = Field(gt=0, le=1e10, allow_inf_nan=False)
    codes: list[str] = Field(max_length=48)
    origin: str = Field(max_length=2000)
    parent: int | None = None

    @model_validator(mode="after")
    def checked_membership(self):
        if not self.codes and not getattr(self.rule, "crossCadence", None):
            raise ValueError("请输入历史或前向交易的股票名单")
        return self


def stamp():
    return datetime.now(SHANGHAI)


def dumps(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _ensure_account_lifecycle(db):
    def present():
        return any(row["name"] == "lifecycle" for row in db.execute("PRAGMA table_info(paper_account)"))

    if present():
        return
    # An API reader and a background worker can discover the same legacy schema.
    db.execute("BEGIN IMMEDIATE")
    if not present():
        db.execute("ALTER TABLE paper_account ADD COLUMN lifecycle TEXT NOT NULL DEFAULT 'RUNNING'")
    db.commit()


class PaperLab:
    def __init__(self, path, router, archive=None, history_provider=None, fallback_provider=None, *, name_lookup=None, index_store=None, decision_url=None):
        self.decision_url = decision_url
        self.index_store = index_store
        self.path = path
        self.router = router
        self.opening_feed = OpeningFeed(router)
        self.name_lookup = name_lookup
        self.datasets = ResearchDatasets(self,archive,history_provider,fallback_provider)
        self.jobs = ResearchJobs(self, archive, history_provider)
        self.alpha = FrozenAlpha(self)
        self.limit = asyncio.Semaphore(4)
        self.python_slots = asyncio.Semaphore(3)
        self.rule_slots = asyncio.Semaphore(1)
        self.updating_accounts = set()
        self.updating_portfolios = set()
        self.poll_clock = minute_continuity.PollClock()
        self.action_queries = {}
        self.action_history = ActionHistoryCache()
        self.action_day = None
        self.features = ForwardFeatures(self)
        self.strategy_facts = lru_cache(maxsize=12)(strategy_context.for_sessions)

    @contextmanager
    def db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.executescript(managed_portfolio.SCHEMA + allocation_observation.SCHEMA + """
              CREATE TABLE IF NOT EXISTS paper_version (
                id INTEGER PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, spec TEXT NOT NULL,
                history TEXT NOT NULL, created TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS paper_backtest_removal (
                version INTEGER PRIMARY KEY REFERENCES paper_version(id), fingerprint TEXT NOT NULL,
                removed_at TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS paper_account (
                id INTEGER PRIMARY KEY REFERENCES paper_version(id), started TEXT NOT NULL,
                book TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL,
                lifecycle TEXT NOT NULL DEFAULT 'RUNNING');
              CREATE TABLE IF NOT EXISTS paper_simulation_tier (
                version INTEGER PRIMARY KEY REFERENCES paper_account(id), job INTEGER NOT NULL REFERENCES paper_job(id),
                family TEXT NOT NULL, tier TEXT NOT NULL CHECK(tier IN ('CORE','EXPLORATORY')),
                control INTEGER NOT NULL CHECK(control IN (0,1)), UNIQUE(job,family,control));
              CREATE TABLE IF NOT EXISTS paper_strategy_basket (
                id INTEGER PRIMARY KEY, definition TEXT NOT NULL UNIQUE);
              CREATE TABLE IF NOT EXISTS paper_run_interval (
                id INTEGER NOT NULL, started TEXT NOT NULL, ended TEXT NOT NULL, PRIMARY KEY(id,started));
              CREATE TABLE IF NOT EXISTS paper_review (
                id INTEGER NOT NULL, at TEXT NOT NULL, review TEXT NOT NULL, PRIMARY KEY(id,at));
              CREATE TABLE IF NOT EXISTS paper_investment_event (
                version INTEGER NOT NULL, at TEXT NOT NULL, seq INTEGER NOT NULL, code TEXT NOT NULL,
                event TEXT NOT NULL, PRIMARY KEY(version,at,seq));
              CREATE INDEX IF NOT EXISTS paper_investment_stock ON paper_investment_event(version,code,at);
              CREATE TABLE IF NOT EXISTS paper_point (
                id INTEGER NOT NULL, at TEXT NOT NULL, point TEXT NOT NULL, PRIMARY KEY(id,at));
            """ + decision_inputs.SCHEMA + minute_poll.SCHEMA
                + ("" if hasattr(self, "source_path") else
                   cross_opening_log.SCHEMA + minute_continuity.SCHEMA + minute_sources.SCHEMA + minute_watch.SCHEMA))
            _ensure_account_lifecycle(db)
            yield db

    async def bars(self, code, *, expected=None):
        symbol = StockSymbol(market="SH" if code.startswith("6") else "SZ", code=code)
        options = {"required_close": expected} if expected is not None else {}
        async with self.limit:
            envelope = await self.router().fetch(DataCapability.MINUTE_BARS, symbol, frequency=5, limit=320, **options)
        bars = [MinutePriceBar.model_validate(b) for b in envelope.data or []]
        return decision_inputs.QuoteWindow(sorted((b for b in bars if b.symbol == symbol and valid_bar(b)),
                                                  key=lambda b: b.observed_at), envelope, expected=expected)

    async def panel(self, codes):
        result = await asyncio.gather(*(self.bars(c) for c in codes))
        return dict(zip(codes, result))

    @staticmethod
    def frames(panel, cutoff):
        # Restrict all comparisons to timestamps actually present for every member.
        times = {c: [b.observed_at.astimezone(SHANGHAI) for b in bars] for c, bars in panel.items()}
        common = set.intersection(*(set(t) for t in times.values()))
        for end in sorted(t for t in common if t <= cutoff):
            yield end, {c: bars[max(0, (n := bisect_right(times[c], end)) - 49):n] for c, bars in panel.items()}

    async def research(self, spec, auto_start=False):
        if isinstance(spec.rule, PythonRule):
            raise HTTPException(422, "Python 策略须经 Codex 任务验证")
        spec.codes = list(dict.fromkeys(spec.codes))
        if any(len(c) != 6 or not c.isdigit() or not c.startswith(("00","30","60","68")) for c in spec.codes):
            raise HTTPException(422, "股票池仅支持有五分钟行情的沪深 A 股")
        spec.capital = money(spec.capital)
        if spec.capital <= 0:
            raise HTTPException(422, "本金至少一分钱")
        payload = spec.model_dump(mode="json")
        if payload["rule"].get("minimumHoldSessions") is None:
            payload["rule"].pop("minimumHoldSessions", None)
        fingerprint = hashlib.sha256(dumps([RANKED_ENGINE, payload]).encode()).hexdigest()
        parent = None
        with self.db() as db:
            row = db.execute("SELECT id FROM paper_version WHERE fingerprint=?", (fingerprint,)).fetchone()
            if row:
                if auto_start:
                    self.open_account(db, row[0], spec)
                return {"id":row[0]}
            if spec.parent:
                parent = self.spec(db, spec.parent)
                if isinstance(parent.rule, PythonRule):
                    raise HTTPException(422, "请使用 Codex 创建 Python 策略对照")
                if (spec.codes, spec.pool, spec.capital) != (parent.codes, parent.pool, parent.capital):
                    raise HTTPException(422, "因子对照须沿用原版本股票池和本金")
                if (spec.rule.entry, spec.rule.exit, spec.rule.slots) != (parent.rule.entry, parent.rule.exit, parent.rule.slots):
                    raise HTTPException(422, "因子实验须沿用原版本阈值和仓位")
        now = stamp()
        panel = await self.panel(spec.codes)
        book = new_book(spec.capital)
        control = new_book(spec.capital) if parent else None
        curve, fills = [], []
        for end, history in self.frames(panel, now - timedelta(seconds=5)):
            available = end + timedelta(seconds=3)
            point = advance(book, spec.rule, history, end, available, spec.capital)
            sample = forward_attribution.historical_point(point, book)
            fills.extend(dict(e, at=point["at"]) for e in point["events"] if e["action"] == "成交")
            if parent:
                advance(control, parent.rule, history, end, available, spec.capital)
                sample["control"] = control["equity"]
            curve.append(sample)
        if len(curve) <= max(t.window for t in spec.rule.terms):
            raise HTTPException(422, "股票池共同的历史五分钟行情不足，无法验证此版本")
        summary = dict(curve=curve, trades=fills, fills=book["fills"], fees=book["fees"], engine=RANKED_ENGINE)
        with self.db() as db:
            db.execute("INSERT INTO paper_version(fingerprint,spec,history,created) VALUES(?,?,?,?) ON CONFLICT(fingerprint) DO NOTHING",
                       (fingerprint, dumps(payload), dumps(summary), now.isoformat()))
            version = db.execute("SELECT id FROM paper_version WHERE fingerprint=?", (fingerprint,)).fetchone()[0]
            if auto_start:
                self.open_account(db, version, spec)
            return {"id": version}

    @staticmethod
    def spec(db, version):
        row = db.execute("SELECT spec FROM paper_version WHERE id=?", (version,)).fetchone()
        if not row:
            raise HTTPException(404, "实验版本不存在")
        return Research.model_validate_json(row[0])

    def open_account(self, db, version, spec, *, started=None):
        book = new_book(spec.capital)
        if isinstance(spec.rule, PythonRule) and spec.rule.studyMode:
            book["allocationStudy"] = spec.rule.studyMode
        if getattr(spec.rule, "allocationPair", None):
            history = json.loads(db.execute("SELECT history FROM paper_version WHERE id=?", (version,)).fetchone()[0])
            book["ridgeAllocation"] = history["ridgeAllocation"]
            book["control"] = new_book(spec.capital)
        # Daily cross-sectional revisions already publish a separate matched control account.
        inline_parent = spec.parent and not getattr(spec.rule, "crossCadence", None)
        baseline = self.spec(db, spec.parent).rule.model_dump() if inline_parent else None
        if spec.pool == "COHORT" and not baseline and "control" not in book:
            row = db.execute("SELECT json_extract(history,'$.baselineRule') FROM paper_version WHERE id=?", (version,)).fetchone()
            baseline = json.loads(row[0]) if row and row[0] else None
        if baseline:
            book["control"] = new_book(spec.capital)
            book["controlRule"] = baseline
        db.execute("INSERT OR IGNORE INTO paper_account(id,started,book,status) VALUES(?,?,?,?)",
                   (version, started or stamp().isoformat(), dumps(book), "等待盘中行情"))

    def deploy(self, version):
        with self.db() as db:
            self.open_account(db, version, self.spec(db, version))
        return {"id":version}

    def catalog(self):
        with self.db() as db:
            rows = db.execute("""SELECT v.id,v.spec,v.created,json_extract(v.history,'$.comparison.version') AS comparison_id,
                json_array_length(v.history,'$.curve') AS historical_points,
                json_extract(v.history,'$.model.features') AS model_features,
                json_extract(v.history,'$.model.formulas') AS model_formulas,
                json_extract(v.history,'$.model.coefficients') AS model_weights,a.started,a.status,a.lifecycle,a.book,
                t.job,t.tier,t.control,r.removed_at FROM paper_version v LEFT JOIN paper_account a ON v.id=a.id
                LEFT JOIN paper_backtest_removal r ON r.version=v.id AND r.fingerprint=v.fingerprint
                LEFT JOIN paper_simulation_tier t ON t.version=v.id ORDER BY v.id DESC LIMIT 200""").fetchall()
        return [dict(id=r["id"], spec=json.loads(r["spec"]), comparisonId=r["comparison_id"],
                     **(dict(paperTier=r["tier"], researchJob=r["job"], isControl=bool(r["control"])) if r["tier"] else {}),
                     hasBacktest=bool(r["historical_points"]), backtestRemovedAt=r["removed_at"],
                     modelFeatures=json.loads(r["model_features"] or "[]"), modelFormulas=json.loads(r["model_formulas"] or "{}"),
                     modelWeights=json.loads(r["model_weights"] or "[]"), created=r["created"], started=r["started"],
                     status=r["status"], lifecycle=r["lifecycle"], book=json.loads(r["book"]) if r["book"] else None) for r in rows]

    def transition(self, version, state):
        allowed = {"PAUSED": ("RUNNING",), "RUNNING": ("PAUSED",),
                   "STOPPED": ("RUNNING","PAUSED"), "ARCHIVED": ("STOPPED",)}
        labels = {"PAUSED":"已暂停","RUNNING":"等待新行情","STOPPED":"已停止","ARCHIVED":"已归档"}
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT lifecycle,book,started FROM paper_account WHERE id=?", (version,)).fetchone()
            if not row:
                raise HTTPException(404, "账户不存在")
            if row["lifecycle"] == state:
                return {"id": version}
            if row["lifecycle"] not in allowed[state]:
                raise HTTPException(422, "账户状态不允许此操作")
            book = json.loads(row["book"])
            for account in [book, book.get("control"), book.get("ruleShadow")]:
                if account:
                    account["pending"] = []
            if state == "STOPPED":
                execution_quality.stop(book, stamp().isoformat())
            if row["lifecycle"] == "RUNNING":
                db.execute("INSERT INTO paper_run_interval VALUES(?,?,?)",
                           (version, book.get("resumedAt", row["started"]), stamp().isoformat()))
            if state == "RUNNING":
                book["resumedAt"] = stamp().isoformat()
            db.execute("UPDATE paper_account SET lifecycle=?,status=?,book=?,revision=revision+1 WHERE id=?",
                       (state,labels[state],dumps(book),version))
        return {"id": version}

    def pending_reviews(self):
        now = stamp()
        through = now.date()
        if now.strftime("%H:%M") < "15:10":
            through -= timedelta(days=1)
        with self.db() as db:
            self.jobs.schema(db)
            for row in db.execute("""SELECT r.id,r.review FROM paper_review r JOIN paper_job j ON j.version=r.id
                    JOIN paper_account a ON a.id=r.id WHERE j.state='DONE' AND a.lifecycle='RUNNING'
                    AND json_extract(j.request,'$.autoIterate')=1 AND r.at<?
                    AND NOT EXISTS (SELECT 1 FROM paper_job child WHERE child.auto_key='forward:'||r.id)
                    AND r.at=(SELECT max(at) FROM paper_review WHERE id=r.id AND at<?)""",
                    ((through + timedelta(days=1)).isoformat(),)*2).fetchall():
                self.jobs.after_review(db,row["id"],Review.model_validate_json(row["review"]))
            rows = db.execute("""
                WITH closes AS (
                    SELECT id, substr(at,1,10) AS day, max(at) AS at FROM paper_point
                    WHERE at < ? GROUP BY id, substr(at,1,10)
                )
                SELECT c.id, c.day FROM closes c LEFT JOIN paper_review r ON r.id=c.id AND r.at=c.at
                WHERE r.id IS NULL ORDER BY c.day DESC,c.id
            """, ((through + timedelta(days=1)).isoformat(),)).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def day_summary(points, prior, capital):
        if not points:
            return None
        close = points[-1]
        events = {}
        fees = 0.0
        fills = 0
        for point in points:
            for event in point["events"]:
                key = (event["code"], event["side"], event["action"], cross_targets.event_reason(event))
                group = events.setdefault(key, dict(code=key[0], side=key[1], action=key[2],
                                                    reason=key[3], count=0, shares=0))
                group["count"] += 1
                if event["action"] == "成交":
                    group["shares"] += event["quantity"]
                    fills += 1
                    fees += event["fee"]
        opening_equity = prior["equity"] if prior else capital
        opening_benchmark = prior["benchmark"] if prior else capital
        pnl = money(close["equity"] - opening_equity)
        return dict(attribution=forward_attribution.summarize(points, prior, capital, pnl, money(fees)),
                    at=close["at"], firstAt=points[0]["at"], observations=len(points),
                    equity=close["equity"], openingEquity=opening_equity, pnl=pnl,
                    benchmark=close["benchmark"], openingBenchmark=opening_benchmark,
                    cash=close.get("cash"), holdings=close.get("holdings"), control=close.get("control"),
                    fills=fills, fees=money(fees), decisions=list(events.values()))

    def execution_health(self, db, version, account, now):
        if not account:
            return None
        since = now.date() - timedelta(days=6)
        intervals = minute_poll.running_intervals(db, version, account, since, now)
        observed = {row[0] for row in db.execute(
            "SELECT at FROM paper_point WHERE id=? AND at>=? AND at<=?", (version, str(since), now.isoformat()))}
        gaps = minute_poll.action_gaps(db, version, since, now)
        reports = []
        day = next_session(since - timedelta(days=1))
        while day and day <= now.date():
            due = []
            for clock in expected_times("15:00"):
                at = datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=SHANGHAI)
                deadline = (at + INTERVAL).isoformat()
                if deadline <= now.isoformat() and any(start < at.isoformat() and deadline <= end for start, end in intervals):
                    due.append(at.isoformat())
            if due:
                missing = [t for t in due if t not in observed]
                waiting = [t for t in missing if t in gaps]
                report = {
                    "date": str(day), "due": len(due), "executed": len(due) - len(missing),
                    "missed": len(missing), "missingTimes": [t[11:16] for t in missing],
                    "actionWaitTimes": [t[11:16] for t in waiting],
                }
                if waiting and gaps[waiting[-1]]:
                    report["lastActionGap"] = gaps[waiting[-1]]
                reports.append(report)
            day = next_session(day)
        return {**reports[-1], "days": list(reversed(reports))} if reports else None

    def detail(self, version, day):
        with self.db() as db:
            self.jobs.schema(db)
            db.execute("BEGIN")
            spec = self.spec(db, version)
            history = json.loads(db.execute("SELECT history FROM paper_version WHERE id=?", (version,)).fetchone()[0])
            comparison = history.get("comparison")
            if comparison and "closeDays" not in (comparison.get("performance") or {}):
                base = db.execute("""SELECT json_extract(history,'$.curve'),json_extract(spec,'$.capital'),
                    json_extract(history,'$.fees'),json_extract(history,'$.costs') FROM paper_version WHERE id=?""",
                    (comparison["version"],)).fetchone()
                comparison["performance"] = performance.report(json.loads(base[0]), base[1], base[2],
                        json.loads(base[3]) if base[3] else None) if base and base[0] else None
            days = [r[0] for r in db.execute("SELECT DISTINCT substr(at,1,10) FROM paper_point WHERE id=? ORDER BY 1 DESC LIMIT 365", (version,))]
            selected = day or (days[0] if days else "")
            points = [json.loads(r[0]) for r in db.execute(
                "SELECT point FROM paper_point WHERE id=? AND at>=? AND at<? ORDER BY at LIMIT 256",
                (version, selected, selected+"Z"))]
            for point in points:
                for event in point.get("events", []):
                    if not event.get("reason"):
                        event["reason"] = cross_targets.event_reason(event)
            recipe = getattr(spec.rule, "recipe", None)
            account = db.execute("SELECT book,started,lifecycle FROM paper_account WHERE id=?", (version,)).fetchone()
            book = json.loads(account["book"]) if account else None
            quality = None
            if recipe and recipe.family in RESEARCH_FAMILIES:
                quality = execution_quality.report(db, version, points, recipe, stopped=(book or {}).get("executionStop"))
                allocation_replay.attach(db, version, points, recipe)
            closes = [json.loads(r[0]) for r in db.execute("""
                SELECT p.point FROM paper_point p JOIN
                (SELECT max(at) AS at FROM paper_point WHERE id=? GROUP BY substr(at,1,10)
                 ) d ON p.at=d.at WHERE p.id=? ORDER BY p.at""", (version,version))]
            cross_daily = getattr(spec.rule, "crossCadence", None)
            daily = [{k:p[k] for k in ("at","equity","benchmark","benchmarkSource","control") if k in p} for p in closes
                     if not cross_daily or p["at"][11:16] == "15:00"]
            prior = db.execute("SELECT point FROM paper_point WHERE id=? AND at<? ORDER BY at DESC LIMIT 1",
                               (version, selected)).fetchone()
            row = db.execute("SELECT review FROM paper_review WHERE id=? AND at>=? AND at<? ORDER BY at DESC LIMIT 1",
                             (version, selected, selected+"Z")).fetchone()
            evidence=db.execute("SELECT evidence FROM paper_forward_evidence WHERE version=?", (version,)).fetchone()
            health = None if cross_daily else self.execution_health(db, version, account, stamp())
            observation = allocation_observation.report(db, version, selected) if allocation_observation.supports(version, recipe) else None
            comparison_source = getattr(spec.rule, "studySource", None) or version
            continuous = continuous_comparison.report(db, comparison_source, selected, self.index_store) if comparison_source in continuous_comparison.SOURCES else None
            maturities = [v for r in db.execute("""SELECT json_extract(point,'$.maturedAlpha') FROM paper_point
                WHERE id=? AND at<? AND json_type(point,'$.maturedAlpha')='array' ORDER BY at DESC LIMIT 24""",
                (version, selected+"Z")) for v in json.loads(r[0])]
            journal = [json.loads(r[0]) for r in db.execute("""SELECT event FROM (
                SELECT event, at, seq, row_number() OVER (PARTITION BY code ORDER BY at DESC, seq DESC) AS recent
                FROM paper_investment_event WHERE version=? AND at<?)
                WHERE recent<=24 ORDER BY at DESC,seq DESC""", (version, selected+"Z"))]
        opening = json.loads(prior[0]) if prior else None
        if cross_daily and book:
            performance_ledger.review_benchmarks(self.index_store, book, spec.capital,
                                                 daily + points + ([opening] if opening else []))
        history["performance"] = performance.report(history.get("curve", []), spec.capital, history.get("fees", 0), history.get("costs"))
        if history.get("classicSnapshots"):
            try:
                parts = [self.jobs.classic_snapshot_coverage(d) for d in history["classicSnapshots"]]
                history["classicCoverage"] = {k: sum(part[k] for part in parts) for k in parts[0]}
            except (OSError, ValueError):
                history["coverageError"] = "无法读取原始快照覆盖，已保存的回测结果仍可查看。"
        codes = set(spec.codes) | {m['code'] for m in history.get('members', [])}
        for entry in history.get("universeTimeline", []):
            codes.update(entry["codes"])
        for point in points:
            codes.update(point.get("selection", {}).get("base", []))
            codes.update(point.get("holdings", {}))
            codes.update(point.get("entryCashBlocks", {}))
            codes.update(point.get("orderWindowBlocks", []))
            codes.update(e["code"] for e in point.get("events", []))
        if book:
            codes.update(book.get("positions", {}))
            codes.update(book.get("crossTargets", {}))
        study = self.alpha.for_version(version) if recipe and recipe.family in RESEARCH_FAMILIES else None
        codes.update(r["code"] for r in journal)
        if quality:
            codes.update(item["code"] for item in quality["cases"])
        return dict(executionQuality=quality, allocationObservation=observation, continuousComparison=continuous, alphaResearch=study, investmentJournal=journal, signalOutcomes=maturities, stockNames=self.name_lookup(codes) if self.name_lookup else {},
                    executionHealth=health,forwardEvidence=json.loads(evidence[0]) if evidence else None,history=history, days=days, day=selected, points=points, daily=daily, spec=spec.model_dump(),
                    daySummary=self.day_summary(points, opening, spec.capital),
                    forwardPerformance=performance.report(daily, spec.capital, book["fees"], book.get("executionCosts")) if book else None,
                    book=book, review=json.loads(row[0]) if row else None)

    def save_review(self, version, review):
        with self.db() as db:
            existing = db.execute("SELECT 1 FROM paper_point WHERE id=? AND at=?", (version, review.at)).fetchone()
            if not existing:
                raise HTTPException(422, "没有对应行情时点的前向记录")
            saved = review.model_dump(exclude_none=True)
            if review.executionLesson:
                spec = self.spec(db, version)
                recipe = getattr(spec.rule, "recipe", None)
                if not recipe or recipe.family not in RESEARCH_FAMILIES or review.executionLesson.asOf != review.at:
                    raise HTTPException(422, "执行讲解与账户或复盘时点不符")
                points = [json.loads(r[0]) for r in db.execute(
                    "SELECT point FROM paper_point WHERE id=? AND at>=? AND at<=? ORDER BY at",
                    (version, review.at[:10], review.at))]
                lesson = execution_quality.report(db, version, points, recipe, at_close=True)["lesson"]
                if not lesson or (lesson["caseId"], lesson["source"]) != (review.executionLesson.caseId, review.executionLesson.source):
                    raise HTTPException(422, "复盘缺少对应的执行证据")
                saved["executionLesson"]["evidence"] = lesson
            db.execute("INSERT OR IGNORE INTO paper_review(id,at,review) VALUES(?,?,?)", (version,review.at,dumps(saved)))
            now = stamp()
            if review.at[:10] < str(now.date()) or (review.at[:10] == str(now.date()) and now.strftime("%H:%M") >= "15:10"):
                self.jobs.after_review(db, version, review)
            return json.loads(db.execute("SELECT review FROM paper_review WHERE id=? AND at=?", (version,review.at)).fetchone()[0])

    async def tick(self):
        async with asyncio.TaskGroup() as workers:
            await self._minute_poll(workers)

    async def _minute_poll(self, workers):
        now = stamp()
        if not minute_poll.trading_date(now.date()) or not minute_poll.polling_hours(now):
            return
        expected = minute_poll.expected_bar(now)
        if expected is None or now >= expected + INTERVAL:
            if now.hour == 15 and now.minute >= 5:
                with self.db() as db:
                    minute_poll.reconcile_closed(db, now)
            return
        ordinary = not hasattr(self, "source_path")
        with self.db() as db:
            rows = db.execute("""SELECT a.*,v.spec,p.at AS posted FROM paper_account a
                JOIN paper_version v ON a.id=v.id
                LEFT JOIN paper_point p ON p.id=a.id AND p.at=? AND p.at=json_extract(a.book,'$.last')
                WHERE a.lifecycle='RUNNING' AND json_extract(v.spec,'$.rule.crossCadence') IS NULL""",
                              (expected.isoformat(),)).fetchall()
            # A partial input can be posted. Continue until the quote batch itself is also verified.
            if (ordinary and rows and all(row["posted"] for row in rows)
                    and not db.execute("SELECT 1 FROM portfolio_account WHERE lifecycle='RUNNING' LIMIT 1").fetchone()
                    and minute_sources.fully_covered(db, expected, now)):
                return
            elapsed = self.poll_clock.measure(now) if ordinary else None
            minute_poll.start(db, now)
            if elapsed:
                db.execute("INSERT OR IGNORE INTO paper_minute_elapsed VALUES(?,?,?)", elapsed)
        timelines = {}
        required = {}
        native_accounts = set()
        for row in rows:
            spec = json.loads(row["spec"])
            if spec["rule"].get("kind") != "python":
                native_accounts.add(row["id"])
            recipe = spec["rule"].get("recipe")
            if recipe:
                base = recipe["base"]
                if base not in timelines:
                    timelines[base] = await asyncio.to_thread(classic_universe.schedule, self, base, now, now-timedelta(days=1))
                book = json.loads(row["book"])
                required[row["id"]] = set(classic_universe.polling_codes(timelines[base], book, now-INTERVAL, now))
            else:
                required[row["id"]] = set(spec["codes"])
        codes = set().union(*required.values())
        portfolios = [row for row in managed_portfolio.running(self) if row[0] not in self.updating_portfolios]
        rules, members = await portfolio_signals.subscriptions(self, portfolios, timelines, now)
        codes.update(members)
        for _, _, _, _, state in portfolios:
            codes.update(state["book"]["positions"])
            codes.update(order["code"] for order in state["orders"])
        with self.db() as db:
            minute_poll.stage(db, now, stamp(), "FETCHING", requested=len(codes))
        cutoff = now - minute_poll.CLOSE_DELAY
        observed = {}
        blocked = {}
        current = set()
        waiting = {row["id"]: row for row in rows}
        updates = []

        def dispatch(data, *, final=False):
            for version, row in list(waiting.items()):
                needed = required[version]
                if not final and not needed.issubset(current):
                    continue
                del waiting[version]
                if version in self.updating_accounts:
                    with self.db() as db:
                        minute_poll.account_attempt(db, now, version, (minute_poll.AccountOutcome.IN_PROGRESS, None), stamp())
                    continue
                self.updating_accounts.add(version)
                quotes = {code: data[code] for code in needed if code in data}
                slots = self.rule_slots if version in native_accounts else self.python_slots
                updates.append(workers.create_task(self._minute_account(row, quotes, now, timelines, slots, stamp())))

        def received(data, arrived):
            for code in arrived:
                bars = data[code]
                if not isinstance(bars, list):
                    continue
                if isinstance(bars, decision_inputs.QuoteWindow) and bars.blocked:
                    blocked[code] = bars.blocked
                    if bars.observed is not None:
                        observed[code] = bars.observed
                    continue
                at = next((bar.observed_at for bar in reversed(bars) if bar.observed_at <= cutoff), None)
                if at is not None:
                    observed[code] = at
                    if at == expected:
                        current.add(code)
            dispatch(data)

        async def fetch(code):
            return await self.bars(code, expected=expected)

        budget = minute_poll.quote_budget(now, stamp())
        data, timed_out = await minute_poll.quote_batch(sorted(codes), fetch, timeout=budget, on_progress=received)
        panel = decision_inputs.account_results(data, timed_out, expected) if ordinary and waiting else data
        dispatch(panel, final=True)
        latest = max(observed.values(), default=None)
        with self.db() as db:
            minute_poll.stage(db, now, stamp(), "EVALUATING", received=len(observed), timed_out=len(timed_out),
                              latest=latest.astimezone(SHANGHAI).isoformat() if latest else None,
                              current_quotes=len(current))
            minute_poll.quote_gaps(db, now, codes, observed, timed_out,
                                   {code for code, result in data.items() if isinstance(result, BaseException)}, blocked)
            if ordinary:
                minute_sources.record(db, now, codes, data, timed_out, current)
        if portfolios and stamp() - expected <= INTERVAL:
            self.updating_portfolios.update(row[0] for row in portfolios)
            updates.append(workers.create_task(self._minute_portfolios(portfolios, data, now, timelines, rules)))
        workers.create_task(self._complete_minute_poll(now, updates))

    async def _minute_portfolios(self, portfolios, data, now, timelines, rules):
        try:
            await managed_portfolio.update_accounts(self, portfolios, data, now, timelines, rules)
        except Exception:
            log.exception("managed portfolio poll failed at %s", now)
            return False
        finally:
            self.updating_portfolios.difference_update(row[0] for row in portfolios)
        return True

    async def _complete_minute_poll(self, now, updates):
        completed = await asyncio.gather(*updates)
        try:
            with self.db() as db:
                minute_poll.stage(db, now, stamp(), "COMPLETE" if all(completed) else "FAILED")
        except Exception:
            log.exception("could not record completion of minute poll %s", now)

    async def _minute_account(self, row, data, now, timelines, slots, quotes_ready):
        version = row["id"]
        close_input = {}
        try:
            async with slots:
                evaluating = stamp()
                try:
                    result = await self.update_account(row, data, now, timelines=timelines, close_input=close_input)
                except Exception:
                    log.exception("minute strategy %s failed in poll %s", version, now)
                    result = minute_poll.AccountOutcome.STRATEGY_ERROR, None
                finished = stamp()
                payload = None
                if close_input and result[0] == minute_poll.AccountOutcome.COMMITTED:
                    try:
                        payload = decision_inputs.encode_close(**close_input)
                    except Exception as error:
                        log.warning("missing minute close input for account %s at %s: %s", version, now, type(error).__name__)
                with self.db() as db:
                    minute_poll.account_attempt(db, now, version, result, finished)
                    db.execute("INSERT OR IGNORE INTO paper_minute_account_timing VALUES(?,?,?,?)",
                               (now.isoformat(), version, quotes_ready.isoformat(), evaluating.isoformat()))
                    if payload is not None:
                        try:
                            db.execute("INSERT INTO paper_minute_close_input VALUES(?,?,?)",
                                       (version, result[1].isoformat(), payload))
                        except sqlite3.Error as error:
                            log.warning("cannot archive minute close for account %s at %s: %s",
                                        version, now, type(error).__name__)
        except Exception:
            log.exception("could not record minute attempt for account %s at %s", version, now)
            return False
        finally:
            self.updating_accounts.discard(version)
        return True

    async def full_action_history(self, code):
        if not self.router or hasattr(self, "source_path"):
            return None
        return await self.action_history.get(self.router(), self.limit, code)

    async def action_events(self, code, start, end):
        start, end = str(start), str(end)
        dates = await verified_dates(self.jobs.archive, code, start, end, stamp())
        if dates == []:
            return dates
        router = self.router() if self.router else None
        if router is not None and not hasattr(self, "source_path"):
            history = await self.full_action_history(code)
            events = history.select(start, end) if history else None
            if dates and events is not None and not {r["ex_date"] for r in dates} <= {r["ex_date"] for r in events}:
                return dates
        else:
            events = await read_actions(router, self.limit, code, start, end)
        if events is not None or dates is not None:
            return events if events is not None else dates
        async with self.limit:
            return await verified_dates(self.jobs.archive, code, start, end, stamp(), online=True)

    async def _minute_actions(self, code, start, today):
        try:
            async with asyncio.timeout(minute_poll.ACTION_TIMEOUT_SECONDS):
                return await self.action_events(code, start, today)
        except (ProviderError, OSError, TimeoutError, ValueError, sqlite3.Error) as error:
            log.warning("分钟权益核验暂不可用 code=%s reason=%s", code, type(error).__name__)
            return None

    async def forward_actions(self, histories, book, started, end):
        today = end.date().isoformat()
        if self.action_day != today:
            self.action_queries.clear()
            self.action_day = today

        async def attach(code, bars):
            observed = book.get("lastObserved", {}).get(code, started)[:10]
            first = bars[0].observed_at.date().isoformat()
            start = min(observed, first)
            windows = book.setdefault("actionWindows", {})
            saved = windows.get(code, {})
            boundary = saved.get("exDate", book.get("lastAction", {}).get(code, ""))
            due = []
            if saved.get("through") != today or start < saved.get("from", today):
                key = (code, start, today)
                task = self.action_queries.get(key)
                if task is None:
                    task = asyncio.create_task(self._minute_actions(code, start, today))
                    self.action_queries[key] = task
                # Cancelling one account must not cancel the lookup shared by other accounts.
                try:
                    events = await asyncio.shield(task)
                finally:
                    if task.done() and self.action_queries.get(key) is task and (
                        task.cancelled() or task.exception() or task.result() is None
                    ):
                        self.action_queries.pop(key, None)
                ledgers = (book, book.get("control", {}), book.get("ruleShadow", {}))
                carried = any(
                    code in ledger.get("anchors", {}) or code in ledger.get("positions", {})
                    or any(order["code"] == code for order in ledger.get("pending", []))
                    for ledger in ledgers
                )
                if events is None:
                    # Same-day prices need no overnight adjustment. Retain unresolved prior
                    # ledger entitlements for the next verified observation.
                    if observed >= today or not carried:
                        current = [b for b in bars if b.observed_at.date() == end.date()]
                        current[-1] = current[-1].model_copy(update={"windowClipped": True, "shortHistory": True})
                        return current
                    return []
                for event in sorted(events, key=lambda item: item["ex_date"]):
                    boundary = max(boundary, event["ex_date"])
                    if observed < event["ex_date"] <= today:
                        if carried and event.get("termsKnown") is False:
                            if self.action_queries.get(key) is task:
                                self.action_queries.pop(key, None)
                            return []
                        due.append(event)
                windows[code] = {"from": start, "through": today, "exDate": boundary}
            window = [bar for bar in bars if bar.observed_at.date().isoformat() >= boundary]
            if due:
                # The SDK already receives a clipped window; ledger events apply on the fresh bar.
                window[-1] = window[-1].model_copy(update={"actions": due, "windowClipped": True})
            return window

        windows = await asyncio.gather(*(attach(c, bars) for c, bars in histories.items()))
        return {code: window for code, window in zip(histories, windows) if window}

    async def update_account(self, row, data, now, *, timelines=None, close_input=None):
        spec = Research.model_validate_json(row["spec"])
        book = json.loads(row["book"])
        session_close = now.replace(hour=15, minute=0, second=0, microsecond=0)
        if book["last"] == session_close.isoformat():
            return minute_poll.AccountOutcome.ALREADY_PROCESSED, session_close
        recipe = getattr(spec.rule, "recipe", None)
        timeline = (timelines or {}).get(recipe.base, []) if recipe else []
        codes = classic_universe.polling_codes(timeline, book, now-INTERVAL, now) if recipe else spec.codes
        panel = {c: data[c] if isinstance(data.get(c), list) else [] for c in codes}
        cutoff = now - minute_poll.CLOSE_DELAY
        closed = {c: [b for b in bars if b.observed_at <= cutoff] for c, bars in panel.items()}
        end = max((bars[-1].observed_at for bars in closed.values() if bars), default=None)
        seen = stamp()
        if not end or seen - end > INTERVAL:
            with self.db() as db:
                db.execute("UPDATE paper_account SET status=? WHERE id=? AND revision=? AND lifecycle='RUNNING'",
                           (minute_poll.WAITING_QUOTES, row["id"], row["revision"]))
                if seen >= session_close + INTERVAL:
                    minute_poll.reconcile_closed(db, seen)
            return minute_poll.AccountOutcome.NO_FRESH_BAR, end
        end = end.astimezone(SHANGHAI)
        if book.get("ridgeAllocation", {}).get("firstSession", "") > end.date().isoformat():
            return minute_poll.AccountOutcome.NO_FRESH_BAR, end
        if recipe:
            eligible = classic_universe.active_codes(classic_universe.as_of(timeline, end), book)
            closed = {c: closed[c] for c in eligible if c in closed}
        multi = isinstance(spec.rule, PythonRule) and (spec.rule.sdkVersion >= 2
                or book.get("controlRule", {}).get("sdkVersion", 1) >= 2)
        history = {c: bars[-(320 if multi else 49):] for c, bars in closed.items() if bars and bars[-1].observed_at == end}
        if len(history) < len(closed) and (
            seen - end < decision_inputs.PARTIAL_WAIT
            or decision_inputs.waiting_for_recovery((panel[c] for c in closed), end, seen)
        ):
            return minute_poll.AccountOutcome.WAITING_FOR_QUOTES, end
        last = max(book["last"] or row["started"], book.get("resumedAt", ""))
        if end.isoformat() <= last:
            return minute_poll.AccountOutcome.ALREADY_PROCESSED, end
        ready = seen

        def decision_clock():
            nonlocal ready
            ready = stamp()
            return ready

        unverified = []
        ordinary = not hasattr(self, "source_path")
        try:
            if isinstance(spec.rule, PythonRule) and spec.rule.exDateAccounting:
                if not history:
                    return minute_poll.AccountOutcome.WAITING_FOR_QUOTES, end
                received = history
                history = await self.forward_actions(received, book, row["started"], end)
                unverified = sorted(received.keys() - history.keys())
                if not history:
                    prices = {c: bars[-1].close for c, bars in received.items() if valid_bar(bars[-1])}
                    with self.db() as db:
                        return minute_poll.record_action_gap(db, row, end, stamp(), prices), end
                if multi:
                    enriched = await asyncio.gather(*(self.features.attach(c, bars, end, daily_window=bool(recipe) or spec.rule.sdkVersion == 5)
                                                      for c, bars in history.items()))
                    history = dict(zip(history, enriched))
                if spec.rule.sdkVersion == 5:
                    day = end.date().isoformat()
                    context = await asyncio.to_thread(
                        self.strategy_facts, self.path.parent, tuple(sorted(spec.codes)), (day,)
                    )
                    for code, bars in history.items():
                        bars[-1] = bars[-1].model_copy(update={"researchFacts": context.get(day, {}).get(code, {})})
                if stamp() - end > INTERVAL:
                    return minute_poll.AccountOutcome.NO_FRESH_BAR, end
                book.setdefault("lastObserved", {}).update({c: end.isoformat() for c in history})
            if getattr(spec.rule, "allocationPair", None):
                from .ridge_pair import advance_pair
                point = advance_pair(book, history, end, decision_clock, spec.codes, spec.capital)
            elif recipe:
                entry = classic_universe.as_of(timeline, end)
                execution = recipe if spec.rule.executionVersion == 2 else None
                def run_classic(ledger, rule_only=False):
                    if selection_clock(recipe.family, recipe.rebalance, end.strftime("%H:%M")):
                        with PythonStrategy(spec.rule.code, spec.rule.image, sdk_version=4) as runtime:
                            policy = spec.rule.capitalPolicy
                            if policy:
                                market = capital_policy.market_series(self.index_store, end.date(), 5)
                                runtime = capital_policy.ManagedSelection(runtime, policy.method, policy.leg, policy.fixed, market)
                            if recipe.family in RESEARCH_FAMILIES:
                                runtime = LiveAllocation(runtime, recipe, self.decision_url,
                                                         use_daily_signals=True, rule_only=rule_only or spec.rule.studyMode is not None,
                                                         lot_only=spec.rule.studyMode in ("LOTS", "LOTS_GATE"),
                                                         lot_gate=spec.rule.studyMode == "LOTS_GATE", clock=stamp)
                            return classic_study.step(ledger, history, entry, end, seen, spec.capital, runtime, stamp, execution=execution)
                    return classic_study.step(ledger, history, entry, end, seen, spec.capital, decision_clock=stamp, execution=execution)

                def classic_tick():
                    if recipe.family not in RESEARCH_FAMILIES:
                        return run_classic(book)
                    if not spec.rule.studyMode and "ruleShadow" not in book and not book["last"]:
                        book["ruleShadow"] = new_book(spec.capital)
                    issued = alpha.issue_daily(book, history, entry, recipe, end, lambda: self.alpha.for_version(row["id"]))
                    tick = run_classic(book)
                    observations = [(book, tick, "ai")]
                    if issued:
                        tick["dailyAlpha"] = issued
                    tick["actualRisk"] = investment_budget.risk_of(investment_budget.current_weights(book), history, recipe)[1]
                    tick["riskState"] = book.get("riskState", {}).copy()
                    alpha_outcomes.update(book, tick, history, end)
                    if "ruleShadow" in book:
                        shadow = book["ruleShadow"]
                        shadow["dailyAlpha"] = book.get("dailyAlpha", {})
                        shadow["dailyAlphaReferences"] = book.get("dailyAlphaReferences", {})
                        reference = run_classic(shadow, rule_only=True)
                        observations.append((shadow, reference, "rule"))
                        if reference.get("selection", {}).get("option"):
                            tick["ruleDecision"] = {k:reference["selection"][k] for k in ("option","targetShares","targets","optionReason","optionEconomics")}
                        if reference["events"]:
                            tick["ruleEvents"] = reference["events"]
                        tick["ruleComparison"] = dict(equity=reference["equity"], fees=shadow["fees"], fills=shadow["fills"],
                                                      aiEquity=tick["equity"], aiFees=book["fees"], aiFills=book["fills"])
                    announced = stamp()
                    tick["executionQualityEvents"] = []
                    for ledger, observation, source in observations:
                        synchronize_signals(ledger, observation, announced, require_window=ordinary)
                        tick["executionQualityEvents"].extend(execution_quality.capture(
                            ledger, observation, history, source, approved_at=announced.isoformat()))
                    return tick
                point = await asyncio.to_thread(classic_tick)
            else:
                point = await self.forward(book, spec.rule, spec, history, end, seen, decision_clock=decision_clock)
            limited = [c for c, bars in history.items() if getattr(bars[-1], "shortHistory", False)]
            if limited:
                point["shortHistory"] = limited
            if "controlRule" in book:
                rule = book["controlRule"]
                control_rule = PythonRule.model_validate(rule) if rule.get("kind") == "python" else Rule.model_validate(rule)
                control = await self.forward(book["control"], control_rule, spec, history, end, seen, decision_clock=stamp)
                # Both legs may trade only after the slower decision was available.
                announced = decision_clock()
                for ledger, tick in ((book, point), (book["control"], control)):
                    synchronize_signals(ledger, tick, announced, require_window=ordinary)
                point["control"] = control["equity"]
                point["controlEvents"] = control["events"]
            elif ordinary and not (recipe and recipe.family in RESEARCH_FAMILIES):
                synchronize_signals(book, point, None, require_window=True)
            if unverified:
                point["unverifiedActions"] = unverified
                for event in point["events"] + point.get("controlEvents", []):
                    if event.get("code") in unverified and event.get("reason") == "该股票行情缺失":
                        event["reason"] = "已收到行情，公司行为待核验"
        except Exception as error:
            log.warning("策略 %s 运行失败: %s", row["id"], type(error).__name__)
            with self.db() as db:
                db.execute("UPDATE paper_account SET status=? WHERE id=? AND revision=? AND lifecycle='RUNNING'",
                           ("策略运行失败，本时点未执行",row["id"],row["revision"]))
            return minute_poll.AccountOutcome.STRATEGY_ERROR, end
        journal = investment_journal.record(book, point) if recipe and recipe.family in RESEARCH_FAMILIES else []
        if isinstance(spec.rule, PythonRule) and spec.rule.sdkVersion == 5:
            strategy_feedback.observe(book, point, history, end)
        forward_attribution.record_marks(book, point)
        point["previousAt"] = last
        previous = datetime.fromisoformat(last).astimezone(SHANGHAI)
        # Count missing observations within today's two sessions, excluding the lunch break.
        morning = end.replace(hour=9, minute=35, second=0, microsecond=0)
        afternoon = morning.replace(hour=13, minute=5)
        point["missedBars"] = sum(
            previous < start + i * INTERVAL < end
            for start in (morning, afternoon) for i in range(24)
        )
        inputs = None
        if isinstance(spec.rule, Rule):
            sources = {code: window.source for code, window in panel.items() if isinstance(window, decision_inputs.QuoteWindow)}
            inputs = decision_inputs.encode(history, spec.codes, seen, ready, sources=sources)
        checked = None
        if unverified:
            status = "收盘估值不完整，部分证券公司行为待核验" if end == session_close else "部分证券公司行为待核验"
        elif end == session_close:
            status = minute_poll.CLOSED_STALE if book["stale"] else minute_poll.CLOSED
        else:
            status = "部分行情缺失，沿用最近估值" if book["stale"] else "已同步盘中行情"
        with self.db() as db:
            changed = db.execute("UPDATE paper_account SET book=?,revision=revision+1,status=? WHERE id=? AND revision=? AND lifecycle='RUNNING'",
                                 (dumps(book), status, row["id"], row["revision"]))
            if changed.rowcount == 1:
                db.execute("INSERT INTO paper_point VALUES(?,?,?)", (row["id"], point["at"], dumps(point)))
                if inputs is not None:
                    db.execute("INSERT INTO paper_decision_input VALUES(?,?,?)", (row["id"], point["at"], inputs))
                db.executemany("INSERT INTO paper_investment_event VALUES(?,?,?,?,?)",
                               [(row["id"], point["at"], i, r["code"], dumps(r)) for i, r in enumerate(journal)])
                # A suspension or a wait for the SQLite writer can outlast the quote window.
                # Check while the book, fills, inputs and journal are still one transaction.
                if ordinary:
                    checked = stamp()
                if checked and max(ready, checked) > end + INTERVAL:
                    db.rollback()
                    db.execute("UPDATE paper_account SET status=? WHERE id=? AND revision=? AND lifecycle='RUNNING'",
                               ("已超过五分钟决策窗口，本轮未入账", row["id"], row["revision"]))
                    return minute_poll.AccountOutcome.WINDOW_EXPIRED, end
        if checked and close_input is not None and isinstance(spec.rule, PythonRule):
            # Evidence is written with the attempt, outside the transaction that advances the book.
            close_input.update(histories=history, universe=closed.keys(), panel=panel, seen=seen, checked=checked)
        if changed.rowcount == 1 and allocation_observation.supports(row["id"], recipe):
            try:
                with self.db() as db:
                    allocation_observation.observe(
                        db, row["id"], point, history, book.get("actionWindows", {}), recipe, spec.capital, end, stamp(),
                    )
            except Exception:
                log.exception("allocation observation failed for account %s at %s", row["id"], end)
        outcome = minute_poll.AccountOutcome.COMMITTED if changed.rowcount == 1 else minute_poll.AccountOutcome.REVISION_CONFLICT
        return outcome, end

    async def forward(self, book, rule, spec, history, end, seen, decision_clock=None):
        if isinstance(rule, PythonRule):
            def compute():
                closing=rule.factorDiagnostics and end.strftime("%H:%M")=="15:00"
                with PythonStrategy(rule.code, rule.image, collect_factors=closing, sdk_version=rule.sdkVersion) as strategy:
                    point=advance(book,None,history,end,seen,spec.capital,universe=spec.codes,decide=strategy.decide,decision_clock=decision_clock)
                    if closing:
                        point["factorClose"]=dict(prices={c:rows[-1].close for c,rows in history.items()},
                                                  factors=strategy.factor_values,lastEx=dict(book.get("lastAction",{})))
                    return point
            return await asyncio.to_thread(compute)
        return advance(book, rule, history, end, seen, spec.capital, universe=spec.codes, decision_clock=decision_clock)

    async def run(self, stop):
        async with asyncio.TaskGroup() as workers:
            workers.create_task(minute_poll.guard_trading_hours(stop, stamp))
            workers.create_task(minute_poll.guard_trading_hours(stop, stamp, system_sleep=True))
            if not hasattr(self, "source_path"):
                workers.create_task(minute_watch.maintain(self, stop, stamp))
            reconcile = True
            while not stop.is_set():
                started = stamp()
                try:
                    if reconcile:
                        with self.db() as db:
                            minute_poll.reconcile_closed(db, started)
                        reconcile = False
                    await self._minute_poll(workers)
                except Exception:
                    log.exception("paper account update failed")
                delay = minute_poll.POLL_INTERVAL_SECONDS
                if minute_poll.polling_hours(started):
                    delay = min(delay, max(0., (minute_poll.next_close(started) - stamp()).total_seconds()))
                    await minute_poll.wait_for_poll(stop, delay)
                    continue
                try:
                    await asyncio.wait_for(stop.wait(), timeout=delay)
                except TimeoutError:
                    pass

    def routes(self):
        router = APIRouter(prefix="/v1/paper")
        router.get("/versions")(self.catalog)

        @router.post("/versions")
        async def create(spec: Research, auto_start: bool = False):
            return await self.research(spec, auto_start)

        @router.get("/versions/attribution/{version}")
        def attribution_report(version: int):
            return attribution.report(self, version)

        @router.get("/versions/learning/{version}")
        def learning_report(version: int, day: date | None = None):
            now = stamp()
            with self.db() as db:
                learning.schema(db)
                db.execute("BEGIN")
                return learning.snapshot(self, db, version, day or now.date(), now)

        @router.get("/versions/learning/{version}/entries/{entry}")
        def learning_evidence(version: int, entry: int):
            with self.db() as db:
                learning.schema(db)
                row = db.execute("SELECT evidence,result_evidence FROM paper_learning_entry WHERE version=? AND id=?",
                                 (version,entry)).fetchone()
                if not row:
                    raise HTTPException(404,"学习记录不存在")
                return dict(initial=json.loads(row[0]),result=json.loads(row[1]) if row[1] else None)

        @router.post("/versions/learning/{version}/entries")
        def register_learning(version: int, value: learning.Entry):
            return learning.register(self, version, value, stamp())

        @router.post("/versions/learning/{version}/entries/{entry}")
        def conclude_learning(version: int, entry: int, value: learning.Verdict):
            return learning.conclude(self, version, entry, value, stamp())

        router.get("/versions/pending-reviews")(self.pending_reviews)

        router.get("/versions/jobs")(self.jobs.list)

        @router.get("/versions/{version}/performance-ledger")
        def ledger_performance(version: int, source: Literal["HISTORY", "FORWARD"],
                               start: date | None = None, end: date | None = None):
            return performance_ledger.analyze(self, version, source, start, end)

        @router.get("/versions/{version}/factor-risk")
        def ledger_risk(version: int, source: Literal["HISTORY", "FORWARD"], day: date | None = None):
            return ledger_factor_risk.analyze(self, version, source, day)

        @router.get("/versions/{version}/portfolio-risk")
        def portfolio_risk(version: int, day: date | None = None, window: int = 60):
            if window not in (20, 60, 120):
                raise HTTPException(422, "风险窗口应为 20、60 或 120 个交易日")
            return account_risk.analyze(self, version, day, window)

        @router.post("/versions/desk-studies")
        def desk_study(query: desk_replay.StudyQuery):
            try:
                if query.checkThrough is not None and query.mode != "minuteExecution":
                    raise ValueError("指定检查时点仅用于盘中自动验收")
                if "horizonSection" in query.model_fields_set and (query.mode != "longHorizon" or not query.horizonSection):
                    raise ValueError("分页仅限已登记的跨年研究栏目")
                if query.mode in ("longHorizon", "longHorizonIncome", "longHorizonEarnings", "longHorizonFactors"):
                    if query.version != 1 or query.model_fields_set - {"version", "mode", "horizonSection"}:
                        raise ValueError("长周期选股仅支持已封存的第一版研究")
                    if query.mode == "longHorizonFactors":
                        from ..long_horizon import factor_public
                        return Response(factor_public.payload(self.path.parent, direct=True), media_type="application/json")
                    from ..long_horizon import desk, earnings_public, income_public
                    if query.mode == "longHorizonIncome":
                        return income_public.report(self.path.parent)
                    if query.mode == "longHorizonEarnings":
                        return earnings_public.report(self.path.parent)
                    return JSONResponse(desk.report(self.path, inline_income=False, section=query.horizonSection))
                if query.mode == "minuteExecution":
                    if query.version != 1:
                        raise ValueError("盘中自动验收为普通模拟全账户报告")
                    return minute_watch.inspect(self, stamp(), query.date, through=query.checkThrough)
                if query.mode == "minuteSources":
                    from .existing_strategy_forward import MOMENTUM_KEY
                    from .minute_review import source_history
                    if query.version != 1:
                        raise ValueError("行情来源核验以原规则账户 #1 为基准")
                    with self.db() as db:
                        db.execute("BEGIN")
                        return source_history(db, query.date, stamp(), MOMENTUM_KEY)
                if query.mode == "momentumExecution":
                    from . import momentum_execution
                    return momentum_execution.report(self.path, query.version, query.date, stamp(),
                                                     forward=query.cohortWindow == "registered")
                if query.mode in ("momentumTrial", "momentumSelection"):
                    from . import momentum_experiment
                    return momentum_experiment.report(self.path, query.version, query.date, stamp(),
                                                      selection=query.mode == "momentumSelection")
                if query.mode in ("personalResearch", "personalTrial"):
                    from . import personal_desk, personal_jobs
                    return personal_desk.handle(personal_jobs.isolated(self), query, stamp())
                from . import opportunity_terminal as terminal
                if query.mode=="eventPopulation":
                    return terminal.event_page(self.path.parent,query.page,query.eventKind,query.query,query.economic)
                if query.mode=="opportunityDesk":
                    return terminal.opportunity(self.path.parent,query.date)
                if query.mode == "accountMonitor":
                    from .account_monitor import snapshot as account_snapshot
                    return account_snapshot(self, query.accountIds, stamp())
                if query.mode=="accountRanking":
                    return terminal.leaderboard(self,query.compareDate,query.date)
                if query.mode=="accountControl":
                    return terminal.control(self,query.account,query.action)
                if query.mode == "alphaRegistry":
                    from .alpha_registry import snapshot
                    return snapshot(self.path.parent)
                if query.mode == "alphaPair":
                    from .alpha_daily import get
                    return {"pair": get(self.path.parent / "a03-research-pair.json")}
                if query.mode == "alphaTrial":
                    from .cross_trial_report import report
                    return report(self, query.researchJob, query.trialPhase, query.trialSource)
                if query.mode == "alphaRegimes":
                    from .cross_regime_report import report
                    return report(self, query.researchJob, query.researchFamily, query.trialPhase, query.trialSource)
                if query.mode == "alphaDecay":
                    from .cross_decay_report import report
                    return report(self, query)
                if query.mode == "alphaMix":
                    from .cross_mix_report import report
                    return report(self, query)
                if query.mode == "alphaMixCheck":
                    from .cross_mix_observation import check
                    return check(self, query)
                if query.mode == "alphaMixCohort":
                    from .cross_mix_cohort import report
                    return report(self, query.cohortWindow, query.researchJob, query.second)
                if query.mode == "alphaSelection":
                    from .cross_job import selection_day
                    return selection_day(self.jobs, query.researchJob, query.researchFamily, query.date)
                if query.mode == "alphaResearch":
                    from .alpha_daily import snapshot
                    from .cross_job import reports as cross_reports
                    from .existing_strategy_forward import capital_status, momentum_status, ridge_pair_status
                    from .existing_strategy_study import summaries
                    from .minute_review import review as minute_review
                    with self.db() as db:
                        validation = momentum_status(db, query.date, self.index_store)
                        capital_forward = capital_status(db, query.date)
                        ridge_forward = ridge_pair_status(db, query.date)
                        live_audit = minute_review(db, query.date, comparison_id=validation["id"] if validation else None)
                    return {**snapshot(self.path.parent, query.date), "pythonResearch": daily_python.reports(self.jobs),
                            "crossResearch": cross_reports(self.jobs, query.researchJob), "existingStudies": summaries(self.path.parent, query.date),
                            "ridgeForward": ridge_forward, "momentumForward": validation, "capitalForward": capital_forward, "minuteAudit": live_audit}
                if query.mode == "capitalPreview":
                    return managed_portfolio.capital_preview(self, query)
                return desk_replay.analyze(self, query)
            except (ValueError, FileNotFoundError) as exc:
                raise HTTPException(422, "缺少冻结行情文件" if isinstance(exc, FileNotFoundError) else str(exc)) from exc

        @router.post("/versions/daily-matrix")
        def daily_feature_matrix(request: daily_matrix.MatrixQuery):
            try:
                return daily_matrix.query(self.path.parent / "discovery-research", request, stamp())
            except (ValueError, KeyError) as exc:
                raise HTTPException(422, "读取归档截面失败：" + str(exc)) from exc

        @router.get("/versions/portfolios")
        def managed_list():
            return managed_portfolio.list_saved(self)

        @router.post("/versions/portfolios")
        def managed_save(spec: managed_portfolio.PortfolioSpec):
            try:
                return managed_portfolio.save(self, spec, stamp())
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc

        @router.get("/versions/portfolios/{pid}")
        def managed_read(pid: int):
            return managed_portfolio.read(self, pid)

        @router.post("/versions/portfolios/{pid}/orders")
        def portfolio_order_journal(pid: int, query: portfolio_orders.OrderQuery):
            return portfolio_orders.read(self, pid, query)

        @router.post("/versions/portfolios/{pid}/orders/amend")
        def amend_portfolio_order(pid: int, change: portfolio_orders.Amendment):
            try:
                return portfolio_orders.amend(self, pid, change, stamp())
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc

        @router.post("/versions/portfolios/{pid}/risk-plan")
        def managed_risk_plan(pid: int, query: managed_portfolio.RiskTrial):
            try:
                return managed_portfolio.risk_trial(self, pid, query)
            except (ValueError, FileNotFoundError) as exc:
                raise HTTPException(422, "缺少冻结行情文件" if isinstance(exc, FileNotFoundError) else str(exc)) from exc

        @router.post("/versions/portfolios/{pid}/{action}")
        def managed_action(pid: int, action: Literal["backtest", "start", "pause"]):
            try:
                if action == "backtest":
                    return managed_portfolio.request_backtest(self, pid)
                return managed_portfolio.control(self, pid, action, stamp())
            except (ValueError, FileNotFoundError) as exc:
                raise HTTPException(422, "缺少冻结行情文件" if isinstance(exc, FileNotFoundError) else str(exc)) from exc

        @router.get("/versions/strategy-baskets")
        def basket_sources():
            return strategy_basket.catalog(self)

        @router.post("/versions/strategy-baskets/save")
        def save_basket(query: strategy_basket.Basket):
            return strategy_basket.save(self, query)

        @router.post("/versions/strategy-baskets")
        def observe_basket(query: strategy_basket.Basket):
            return strategy_basket.analyze(self, query)

        @router.get("/versions/capital-studies")
        def capital_catalog():
            return capital_study.catalog(self)

        @router.get("/versions/capital-studies/market")
        def capital_market():
            return list(capital_policy.market_series(self.index_store, stamp().date()).values())

        @router.post("/versions/capital-studies/source/{version}")
        def run_capital(version: int, method: capital_policy.Method):
            try:
                return capital_study.run(self, version, method)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc

        @router.get("/versions/capital-studies/{study_id}")
        def read_capital(study_id: int):
            return capital_study.read(self, study_id)

        @router.post("/versions/capital-studies/{study_id}/accounts")
        def deploy_capital(study_id: int):
            return capital_study.deploy(self, study_id)

        @router.post("/versions/portfolio-allocation")
        def portfolio_allocation(query: allocation_view.AllocationQuery):
            return allocation_view.analyze(self, query)

        @router.post("/versions/asset-pricing")
        def price_assets(query: asset_pricing.Query):
            try:
                return asset_pricing.analyze(self, query, stamp())
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc

        @router.post("/versions/financial-research")
        def panel_study(query: research_panel.PanelQuery):
            try:
                return panel_statistics.analyze(self.path.parent, self.index_store, query, stamp())
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc

        @router.post("/versions/financial-statistics")
        def financial_study(value: financial_statistics.StatisticsQuery):
            try:
                return financial_statistics.analyze(self.index_store, value)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc

        @router.get("/versions/research-center/sources")
        def center_sources():
            return autonomous_quant.catalog(self)

        @router.post("/versions/research-center/compute")
        def compute_study(value: autonomous_quant.StudyInput):
            try:
                return autonomous_quant.execute(self, value)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc

        @router.get("/versions/walk-forward/{version}")
        def walks(version: int):
            return walk_forward.results(self, version)

        @router.post("/versions/walk-forward/{version}")
        def walk(version: int, value: walk_forward.WalkRequest):
            try:
                return walk_forward.enqueue(self, version, value)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc

        @router.get("/versions/grids/{version}")
        def grid_results(version: int):
            return parameter_grid.results(self, version)

        @router.post("/versions/grids/{version}")
        def run_grid(version: int, value: parameter_grid.GridRequest):
            try:
                return parameter_grid.enqueue(self, version, value)
            except ValueError as exc:
                raise HTTPException(422,str(exc)) from exc

        @router.get("/versions/factors")
        def factors():
            return self.jobs.factor_assets()

        @router.get("/versions/factors/{asset}")
        def factor(asset: str):
            result=self.jobs.factor_assets(asset)
            if result is None:
                raise HTTPException(404,"因子版本不存在")
            return result

        router.get("/versions/datasets")(self.datasets.list)

        @router.post("/versions/datasets/pools")
        def sync_pool(codes: Annotated[list[Annotated[str,Field(pattern=r"^(00|30|60|68)[0-9]{4}$")]],Field(max_length=48)]):
            self.datasets.register(codes,current_pool=True)
            return {"registered":len(set(codes))}

        @router.get("/versions/jobs/{job}/evidence")
        def evidence(job: int):
            with self.db() as db:
                self.jobs.schema(db)
                if not db.execute("SELECT 1 FROM paper_job WHERE id=?",(job,)).fetchone():
                    raise HTTPException(404,"研究任务不存在")
            return [self.jobs.trial_view(t) for t in self.jobs.trials(job)]

        @router.post("/versions/jobs")
        def queue(value: ClassicRequest | RidgeRequest | JobRequest):
            try:
                return self.jobs.enqueue(value)
            except ValueError as exc:
                raise HTTPException(422,str(exc)) from exc

        @router.post("/versions/jobs/{job}/retry")
        def retry(job: int):
            try:
                return self.jobs.retry(job)
            except ValueError as exc:
                raise HTTPException(422,str(exc)) from exc

        @router.get("/versions/{version}")
        def read(version: int, day: str = ""):
            return self.detail(version, day)

        @router.post("/versions/{version}/review")
        def review(version: int, value: Review):
            return self.save_review(version, value)

        @router.post("/versions/{version}/replay")
        def replay(version: int):
            try:
                return self.jobs.replay(version)
            except ValueError as exc:
                raise HTTPException(422,str(exc)) from exc

        @router.post("/versions/{version}/state/{state}")
        def transition(version: int, state: Literal["RUNNING","PAUSED","STOPPED","ARCHIVED"]):
            return self.transition(version, state)

        @router.post("/versions/{version}/deploy")
        def deploy(version: int):
            return self.deploy(version)
        return router
