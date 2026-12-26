"""Stream a common read-only minute source for the tail and 09:35 scan studies."""
from datetime import date, timedelta

from finscope_market_data.overnight.models import MinuteBar


def sessions(db, dates, counts, signature):
    for day in dates:
        market = {}
        end = str(date.fromisoformat(day) + timedelta(days=1))
        for code in counts:
            records = db.execute("""SELECT ended_at,payload FROM overnight_historical_minute
                WHERE code=? AND ended_at>=? AND ended_at<? ORDER BY ended_at""", (code, day, end))
            bars = {}
            for stamp, payload in records:
                key = stamp[11:16]
                bar = MinuteBar.model_validate_json(payload)
                if stamp != bar.ended_at.isoformat() or key in bars:
                    raise ValueError('Conflicting or duplicate historical minute')
                bars[key] = bar
                signature.update(f'{code}\t{stamp}\t{payload}\n'.encode())
            if bars:
                market[code] = bars
                counts[code] += len(bars)
        yield day, market
