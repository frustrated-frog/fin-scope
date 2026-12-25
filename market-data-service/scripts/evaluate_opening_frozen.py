"""Score frozen 09:35 decisions and separate new trials from historical refits on identical bars."""
import argparse
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from finscope_market_data.overnight import opening_frozen, opening_resolution, opening_transfer_metrics
from finscope_market_data.overnight.return_distribution import digest


def evaluate(inputs):
    return {'version': opening_frozen.VERSION, 'trialVersion': opening_resolution.VERSION,
            'eligible': False, 'through': inputs['report']['through'], 'inputsId': digest(inputs),
            'groups': opening_frozen.compare(inputs), 'inputs': inputs}


def _score(score):
    if not score:
        return '— | — | — | — | —'
    correct, samples = score['correct'], score['samples']
    return (f"{correct} / {samples} | {correct / samples:.1%} | {score['hits']} | "
            f"{score['up'] - score['hits']} | {score['falseAlarms']}")


def _probability(row, key):
    value = row[key]
    if value is None:
        return '无试验'
    call = value > .5
    shown = f'{value:.2%}'
    if shown == '50.00%' and value != .5:
        shown = ('>' if call else '<') + shown
    if 'up' not in row:
        return f"{shown} · {'看涨' if call else '未涨'}"
    outcome = '命中' if call == row['up'] else '误报' if call else '漏涨'
    return f'{shown} · {outcome}'


def markdown(result):
    lines = ['# 开盘方向复盘', '', f"截至 {result['through'][:19].replace('T', ' ')}，上海时间。",
             '核对 09:35 至 10:00 的涨跌。上涨概率超过 50% 才判涨，平盘计未涨。'
             '同日同股同费率只计一次。使用原榜首次有效交易结算，缺失或冲突不计分。', '']
    if not result['groups']:
        lines.append('本次所查交易日没有可验证的冻结开盘报价。')
    for group in result['groups']:
        refit = group['mode'] == 'REFIT_ON_FROZEN_BAR'
        trial = '事后试算' if refit else '冻结试验'
        lines.extend([f"## 主预测与{trial} · 往返 {group['costBps']:g} 基点", '',
                      '主预测取当时实际冻结值。试算使用同一首根报价和后来取得的历史训练档案。'
                      '训练截止到预测日前，档案可能有事后修订。试算不能计入前向成绩。' if refit
                      else '两种概率均取当天冻结值。', '',
                      '| 兑现日 | 冻结 | 方法 | 命中 / 样本 | 命中率 | 抓涨 | 漏涨 | 误报 |',
                      '|---|---:|---|---:|---:|---:|---:|---:|'])
        for item in [*group['days'], group]:
            stamp = item.get('day', '合计')
            lines.append(f"| {stamp} | {item['quotes']} | 主预测 | {_score(item['actual'])} |")
            if item['paired'].get('primary') != item['actual']:
                lines.append(f"| {stamp} | — | 同样本主预测 | {_score(item['paired'].get('primary'))} |")
            lines.append(f"| {stamp} | — | {trial} | {_score(item['paired'].get('trial'))} |")
        actual, paired = group['actual'], group['paired']
        settled = actual['samples'] if actual else 0
        checked = group['verified'].get('primary', {}).get('samples', 0)
        lines.extend(['', f"未计分 {group['quotes'] - settled} 条，其中冲突 {group['conflicts']} 条。"
                      f"已通过除权核验的配对样本 {checked} 条。"])
        if paired:
            primary = paired['primary']
            lines.append(f"配对样本共 {primary['samples']} 条，全猜上涨命中 {primary['up']} 条，"
                         f"全猜未涨命中 {primary['samples'] - primary['up']} 条。")
            lines.append(f"同样本 Brier 误差为主预测 {paired['primary']['brier']:.5f}，"
                         f"{trial} {paired['trial']['brier']:.5f}。数值越低越好。")
            effect = opening_transfer_metrics.selection_effect(
                (d['day'], d['paired']['primary'], d['paired']['trial']) for d in group['days'] if d['paired'])
            lines.extend(['', f"与主预测相比，{trial}净增 {effect['gain']:+} 条命中。"
                          f"其中判涨数量变化贡献 {effect['callCountEffect']:+.2f} 条，"
                          f"选股贡献 {effect['stockEffect']:+.2f} 条。"
                          '以每天随机选出同样数量股票的预期命中数为对照，预期值可以是小数。'])
        for day in group['days']:
            lines.extend(['', f"### {day['day']} 逐股核对", ''])
            if 'trainingThrough' in day:
                note = '与当时记录存在差异' if day['trainingChanged'] else '与当时记录一致'
                lines.extend([f"试算训练与校准截至 {day['trainingThrough']}，可对照的训练样本摘要{note}。", ''])
            lines.extend([f'| 股票 | 原榜 | 冻结时刻 | 09:35 价 / 元 | 主预测 | {trial} | 实际涨跌 | 除权 |',
                          '|---|---|---|---:|---:|---:|---:|---|'])
            for row in group['rows']:
                if row['day'] != day['day']:
                    continue
                move = (f"{row['actualMove']:+.2%}" if 'up' in row else
                        '结算冲突' if row.get('conflict') else '无有效结算')
                verified = '已核' if row.get('verified') else '待核' if 'up' in row else '—'
                symbol = row['code']
                name = ' '.join(row['name'].split()).replace('|', '｜').replace('<', '＜')
                lines.append(f"| {name} {symbol} | {'、'.join(row['cutoffs'])} | {row['frozenAt'][11:19]} | "
                             f"{row['close']:.2f} | {_probability(row, 'primary')} | {_probability(row, 'trial')} | "
                             f"{move} | {verified} |")
        lines.append('')
    return '\n'.join(lines) + '\n'


def run(database, output, *, count=5, archive=None):
    now = datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)
    if archive:
        saved = json.loads(archive.read_text())
        inputs = saved['inputs']
        if (saved['version'] != opening_frozen.VERSION or saved['trialVersion'] != opening_resolution.VERSION
                or saved['inputsId'] != digest(inputs)):
            raise ValueError('Wrong version or modified evaluation inputs')
    else:
        if not 1 <= count <= 60:
            raise ValueError('Choose between 1 and 60 sessions')
        with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro')) as db:
            db.execute('BEGIN')
            inputs = opening_frozen.capture(db, now, count)
    result = evaluate(inputs)
    output.mkdir(parents=True, exist_ok=True)
    path = output / now.strftime('%Y%m%d-%H%M%S-%f.json')
    with path.open('x') as file:
        json.dump(result, file, ensure_ascii=False, allow_nan=False)
    with path.with_suffix('.md').open('x', encoding='utf-8') as file:
        file.write(markdown(result))
    print(path)
    for group in result['groups']:
        print(group['mode'], group['costBps'], 'bps', group['quotes'], 'frozen quotes')
        for item in [*group['days'], group]:
            print(item.get('day', 'Total'), 'settled primary', item['actual'], 'paired', item['paired'])
    return path


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--database', type=Path, default=Path('data/overnight-research.db'))
    source.add_argument('--archive', type=Path, help='Reproduce a previous run without accessing SQLite')
    parser.add_argument('--count', type=int, default=5, help='Number of recent exchange sessions to read')
    parser.add_argument('--output', type=Path, default=Path('data/overnight-opening-frozen'))
    args = parser.parse_args()
    run(args.database, args.output, count=args.count, archive=args.archive)
