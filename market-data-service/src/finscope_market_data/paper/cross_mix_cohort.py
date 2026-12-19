"""One common window for every registered pair, including idle and identical strategies."""

from datetime import datetime
from itertools import combinations

from ..portfolio_statistics import common_return_days
from . import cross_mix as mix
from . import cross_mix_observation as watch
from . import cross_mix_report as desk
from .alpha_daily import get
from .cross_execution import ArchivedTape
from .engine import SHANGHAI


def read_member(db, lab, enrolled, base, cutoff):
    # Resolve each frozen job by ID even if newer studies have pushed it off the latest research page.
    job = enrolled["job"]
    records = desk.catalog(db, job, None, "forward", pair_only=True)
    for info, study in records:
        if info["job"] == job and info["family"] == enrolled["family"]:
            series = desk.read_series(db, lab, info, study, "forward", cutoff)
            if watch.member(series, base) != enrolled:
                raise ValueError("冻结版本或登记起点的权益、持仓与原档不符")
            return series
    raise ValueError("找不到原登记研究或其冻结模拟")


def compare_all(books, base, schedule, window, selection=None):
    """Preserve the close before the first common return, together with its actual holdings."""
    days = common_return_days(*(s.intervals for s in books))
    if window == "prior":
        days = [d for d in days if d <= base]
        if not days or days[-1] != base:
            raise ValueError("登记前缺少截至基期的全员共同模拟日")
    else:
        days = [d for d in days if d > base]
        if not days:
            return {"days": 0, "reason": "等待全部登记账户首次共同结算"}
        if days != schedule[: len(days)] or books[0].intervals[days[0]][0] != base:
            raise ValueError("全组共同结算与预登记观察日程不符")
    aligned = [mix.Series(s.info, s.closes, {d: s.intervals[d] for d in days}) for s in books]
    if selection:
        left, right = [s for s in aligned if s.info["job"] in selection]
        return {"selected": {"jobs": [left.info["job"], right.info["job"]], **mix.compare(left, right)}}
    pairs = []
    for left, right in combinations(aligned, 2):
        summary = watch.summary(left, right)
        pairs.append({"jobs": [left.info["job"], right.info["job"]], **summary})
    return {"base": pairs[0]["base"], "end": days[-1], "days": len(days), "pairs": pairs}


def report(lab, window, job=None, second=None):
    now = datetime.now(SHANGHAI)
    result = {"window": window}
    try:
        archive = get(watch.path(lab.path.parent))
        if not archive:
            return result | {"reason": "尚未登记独立组合观察"}
        days = watch.validate(archive, now)
        selection = {job, second} if job is not None or second is not None else None
        if selection and (len(selection) != 2 or not selection <= {m["job"] for m in archive["members"]}):
            return result | {"reason": "逐日核对需要两项不同的登记研究"}
        result["registration"] = watch.registration(archive, days)
        # The earlier window cannot see later settlements or retrospective rights confirmations.
        cutoff = (
            datetime.fromisoformat(archive["createdAt"]).astimezone(SHANGHAI)
            if window == "prior"
            else watch.observation_cutoff(days, now)
        )
        members, books = [], []
        with ArchivedTape.read(lab.path) as db:
            db.execute("BEGIN")
            for enrolled in sorted(archive["members"], key=lambda m: m["job"]):
                info = {k: enrolled[k] for k in ("job", "family", "version")}
                try:
                    book = read_member(db, lab, enrolled, archive["base"], cutoff)
                    books.append(book)
                    info.update(name=book.info["name"], end=book.info["end"])
                except ValueError as error:
                    info["reason"] = str(error)
                members.append(info)
        result["members"] = members
        if len(books) != len(members):
            return result | {"reason": "部分成员尚未核平，保留原登记范围，暂停全组比较"}
        return result | compare_all(books, archive["base"], days, window, selection)
    except (OSError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError):
        return result | {"reason": "预登记观察档案或收盘记录不完整"}
    except ValueError as error:
        return result | {"reason": str(error)}
