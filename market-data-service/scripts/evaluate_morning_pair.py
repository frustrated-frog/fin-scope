"""只读复算前日尾盘对次日开盘至十点的方向预测，两种新概率均为事后对照。"""
import argparse
from contextlib import closing
from datetime import date, datetime
import json
from pathlib import Path
import sqlite3

from finscope_market_data.overnight import morning_pair, tail_selection_review, v2_evaluation
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.tail_selection import CUTOFFS


def _replayed(archive, through):
    report = json.loads(Path(archive).read_text(encoding='utf-8'))
    summary = report['summary']
    if (summary['version'] != v2_evaluation.VERSION or summary['origin'] != 'REPLAY'
            or datetime.fromisoformat(summary['through']) > through):
        raise ValueError('Incompatible or future replay archive')
    studies = {}
    for entry in report['windows']:
        key = entry['day'], entry['cutoff']
        if key in studies:
            raise ValueError('Duplicate archived decision')
        studies[key] = entry['study']
    return studies


def evaluate(database, through, *, archive=None, last_signal=None):
    if through.tzinfo is not None:
        raise ValueError('Expected local Shanghai time without UTC offset')
    with closing(sqlite3.connect(Path(database).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        studies = _replayed(archive, through) if archive else v2_evaluation.frozen(db, through)
        selected = {k: s for k, s in studies.items() if k[1] in CUTOFFS and s.get('morningMove')
                    and (not last_signal or date.fromisoformat(k[0]) <= last_signal)}
        panel = v2_evaluation.read_panel(db, through, window_keys=selected.keys()) if selected else {}
        entries = []
        for (day, cut), study in sorted(selected.items()):
            if datetime.fromisoformat(f'{day}T{cut}') >= through:
                raise ValueError('Future forecast in morning archive')
            entry = {'day': day, 'cutoff': cut, 'study': study}
            # Rebuild the reference intersection and first equal-entry settlements from the read-only DB.
            tail_selection_review.attach(db, entry, panel.get((day, cut), []), through)
            if not entry.get('selectionReview', {}).get('morningId'):
                raise ValueError(f'Cannot verify morning input at {day} {cut}')
            entries.append(entry)
    return {**morning_pair.replay(entries), 'through': through.isoformat(),
            'lastSignal': str(last_signal) if last_signal else None,
            'parentSource': 'REPLAY' if archive else 'FROZEN',
            'inputsId': digest([e['selectionReview'] for e in entries])}


def markdown(report):
    source = '历史回放' if report['parentSource'] == 'REPLAY' else '当时冻结'
    lines = ['# 尾盘预测次日开盘至十点', '', f"截至 {report['through']}，原概率来自{source}。"
             '新概率均为事后计算，不计入前向成绩。每只股票每天取较晚一档，缺结算不换回早档。', '']
    if not report['groups']:
        lines.append('没有符合条件的原预测。')
    for group in report['groups']:
        lines.extend([f"## 往返成本 {group['costBps']} 基点，双档同股 {group['bothIssued']} 只次", '',
                      '| 方法 | 有效 / 发出 | 全判未涨 | 方向命中 | 抓到上涨 | 误报 | 日均 Brier |',
                      '|---|---:|---:|---:|---:|---:|---:|'])
        stats = group['paired']
        for name, row in [('原模型', stats['base']), ('同档收缩', group['single']['trial']), ('双档平均', stats['trial'])]:
            score = f"{row['brier']:.6f}" if stats['samples'] else '待结算'
            lines.append(f"| {name} | {stats['samples']} / {stats['forecasts']} | {stats['samples'] - stats['up']} "
                         f"| {row['correct']} | {row['hits']} | {row['falseCalls']} | {score} |")
        lines.extend(['', f"缺结算 {stats['missing']}，未进共同原榜 {stats['outsideOriginal']}，"
                      f"除权待核验 {stats['unchecked']}。双档平均相对原模型纠正 {stats['fixed']}，"
                      f"改错 {stats['broken']}，未计分的改判 {stats['unscoredChanges']}。", ''])
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--archive', type=Path, help='历史 overnight-v2 回放。省略时只读当时发出的原模型预测。')
    parser.add_argument('--through', type=datetime.fromisoformat, required=True)
    parser.add_argument('--last-signal', type=date.fromisoformat)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('请选择新的输出目录')
    report = evaluate(args.database, args.through, archive=args.archive, last_signal=args.last_signal)
    raw = json.dumps(report, ensure_ascii=False, allow_nan=False)
    text = markdown(report)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / 'morning.json').write_text(raw, encoding='utf-8')
    (args.output / 'morning.md').write_text(text, encoding='utf-8')


if __name__ == '__main__':
    main()
