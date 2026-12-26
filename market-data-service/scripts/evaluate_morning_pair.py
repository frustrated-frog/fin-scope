"""只读复算前日尾盘对次日开盘至十点的方向预测，试验概率均为事后对照。"""
import argparse
from contextlib import closing
from datetime import date, datetime
import json
from pathlib import Path
import sqlite3

from finscope_market_data.overnight import morning_level_replay, morning_pair, tail_selection_review, v2_evaluation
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


def evaluate(database, through, *, archive=None, last_signal=None, level_calibration=False):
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
        levels = morning_level_replay.estimate(db, entries) if level_calibration else None
    return {**morning_pair.replay(entries, levels=levels), 'through': through.isoformat(),
            'lastSignal': str(last_signal) if last_signal else None,
            'parentSource': 'REPLAY' if archive else 'FROZEN',
            'inputsId': digest([e['selectionReview'] for e in entries])}


def _attribution(group):
    trials = [('同档收缩', group['single']), ('双档平均', group['paired'])]
    if 'level' in group:
        trials.append(('分开校准整体方向', group['level']['overall']))
    lines = ['### 判涨数量与选股', '',
             '| 相对原模型 | 净增判对 | 数量贡献 | 选股贡献 | 固定名额 | 换股 | 抓涨变化 | 含未知结果范围 | 并列 / 不完整日 |',
             '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    intervals = []
    for name, trial in trials:
        effect, quota = trial['selectionEffect'], trial['fixedQuota']
        gains = '— | — | —'
        if effect:
            gains = f"{effect['gain']:+d} | {effect['callCountEffect']:+.2f} | {effect['stockEffect']:+.2f}"
            if 'gainBlockInterval95' in effect:
                low, high = effect['gainBlockInterval95']
                left, right = effect['stockBlockInterval95']
                intervals.append(f'{name}的准确率差为 {100 * low:+.2f} 至 {100 * high:+.2f} 个百分点，'
                                 f'其中选股贡献为 {100 * left:+.2f} 至 {100 * right:+.2f} 个百分点。')
        swaps = '— | — | — | —'
        if quota['days']:
            confirmed = f"{quota['confirmedGain']:+d}" if quota['replaced'] else '0'
            swaps = (f"{quota['slots']} | {quota['replaced']} | {confirmed} | "
                     f"{quota['minGain']:+d} 至 {quota['maxGain']:+d}")
        lines.append(f"| {name} | {gains} | {swaps} | {quota['tied']} / {quota['incomplete']} |")
    lines.extend(['', '前三项只用有效结算。每天随机选择与各方法相同数量的股票判涨，'
                  '两者期望判对数之差计入数量贡献，余下差值计入选股贡献，单位为条。', '',
                  '固定名额另算。每日按原模型判涨数取试验概率最高的股票，未结算保留名额，'
                  '只比较抓到上涨的只数。边界并列或预测不完整的日期不参与固定名额比较。', ''])
    if intervals:
        lines.extend(['至少有 20 个有效日时，按五日分块给出 95% 区间。', '', *intervals, ''])
    return lines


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
        methods = [('原模型', stats['base']), ('同档收缩', group['single']['trial']),
                   ('双档平均', stats['trial'])]
        if 'level' in group:
            methods.append(('分开校准整体方向', group['level']['overall']['trial']))
        for name, row in methods:
            score = f"{row['brier']:.6f}" if stats['samples'] else '待结算'
            lines.append(f"| {name} | {stats['samples']} / {stats['forecasts']} | {stats['samples'] - stats['up']} "
                         f"| {row['correct']} | {row['hits']} | {row['falseCalls']} | {score} |")
        lines.extend(['', f"缺结算 {stats['missing']}，未进共同原榜 {stats['outsideOriginal']}，"
                      f"除权待核验 {stats['unchecked']}。双档平均相对原模型纠正 {stats['fixed']}，"
                      f"改错 {stats['broken']}，未计分的改判 {stats['unscoredChanges']}。", ''])
        if 'level' in group:
            neutral = group['level']['neutral']
            change = group['level']['vsPaired']
            note = '本组没有原校准斜率为零的预测。'
            if neutral['forecasts']:
                note = f"按同股最后一档计，原校准斜率为零的预测有 {neutral['forecasts']} 条。"
                if neutral['samples']:
                    note += (f"其中 {neutral['samples']} 条有效，判对数 "
                             f"{neutral['base']['correct']} → {neutral['trial']['correct']}。")
                else:
                    note += '暂无可计分结果。'
            lines.extend([f"分开校准相对双档平均纠正 {change['fixed']}，改错 {change['broken']}，"
                          f"未计分的改判 {change['unscoredChanges']}。{note}", ''])
        lines.extend(_attribution(group))
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--archive', type=Path, help='历史 overnight-v2 回放。省略时只读当时发出的原模型预测。')
    parser.add_argument('--through', type=datetime.fromisoformat, required=True)
    parser.add_argument('--last-signal', type=date.fromisoformat)
    parser.add_argument('--level-calibration', action='store_true',
                        help='另用原始周训练档分开校准整体方向。')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('请选择新的输出目录')
    report = evaluate(args.database, args.through, archive=args.archive, last_signal=args.last_signal,
                      level_calibration=args.level_calibration)
    raw = json.dumps(report, ensure_ascii=False, allow_nan=False)
    text = markdown(report)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / 'morning.json').write_text(raw, encoding='utf-8')
    (args.output / 'morning.md').write_text(text, encoding='utf-8')


if __name__ == '__main__':
    main()
