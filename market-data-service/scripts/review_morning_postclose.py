"""读取开盘前已登记的对照与首次同批实价，输出 Markdown，不补发或更新预测。"""
import argparse
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from finscope_market_data.forecast import calendar_update
from finscope_market_data.overnight import morning_postclose_review as observation

NAMES = {'base': '原模型', 'pooled': '同档收缩', 'ranked': '固定名额重排'}
REASONS = {'NOT_DUE': '待十点结算', 'COLLECTING': '采集中', 'EX_DATE': '除权日',
           'NO_MARK': '缺同批行情', 'INVALID_MARK': '凭证异常', 'PRICED': '有效实价'}
SOURCES = {'SINA_5M_RAW': '新浪', 'EASTMONEY_5M_RAW': '东方财富'}


def evaluate(database, signal):
    calendar_update.restore(database.parent)
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        through = datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)
        return observation.review(db, database, signal, through)


def _section(title, scores, total):
    if not scores:
        return [f'## {title}', '', '尚无可计分的同批实价。', '']
    base = scores['base']
    n, up = base['samples'], base['up']
    lines = [f'## {title}', '', f'{total} 只中有 {n} 只可核验。全判涨对 {up} 只，全判未涨对 {n - up} 只。', '',
             '| 方法 | 判对 / 有价 | 准确率 | 抓涨 | 漏涨 | 误报 | 相对原版改对 / 改错 | 未核验改判 | 最差净增 | Brier |',
             '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    for name, label in NAMES.items():
        score = scores[name]
        delta = '— | — | —'
        if name != 'base':
            delta = f"{score['corrected']} / {score['worsened']} | {score['unknown']} | {score['worst']:+d}"
        brier = f"{score['brier']:.6f}" if 'brier' in score else '—'
        lines.append(f"| {label} | {score['correct']} / {n} | {score['correct'] / n:.2%} | {score['hits']} "
                     f"| {up - score['hits']} | {score['falseAlarms']} | {delta} | {brier} |")
    return [*lines, '']


def _call(row, name):
    result = '涨' if row[name] > .5 else '未涨'
    if name == 'ranked':
        return result
    text = f"{row[name]:.3%}"
    if text == '50.000%' and row[name] != .5:
        text = '略高于 50%' if row[name] > .5 else '略低于 50%'
    return f'{result} {text}'


def _price(row):
    if row['status'] != 'PRICED':
        return REASONS[row['status']]
    change = '涨' if row['up'] else '平' if row['open'] == row['end'] else '跌'
    action = '除权已核' if row['verified'] else '除权待核'
    flag = ' · 含一字线' if row['onePrice'] else ''
    return (f"{row['open']:g} → {row['end']:g} 元 · {change} · {SOURCES[row['source']]} "
            f"{row['frozenAt'][11:19]} · {action}{flag}")


def markdown(result):
    rows = result['rows']
    changed = [r for r in rows if len({r[key] > .5 for key in NAMES}) > 1]
    status = {'NOT_DUE': '尚未到期', 'COLLECTING': '实价采集窗口内', 'CLOSED': '实价采集窗口已结束'}
    calls = '，'.join(f'{text}判涨 {sum(r[key] > .5 for r in rows)} 只' for key, text in NAMES.items())
    counts = ' · '.join(f"{label} {result['counts'][s]} 只" for s, label in REASONS.items() if result['counts'].get(s))
    slots = ' · '.join(f"{cut} 档 {w['forecasts']} 只" if w.get('forecasts') else f'{cut} 档无原预测'
                       for cut, w in result['windows'].items())
    lines = [f"# {result['targetDate']} 开盘至十点方向对照", '',
             f"**{status[result['state']]}。** {result['signalDate']} 尾盘原预测去重后 {len(rows)} 只。"
             f"{calls}。两组对照与原版方向不同的共 {len(changed)} 只。", '',
             f"{slots} · 原费率 {result['costBps']:g} bp · 盘后登记 {result['sealedAt'][:19].replace('T', ' ')}",
             '', f"核验截至北京时间 {result['reviewedAt'][:19].replace('T', ' ')} · {counts}", '',
             '原模型使用尾盘已封存的判断。两种候选在收盘后登记，均不改变主榜。'
             '同档收缩先在各档独立计算，再同股取较晚一次。重排保留原判涨数，历史不足的股票保持原分值。', '']
    if result['state'] != 'NOT_DUE':
        lines.extend(_section('全部实价', result['scores'], len(rows)))
        lines.extend(_section('除权已核', result['verifiedScores'], len(rows)))
    lines.extend(['## 逐股核验', '', '方向有变化的股票排在前面，组内按证券代码排列。', '',
                  '| 股票 | 原档 | 原模型 | 同档收缩 | 固定名额重排 | 历史有效日 / 60 | 开盘至十点实价 |',
                  '|---|---|---|---|---|---:|---|'])
    others = [r for r in rows if r not in changed]
    for r in [*changed, *others]:
        cells = ' | '.join(_call(r, k) for k in NAMES)
        lines.append(f"| {r['code']} | {r['cutoff']} | {cells} | {r['observations']} | {_price(r)} |")
    lines.extend(['', '## 核验口径', '',
                  '- 概率严格超过 50% 才判涨。固定名额重排只比较方向，分值不作校准概率解读。',
                  '- 采用同批首根五分钟线开盘价与十点收盘价，严格上涨才算涨。成交额须为正，保留一字线。平盘算未涨。',
                  '- 在 10:00:20 至 11:30 前冻结首次有效行情。已知除权日和缺价不计入准确率，不补位。'
                  '最差净增假设全部未核验改判都改错，Brier 越低越好。',
                  '- 一日结果不足以判断哪种方法稳定占优。', '', f"登记摘要 `{result['forecastId']}`", ''])
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--signal', type=date.fromisoformat, required=True)
    parser.add_argument('--output', type=Path, help='另存新文件，默认输出到终端')
    args = parser.parse_args()
    try:
        text = markdown(evaluate(args.database, args.signal))
        if args.output:
            with args.output.open('x', encoding='utf-8') as stream:
                stream.write(text)
        else:
            print(text, end='')
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, sqlite3.Error) as error:
        parser.error(f'无法核对登记或保存复盘。{error}')


if __name__ == '__main__':
    main()
