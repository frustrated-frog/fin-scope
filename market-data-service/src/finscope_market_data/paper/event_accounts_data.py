"""Cache restatement-aware annual fundamentals used only for issuer-event research."""

import asyncio
from pathlib import Path
from ..providers.event_financials import annual
from ..providers.http import ProviderHttpClient
from .alpha_daily import save


async def build(root, through):
    client = ProviderHttpClient()
    out = {}
    for year in range(through - 3, through):
        for code, record in (await annual(client, year)).items():
            out.setdefault(code, []).append(record)
    save(root / "event-annual-reports.json", out)
    print("年度财报公司", len(out), flush=True)


if __name__ == "__main__":
    from .alpha_trials import END

    asyncio.run(build(Path("data"), int(END[:4])))
