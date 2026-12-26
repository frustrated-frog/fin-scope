from copy import deepcopy
from datetime import date, timedelta

import pytest

from finscope_market_data.overnight import morning_leaders


def day(offset=0):
    signal = date(2026, 8, 1) + timedelta(days=offset)
    # The first three base names and the first, second and fourth trial names are reserved.
    rows = [dict(code=str(i), cutoff='14:45', base=b, trial=t, trade=y, price=p)
            for i, (b, t, y, p) in enumerate([
                (.49, .49, True, True), (.48, .48, None, False), (.47, .41, False, False),
                (.42, .46, True, True), (.40, .40, True, True), (.39, .38, None, True)])]
    return dict(day=str(signal), targetDay=str(signal + timedelta(days=1)), latest=rows)


def test_fixed_three_is_independent_of_the_direction_threshold_and_missing_labels():
    sample = day()
    result = morning_leaders.compare([[sample]], 'trade')
    s = result['shared']
    assert s == result['strict']
    assert s['slots'] == 3 and s['baseUp'] == 1 and s['trialUp'] == 2
    assert s['poolUp'] == pytest.approx(1.5)
    assert s['replaced'] == s['baseMissing'] == s['trialMissing'] == 1
    assert s['gain'] == s['gainLower'] == s['gainUpper'] == 1
    assert 'gainBlockInterval95' not in s
    rows = sample['latest']
    rows[2]['trade'] = None
    rows[3]['trade'] = None
    missing = morning_leaders.compare([[sample]], 'trade')['shared']
    assert missing['gain'] == 0 and missing['gainLower'] == -1 and missing['gainUpper'] == 1
    assert missing['baseMissing'] == missing['trialMissing'] == 2
    priced = morning_leaders.compare([[sample]], 'price')['shared']
    assert priced['baseMissing'] == priced['trialMissing'] == 0
    assert priced['gain'] == 1 and priced['poolUp'] == 2


def test_only_the_remaining_slot_is_split_and_the_order_of_tied_stocks_does_not_matter():
    sample = day()
    rows = sample['latest']
    rows[2]['trial'] = rows[3]['trial']
    result = morning_leaders.compare([[sample]], 'trade')
    assert result['tied'] == 1 and result['strict'] is None
    assert result['shared']['trialUp'] == 1.5
    assert result['shared']['replaced'] == .5
    rows.reverse()
    assert morning_leaders.compare([[sample]], 'trade') == result
    for row in rows:
        row['trial'] = .5
    value = morning_leaders.compare([[sample]], 'trade')['shared']
    assert value['excess'] == value['excessLower'] == value['excessUpper'] == 0


def test_a_stock_missing_in_opposite_swaps_cancels_and_offsets_do_not_inflate_evidence():
    series = [day(i) for i in range(23)]
    for sample in series:
        sample['latest'][2]['trade'] = None
    reverse = deepcopy(series)
    for sample in reverse:
        for row in sample['latest']:
            row['base'], row['trial'] = row['trial'], row['base']
    result = morning_leaders.compare([series, reverse], 'trade')['shared']
    assert result['days'] == 23 and result['slots'] == 69 and result['replaced'] == 23
    assert result['gainLower'] == result['gainUpper'] == result['gain'] == 0
    assert result['gainBlockInterval95'] == [0., 0.]
    first = morning_leaders.compare([series], 'trade')
    assert first['shared']['gainBlockInterval95'] == pytest.approx([1 / 3, 1 / 3])
    assert morning_leaders.compare([series] * 20, 'trade') == first
    reverse[0]['latest'][0]['trial'] = reverse[0]['latest'][2]['trial']
    reverse[0]['latest'][3]['trial'] = reverse[0]['latest'][2]['trial']
    paired = morning_leaders.compare([series, reverse], 'trade')
    assert paired['strict']['days'] == 22 and paired['shared']['days'] == 23


def test_missing_days_inconsistent_samples_and_nonprobabilities_are_rejected():
    empty = day()
    empty['latest'] = empty['latest'][:5]
    assert morning_leaders.compare([[empty]], 'price') == dict(limit=3, short=1, tied=0, strict=None, shared=None)
    with pytest.raises(ValueError, match='ordered'):
        morning_leaders.compare([[day(), day()]], 'price')
    with pytest.raises(ValueError):
        morning_leaders.compare([[day()], []], 'price')
    for change in [dict(cutoff='14:30'), dict(price=False), dict(code='1'), dict(price=1),
                   dict(base=float('nan')), dict(trial=1.1)]:
        other = day()
        other['latest'][0].update(change)
        with pytest.raises(ValueError):
            morning_leaders.compare([[day()], [other]], 'price')
