"""Small dated account excerpts used to ground daily strategy ideas."""

import json
from .alpha_trials import read


def account_feedback(root, accounts):
    out = []
    for a in accounts:
        row = {k: a[k] for k in ("id", "at", "capital", "net", "pool", "fees", "fills")}
        row["feeShare"] = a["fees"] / a["capital"]
        if a["id"] == 1:
            row["missedLeaders"] = [s for s in a["stocks"] if s["net"] > 0 and not s["held"]][:4]
        out.append(row)
    with read(root, "paper-trading.db") as db:
        for num in (17, 18):
            last = db.execute(
                """SELECT point FROM paper_point WHERE id=? AND json_type(point,'$.selection')='object'
                    ORDER BY at DESC LIMIT 1""",
                (num,),
            ).fetchone()
            if not last:
                out.append(dict(id=num, status="尚无决策记录"))
                continue
            v = json.loads(last[0])
            s = v["selection"]
            out.append(
                dict(
                    id=num,
                    at=v["at"],
                    reason=str(v.get("reason", ""))[:280],
                    targets=s.get("targets", {}),
                    candidates=len(s.get("candidates", [])),
                    rule=v.get("ruleDecision", {}).get("option"),
                    model=(s.get("ai") or {}).get("model"),
                    modelOption=(s.get("ai") or {}).get("option"),
                    modelReason=str(
                        (s.get("ai") or {}).get("modelReason") or (s.get("ai") or {}).get("reason") or ""
                    )[:700],
                    answeredAt=(s.get("ai") or {}).get("answeredAt"),
                    events=[
                        {k: e.get(k) for k in ("code", "action", "side", "reason")}
                        for e in v.get("events", [])[:4]
                    ],
                )
            )
        for row in out:
            if row["id"] == 2:
                recent = db.execute("""SELECT json_extract(e.value,'$.code'),json_extract(e.value,'$.side'),p.at,
                           json_extract(e.value,'$.fee') FROM paper_point p,json_each(p.point,'$.events') e
                           WHERE p.id=2 AND json_extract(e.value,'$.action')='成交' ORDER BY p.at DESC LIMIT 12""").fetchall()
                row["recentTrades"] = [dict(code=c, side=s, at=t, fee=f) for c, s, t, f in recent]
    return out
