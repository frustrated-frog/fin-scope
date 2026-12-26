"""Replay archived opening probabilities and matched ranks across a change in data coverage.

For each disjoint list use --series WARMUP DEVELOPMENT BEFORE REFRESHED [LATER ...].
BEFORE and REFRESHED cover the same dates. Only REFRESHED enters rolling training.
Use --no-before and omit BEFORE for panels without a coverage comparison.
Use --database for a read-only one-price check, then --evidence REPORT to reproduce it offline.
"""
import argparse
from contextlib import closing, nullcontext
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from finscope_market_data.overnight import opening_ceiling, opening_resolution, opening_shape, opening_update
from finscope_market_data.overnight import opening_activity_shift, opening_flat_history, opening_transfer
from finscope_market_data.overnight import opening_transfer_metrics
from finscope_market_data.overnight.return_distribution import digest


def evaluate(series, *, db=None, evidence=None, resolution=False, no_before=False, flat_history=False,
             activity_shift=False):
    flat_history = flat_history or activity_shift
    if evidence is not None and (db is not None or evidence.get('version') != opening_transfer.VERSION
                                 or bool(evidence.get('noBefore')) != no_before
                                 or len(evidence['groups']) != len(series)):
        raise ValueError('Expected a matching archived evaluation')
    groups = []
    for i, paths in enumerate(series):
        if len(paths) < (3 if no_before else 4):
            raise ValueError('Missing warmup, development or evaluation archive')
        archives = [json.loads(path.read_text()) for path in paths]
        sources = [{'name': path.name, 'id': digest(data)} for path, data in zip(paths, archives)]
        marks = None
        if evidence is not None:
            group = evidence['groups'][i]
            if group['inputs'] != sources or group['priceId'] != digest(group['prices']):
                raise ValueError('Changed archive or price evidence')
            marks = group['prices']
        if no_before:
            archives.insert(2, None)
        result = opening_transfer.replay(*archives, db=db, marks=marks, resolution=resolution,
                                         flat_history=flat_history, activity_shift=activity_shift)
        groups.append({**result, 'inputs': sources, 'priceId': digest(result['prices'])})
    periods = opening_transfer_metrics.summarize(groups)
    return {'version': opening_transfer.VERSION, 'origin': 'FIXED_LIST_REPLAY', 'eligible': False,
            'corporateActionScreened': False, 'securityNamesScreened': False,
            'onePriceChecked': db is not None or bool(evidence and evidence['onePriceChecked']),
            **({'resolutionVersion': opening_resolution.VERSION,
                'combined': opening_transfer_metrics.combined(groups)} if resolution or flat_history else {}),
            **({'flatHistoryVersion': opening_flat_history.VERSION} if flat_history else {}),
            **({'activityShiftVersion': opening_activity_shift.VERSION} if activity_shift else {}),
            **({'noBefore': True} if no_before else {}),
            'blendVersion': opening_update.BLEND_VERSION, 'ceilingVersion': opening_ceiling.VERSION,
            'shapeVersion': opening_shape.VERSION, 'groups': groups,
            'periods': periods}


def selection_markdown(report):
    history = 'flatHistoryVersion' in report
    shift = 'activityShiftVersion' in report
    base, trial = ('resolution', 'flatHistory') if history else ('probability', 'resolution')
    before, after = ('平盘量价', '个股平盘修正') if history else ('基础版', '试验')
    comparison = '平盘量价与个股平盘修正' if history else '基础版与平盘量价试验'
    if shift:
        base, trial = 'flatHistory', 'activityShift'
        before, after = '个股平盘修正', '量价条件修正'
        comparison = before + '与' + after
    previous_column = '原方法命中' if history else '基础命中'
    months, total = opening_transfer_metrics.monthly_selection(report['groups'], base=base, trial=trial)
    names = sum(len(g['codes']) for g in report['groups'])
    lines = ['# 开盘方向试验逐月复盘', '',
             f'固定名单 {names} 只，比较 09:35 至 10:00 的{comparison}。'
             '只计原始十点标签，平盘算未涨。按日滚动训练，未逐日核验证券名称及除权，结果仅作历史回放。', '']
    if not total:
        return '\n'.join([*lines, '没有可配对的样本。', ''])
    scored = report['combined']['move']
    if (total['samples'], total['base'], total['trial']) != (
            scored['samples'], scored[base]['correct'], scored[trial]['correct']):
        raise ValueError('Monthly comparisons do not reconcile to the paired scores')
    lines.extend([f"共 {total['days']} 日，{total['samples']:,} 条。"
                  f"{before} {total['base'] / total['samples']:.2%}，{after} {total['trial'] / total['samples']:.2%}。"
                  f"全猜上涨命中 {scored['allUp']:,} 条，全猜未涨命中 {scored['allNonUp']:,} 条。", '',
                  f'| 月份 | 天数 | 样本 | {previous_column} | 试验命中 | 净增 | 判涨数量贡献 | 选股贡献 |',
                  '|---|---:|---:|---:|---:|---:|---:|---:|'])
    for month, row in [*months.items(), ('合计', total)]:
        lines.append(f"| {month} | {row['days']} | {row['samples']:,} | {row['base']:,} | {row['trial']:,} | "
                     f"{row['gain']:+,} | {row['callCountEffect']:+,.2f} | {row['stockEffect']:+,.2f} |")
    lines.extend(['', '贡献单位为命中条数。每天在每份独立训练的名单内，分别保留两种方法的判涨数量，'
                  '计算随机选出相同数量股票时的预期命中数。两者的预期差计入判涨数量贡献，'
                  '其余差额计入选股贡献。预期值可以是小数。', ''])
    if shift:
        old, new = scored[base], scored[trial]
        flips = scored['activityShiftChanges']
        lines.extend(['## 判涨变化', '',
                      f"改判上涨后多抓到 {flips['recovered']:,} 次上涨，新增 {flips['falseAlarms']:,} 次误报。"
                      f"改判未涨后少抓到 {flips['missed']:,} 次上涨，避免 {flips['avoided']:,} 次误报。"
                      f"按日等权 Brier 从 {old['dailyBrier']:.6f} 变为 {new['dailyBrier']:.6f}。", ''])
    elif history:
        old, new = scored[base], scored[trial]
        lines.extend([f"减少 {old['falseAlarms'] - new['falseAlarms']:,} 次误报，同时少抓到 "
                      f"{old['hits'] - new['hits']:,} 次上涨，{scored['flatHistoryFallbacks']:,} 条沿用原方法。"
                      f"按日等权 Brier 从 {old['dailyBrier']:.6f} 变为 {new['dailyBrier']:.6f}。", '',
                      f"各组在已结算样本内保留修正后的判涨数量，用原方法重排命中 "
                      f"{scored['flatHistorySameCount']:,} 条。该对照只用于事后分析。", ''])
    if history:
        first, second = (before, after) if shift else ('量价', '修正')
        if quota := scored.get(trial + 'Quota'):
            lines.extend(['## 固定原判涨名额', '',
                          f'每天每份名单先用{first}概率超过 50% 的只数确定名额，再按{second}概率取相同数量。'
                          '两边均先排再结算，缺结算不递补。'
                          f"跳过边界并列 {quota['tied']} 组、概率不齐 {quota['incomplete']} 组。", '',
                          f"共 {quota['slots']:,} 个名额，换股 {quota['replaced']:,} 次。"
                          f"{first}确认上涨 {quota['baseUp']:,} 次，缺结算 {quota['baseMissing']:,} 次。"
                          f"{second}确认上涨 {quota['trialUp']:,} 次，缺结算 {quota['trialMissing']:,} 次。"
                          f"仅对换入换出且缺结算的股票分别取最差和最好结果，"
                          f"上涨次数差介于 {quota['minGain']:+,} 与 {quota['maxGain']:+,} 之间。", ''])
    if 'gainBlockInterval95' in total:
        for title, key in [('命中率净增', 'gain'), ('其中选股贡献', 'stock')]:
            low, high = total[key + 'BlockInterval95']
            lines.append(f'- {title}的 95% 区间为 {low * 100:+.2f} 至 {high * 100:+.2f} 个百分点。')
        lines.extend(['', '将同日各组放在一起，按连续 5 个有样本的交易日循环分块，重采样 5,000 次。'
                      '区间描述这段历史中的波动，未校正多次试验，也不能证明未来有效。'])
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--series', action='append', nargs='+', required=True, type=Path)
    parser.add_argument('--no-before', action='store_true', help='Omit the earlier coverage archive')
    parser.add_argument('--resolution', action='store_true', help='Include the shadow price-grid and shape probability')
    parser.add_argument('--flat-history', action='store_true', help='Compare stock-specific flat risk to --resolution')
    parser.add_argument('--activity-shift', action='store_true', help='Compare conditional odds to --flat-history')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--database', type=Path)
    source.add_argument('--evidence', type=Path)
    parser.add_argument('--output', type=Path, default=Path('data/overnight-opening-transfer'))
    args = parser.parse_args()
    evidence = json.loads(args.evidence.read_text()) if args.evidence else None
    connection = sqlite3.connect(args.database.resolve().as_uri() + '?mode=ro') if args.database else None
    with closing(connection) if connection else nullcontext() as db:
        if db is not None:
            db.execute('BEGIN')
        report = evaluate(args.series, db=db, evidence=evidence, resolution=args.resolution, no_before=args.no_before,
                          flat_history=args.flat_history, activity_shift=args.activity_shift)
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d-%H%M%S-%f.json')
    with path.open('x') as file:
        json.dump(report, file, allow_nan=False)
    print(path)
    if args.resolution or args.flat_history or args.activity_shift:
        with path.with_suffix('.md').open('x', encoding='utf-8') as file:
            file.write(selection_markdown(report))
        full = report['combined']['move']
        if full['samples']:
            print('All periods', full['days'], 'days', full['samples'], 'samples',
                  full['probability']['correct'], 'base', full['resolution']['correct'], 'resolution')
            if args.flat_history or args.activity_shift:
                print('All periods', full['flatHistory']['correct'], 'flat history',
                      full['flatHistoryVs']['resolution']['gain'], 'vs resolution')
            if args.activity_shift:
                print('All periods', full['activityShift']['correct'], 'conditional shift',
                      full['activityShiftVs']['flatHistory']['gain'], 'vs flat history')
    for period in report['periods']:
        print(period['first'], period['last'], period['forecasts'], 'forecasts')
        for target in ('move', 'priceMove'):
            result = period[target]
            if result['samples']:
                print(target, result['samples'], 'samples', result['bounded']['correct'], 'correct',
                      result['boundedVs']['blend']['gain'], 'vs blend', result['allUp'], 'actual rises')
                if args.activity_shift:
                    print('conditional shift', result['activityShift']['correct'], 'correct',
                          result['activityShiftVs']['flatHistory']['gain'], 'vs flat history')
                elif args.flat_history:
                    print('flat history', result['flatHistory']['correct'], 'correct',
                          result['flatHistoryVs']['resolution']['gain'], 'vs resolution')
                elif args.resolution:
                    print('resolution', result['resolution']['correct'], 'correct',
                          result['resolutionVs']['probability']['gain'], 'vs base')


if __name__ == '__main__':
    main()
