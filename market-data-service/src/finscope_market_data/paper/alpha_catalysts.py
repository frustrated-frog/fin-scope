"""Historical event archive cache."""
from collections import defaultdict
from .releases.events_v1 import NewsArchive, issuer_event, active_benefits


class FrozenNews:
    """Freeze only matched issuer events and feed coverage for this fixed comparison."""

    def __init__(self, root, database, first, last):
        import json

        self.file = root / f"alpha-news-windows-v2-{first}-{last}.json"
        self.source = None
        if self.file.exists():
            self.archive = json.loads(self.file.read_bytes())
        else:
            if not database or not database.is_file():
                raise ValueError("冻结历史催化需要可读取的 FinScope 新闻库")
            self.source = NewsArchive(database, first, last)
            self.archive = {"versions": len(self.source.rows), "windows": {}}

    def window(self, start, cutoff, names):
        key = start + "/" + cutoff
        if self.source is not None:
            events, feeds = self.source.window(start, cutoff, names)
            self.archive["windows"][key] = [dict(events), {d: sorted(v) for d, v in feeds.items()}]
        events, feeds = self.archive["windows"][key]
        return events, defaultdict(set, feeds)

    def seal(self):
        if self.source is not None:
            from .alpha_daily import save

            save(self.file, self.archive)
