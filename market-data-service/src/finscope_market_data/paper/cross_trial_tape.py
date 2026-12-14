"""Use official daily marks and the same first raw five-minute window as forward accounts."""
from collections import defaultdict

from . import cross_live
from .cross_execution import ArchivedTape


class OpeningTape:
    def __init__(self, daily, days):
        self.daily = daily
        self.minutes = ArchivedTape(daily.root, days[0], days[-1])
        self.gaps = defaultdict(set)
        self.by_book = defaultdict(set)

    def prepare(self, requests, fill):
        self.minutes.warm(requests, fill)

    def actions(self, code, day):
        return self.daily.actions(code, day)

    def closes(self, day, codes):
        return self.daily.closes(day, codes)

    def openings(self, day, codes):
        self.minutes.warm(dict.fromkeys(codes, [day]))
        return self.minutes.openings(day, codes)

    def match(self, book, target, raw, opening, retry):
        codes = target.keys() | book["positions"].keys()
        for code in codes - raw.keys():
            self.gaps[code].add(str(opening.date()))
            self.by_book[id(book)].add((str(opening.date()), code))
        return cross_live.match_targets(book, target, raw, opening, retry)
