"""Reconstruct original tail probabilities and test shrinkage across overlapping training schedules."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import date
import hashlib
import json
from pathlib import Path
import sqlite3

from finscope_market_data.overnight import morning_intraday_replay, morning_market_rank, morning_market_replay
from finscope_market_data.overnight import morning_rank_replay
from finscope_market_data.overnight import morning_scan_panel, morning_scan_replay
from finscope_market_data.overnight import opening_scan_archive, opening_scan_replay
from finscope_market_data.overnight.return_distribution import digest


def evaluate(database, codes, first, last, *, all_offsets=False, pairwise=False, intraday_rank=False,
             market_packages=None, market_rank=False, peer_rank=False):
    if market_rank and market_packages is None:
        raise ValueError('Market rank requires a historical daily package directory')
    dates = list(opening_scan_replay.sessions(first, last))
    if len(dates) <= morning_scan_replay.WARMUP + 1:
        raise ValueError('Need at least 162 exchange dates for the morning scan')
    counts = dict.fromkeys(sorted(codes), 0)
    signature = hashlib.sha256()
    with closing(sqlite3.connect(Path(database).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        tape = opening_scan_archive.sessions(db, dates, counts, signature)
        if peer_rank:
            from finscope_market_data.overnight import morning_peer_features, morning_peer_replay
            panel, prefixes = morning_peer_features.collect(
                tape, dates, codes, include_turnover=market_packages is not None)
        else:
            panel = morning_scan_panel.collect(tape, dates, codes, include_turnover=market_packages is not None)
    # Do not retain the SQLite snapshot while fitting models.
    report = morning_scan_replay.compare(panel, all_offsets=all_offsets)
    if pairwise:
        report['pairwise'] = morning_rank_replay.compare(panel, report)
    if intraday_rank or market_rank or peer_rank:
        report['intradayRank'] = morning_intraday_replay.compare(panel, report)
    if peer_rank:
        report['peerRank'] = morning_peer_replay.compare(panel, prefixes, report)
    if market_packages is not None:
        report['marketShift'] = morning_market_replay.compare(panel, report, market_packages)
    if market_rank:
        report['marketRank'] = morning_market_rank.compare(report)
    report['source'] = dict(first=dates[0], last=dates[-1], sessions=dates, table='overnight_historical_minute',
                            counts=counts, inputId=signature.hexdigest(), listsId=digest(panel.lists))
    return report


def leader_lines(leaders):
    lines = [f"**固定前三名**　少于 6 只跳过 {leaders['short']} 日，"
             f"任一起点有边界并列 {leaders['tied']} 日。", '']
    if not leaders['shared']:
        return lines
    lines.extend(['| 范围 | 名额 | 原版抓涨 | 收缩抓涨 | 全池等权预期 | 原版缺价 | 收缩缺价 | 抓涨变化范围 |',
                  '|---|---:|---:|---:|---:|---:|---:|---:|'])
    for key, title in [('strict', '无边界并列'), ('shared', '并列均分在内')]:
        result = leaders[key]
        if result:
            lines.append(f"| {title} | {result['slots']} | {result['baseUp']:.2f} | {result['trialUp']:.2f} "
                         f"| {result['poolUp']:.2f} | {result['baseMissing']:.2f} | {result['trialMissing']:.2f} "
                         f"| {result['gainLower']:+.2f} 至 {result['gainUpper']:+.2f} |")
    lines.append('')
    interval = leaders['shared'].get('gainBlockInterval95')
    if interval:
        lines.extend([f'含并列时，每个名额已确认抓涨率变化的 95% 区间为 '
                      f'{interval[0] * 100:+.2f} 至 {interval[1] * 100:+.2f} 个百分点。', ''])
    shared = leaders['shared']
    lines.extend([f"全池等权预期中有 {shared['poolMissing']:.2f} 个名额缺价。"
                  f"含并列时，相对全池等权，收缩后的抓涨净增范围为 "
                  f"{shared['excessLower']:+.2f} 至 {shared['excessUpper']:+.2f} 次。", ''])
    return lines


def pairwise_lines(summary):
    m = summary['mean']
    n = summary['samples']
    lines = [f"**固定收缩后的判涨名额做成对排序**　平均 {m['slots']:.2f} 个名额，"
             f"替换 {m['replaced']:.2f} 个。抓涨多于收缩的起点 {summary['moreHits']} / {summary['offsets']}，"
             f"少于收缩的起点 {summary['fewerHits']} / {summary['offsets']}。", '',
             f"已确认抓涨 {m['baseHits']:.2f} → {m['baseHits'] + m['hitGain']:.2f}，"
             f"误报变化 {m['falseCallGain']:+.2f}。缺价占用 {m['baseMissing']:.2f} → {m['trialMissing']:.2f} 个名额，"
             f"逐起点抓涨净增下界和上界的均值为 {m['lower']:+.2f} 至 {m['upper']:+.2f}。", '',
             f"准确率 {100 * m['baseCorrect'] / n:.2f}% → {100 * (m['baseCorrect'] + m['gain']) / n:.2f}%，"
             f"平均判对数变化 {m['gain']:+.2f} 条。缺价改判全部按错计为 {m['worst']:+.2f} 条。", '']
    for key, title in [('gain', '准确率差'), ('hits', '每个名额的已确认抓涨率差')]:
        interval = summary.get(key + 'BlockInterval95')
        if interval:
            lines.extend([f'{title}的 95% 区间为 {interval[0] * 100:+.2f} 至 {interval[1] * 100:+.2f} 个百分点。', ''])
    return lines


def _paired_lines(summary, comparisons):
    lines = ['原起点单列。起点均值包含原起点，仅用于敏感性检验。', '',
             '| 比较 | 起点 | 判对前后 | 抓涨前后 | 误报前后 | 缺价最坏净增 | 去最佳日 | 日均 Brier 变化 | 准确率差 95% 区间（百分点） |',
             '|---|---|---:|---:|---:|---:|---:|---:|---:|']
    for key, title in comparisons:
        scores = summary[key]
        for field, label in [('primary', '原'), ('mean', '均值')]:
            if field == 'mean' and scores['offsets'] == 1:
                continue
            row = scores[field]
            interval = row['gainBlockInterval95']
            limits = f'{interval[0] * 100:+.2f} 至 {interval[1] * 100:+.2f}' if interval else '不足 20 日'
            drop = row['gainWithoutBest']
            without = f'{drop:+.2f}' if drop is not None else '不足 2 日'
            lines.append(f"| {title} | {label} | {row['baseCorrect']:.2f} → {row['trialCorrect']:.2f} "
                         f"| {row['baseHits']:.2f} → {row['trialHits']:.2f} "
                         f"| {row['baseFalse']:.2f} → {row['trialFalse']:.2f} "
                         f"| {row['worst']:+.2f} | {without} | {row['brierChange']:+.6f} | {limits} |")
    return lines


def intraday_lines(summary):
    lines = _paired_lines(summary, [('pool', '原版 → 收缩'), ('rank', '原版 → 盘中排序'), ('rankVsPool', '收缩 → 盘中排序')])
    primary = summary['rank']['primary']
    lines.extend(['', f"盘中排序相对原版，未结算换入 {primary['missingAdded']} 条，"
                  f"换出 {primary['missingRemoved']} 条。抓涨净增范围 "
                  f"{primary['minHitGain']:+d} 至 {primary['maxHitGain']:+d} 次。", ''])
    return lines


def market_lines(group, target):
    counts = Counter(day['statuses'][0] for day in group['days'])
    drift = [day['differences'][0] for day in group['days']]
    summary = group['summary'][target]
    lines = _paired_lines(summary, [('market', '原版 → 市场调整'), ('marketVsPool', '收缩 → 市场调整')])
    lines.extend(['', f"原起点共应用 {counts['APPLIED']} 日，因历史不足保留原值 {counts['MISSING_CONTEXT']} 日，"
                  f"因判涨数量限制保留原值 {counts['COUNT_LIMIT']} 日。"
                  f"累计判涨差最大绝对值为 {max(map(abs, drift))} 只，期末为 {drift[-1]:+d} 只。", ''])
    return lines


def market_rank_lines(summary):
    lines = _paired_lines(summary, [('marketRank', '原版 → 组合'), ('vsPool', '收缩 → 组合'),
                                    ('vsRank', '盘中排序 → 组合'), ('vsMarket', '市场调整 → 组合')])
    record = summary['vsMarket']['primary']
    lines.extend(['', f"保持市场调整名额后，未结算换入 {record['missingAdded']} 条，"
                  f"换出 {record['missingRemoved']} 条。抓涨净增范围 "
                  f"{record['minHitGain']:+d} 至 {record['maxHitGain']:+d} 次。", ''])
    return lines


def markdown(report):
    source = report['source']
    lines = ['# 尾盘预测次日开盘至十点 · 重训日期检验', '',
             f"历史分钟 {source['first']} 至 {source['last']}，固定 {len(source['counts'])} 只。"
             f"前 {report['warmup']} 个交易日预热，每 {report['refresh']} 日重训一次，最多回看 {report['lookback']} 日。",
             '', '上一交易日 14:20、14:40 分别扫描，14:30、14:45 预测。每档至少 6 只才将个股概率向当档均值收缩三分之二。'
             '同股保留较晚一档，缺价不替换。预测概率严格大于 50% 判涨，实际平盘计未涨。', '',
             '交易口径要求尾盘入场、次日开盘和十点代理线有成交额且有价格区间。'
             '价格口径只要求开盘和十点线有成交额。未核验公司行动、历史风险警示及实际成交。仅供研究。', '',
             '各起点共用同一批股票和日期，按起点取均值，样本只计一次。'
             '满 20 个有效日时按连续五个有效日分块，同日所有起点一起重采样。', '',
             '每天在合并名单按概率排前三，不设 50% 门槛。并列时仅均分剩余名额。'
             '全池等权预期按当天全部股票的已确认上涨占比乘以 3 计算。'
             '缺价保留名额，抓涨变化范围按同股同日共享一个未知结果计算。', '']
    if 'pairwise' in report:
        lines.extend(['成对排序只在两档结束后比较。用过去同日入选的上涨股与未涨股学习相对顺序，'
                      '满 60 个有效配对日才启用。每天保留同档收缩的判涨数量。名单不足 6 只、'
                      '训练不足或边界并列时保留原选择。排序分数只用于比较名次。', ''])
    if 'intradayRank' in report:
        lines.extend(['盘中排序在两档合并后保留原判涨名额，原榜前后三名含并列不动。'
                      '按前五日盘中与隔夜收益之差、截至当日近 60 日的开盘到十点表现等权排名。'
                      '缺历史保持原值，缺结果不补位。排序分配的概率仅用于试验。'
                      '下方名额对照表按连续五日循环分块重采样一万次。', ''])
    if 'marketShift' in report:
        lines.extend(['市场调整使用前一交易日的沪深上涨占比，以及价格扫描成交额中位数在同档前五日中的位置。'
                      '整日调整后累计判涨差若超过正负 18 只，当天保留原值。仅对照历史行情，'
                      '无法证明盘后文件当时的可用时间。下方市场调整表按连续五日循环分块重采样一万次。', ''])
    if 'marketRank' in report:
        lines.extend(['组合先确定市场调整后的判涨数量，保护调整后首尾各三名含并列，再按盘中与隔夜表现重排名单。'
                      '市场信息不足或触发数量限制时，仍可在原版名额上排序。重新分配的数值只用于研究排序。', ''])
    if 'peerRank' in report:
        lines.extend(['同日相对排序用历史实涨结果减去当日实涨比例训练。两档分别打分，合并时保留原版的判涨数量、'
                      '前三名和末三名及边界并列。只重排中间同时有涨与未涨判断的股票。'
                      '树分值只用于排序，Brier 检查的是重新分配的原分值。', ''])
    for mode, label in [('price', '价格强度'), ('volume', '估算量比')]:
        lines.extend([f'## {label}扫描', ''])
        for target, title in [('trade', '交易口径'), ('price', '价格口径')]:
            s = report['summary'][mode][target]
            if not s:
                lines.extend([f'{title}无有效样本。', ''])
                continue
            n = s['samples']
            lines.extend([f"### {title} · {s['days']} 个信号日 · 有效 {n} / {s['forecasts']}", '',
                          f"原版 {100 * s['meanBase'] / n:.2f}% → 同档收缩 {100 * s['meanTrial'] / n:.2f}%。"
                          f"全判未涨对 {s['allNonUp']} 条，全判涨对 {s['allUp']} 条。", '',
                          '| 改善起点 / 全部 | 平均净增判对 | 中位数 | 最少至最多 | 抓涨变化 | 误报变化 | 最坏净增 | 日均 Brier 变化 |',
                          '|---:|---:|---:|---:|---:|---:|---:|---:|',
                          f"| {s['better']} / {s['schedules']} | {s['meanGain']:+.2f} | {s['medianGain']:+.1f} "
                          f"| {s['minGain']:+d} 至 {s['maxGain']:+d} | {s['meanHitGain']:+.2f} "
                          f"| {s['meanFalseCallGain']:+.2f} | {s['meanWorstGain']:+.2f} "
                          f"| {s['meanBrierChange']:+.6f} |", ''])
            quota = s['meanFixedQuota']
            lines.extend([f"其中判涨数量贡献 {s['meanCallCountEffect']:+.2f} 条，"
                          f"选股贡献 {s['meanStockEffect']:+.2f} 条。"
                          f"假定未结算的每次改判都改错，仍改善 {s['betterWorst']} 个起点。", '',
                          f"固定原判涨名额时，平均换股 {quota['replaced']:.2f} 次，"
                          f"抓涨净增 {quota['confirmedGain']:+.2f} 次，"
                          f"计入缺价为 {quota['minGain']:+.2f} 至 {quota['maxGain']:+.2f} 次。"
                          f"平均跳过 {quota['tied']:.2f} 个边界并列日。", ''])
            if s['gainBlockInterval95']:
                low, high = s['gainBlockInterval95']
                lines.extend([f'准确率差的 95% 区间为 {low * 100:+.2f} 至 {high * 100:+.2f} 个百分点。', ''])
            if s.get('leaders'):
                lines.extend(leader_lines(s['leaders']))
            if 'pairwise' in report:
                lines.extend(pairwise_lines(report['pairwise'][mode]['summary'][target]))
            if 'intradayRank' in report:
                lines.extend(intraday_lines(report['intradayRank'][mode]['summary'][target]))
            if 'peerRank' in report:
                comparisons = [('peer', '原版 → 同日相对排序'), ('vsRank', '盘中排序 → 同日相对排序')]
                lines.extend(_paired_lines(report['peerRank'][mode]['summary'][target], comparisons))
            if 'marketShift' in report:
                lines.extend(market_lines(report['marketShift'][mode], target))
            if 'marketRank' in report:
                lines.extend(market_rank_lines(report['marketRank'][mode]['summary'][target]))
    lines.extend(['判涨数量贡献按每天有效样本的上涨比例估算，判对增量减去它得到选股贡献。'
                  '固定名额时先选股再结算，缺价保留名额。Brier 越低越好。各起点不代表多次独立验证。', ''])
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--codes', type=Path, required=True, help='每行一只股票，需包含交易所后缀')
    parser.add_argument('--first', type=date.fromisoformat, required=True)
    parser.add_argument('--last', type=date.fromisoformat, required=True)
    parser.add_argument('--all-offsets', action='store_true', help='同时核对全部 20 个滚动重训起点')
    parser.add_argument('--pairwise', action='store_true', help='在同档收缩的判涨名额内，核验盘中两档结束后的成对排序')
    parser.add_argument('--intraday-rank', action='store_true', help='保留原榜判涨名额，核验盘中与隔夜差异排序')
    parser.add_argument('--peer-rank', action='store_true', help='按历史同日实涨比例训练个股排序，并与盘中排序比较')
    parser.add_argument('--market-packages', type=Path, help='读取本地通达信逐日压缩包，单独核验市场方向调整')
    parser.add_argument('--market-rank', action='store_true', help='先调整市场方向再重排个股，同时保留两个单项对照')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('请选择新的输出目录')
    if args.market_rank and args.market_packages is None:
        parser.error('--market-rank 需要同时提供 --market-packages')
    if args.market_packages is not None and not args.market_packages.is_dir():
        parser.error('未找到本地盘后包目录')
    codes = [line.strip() for line in args.codes.read_text(encoding='utf-8').splitlines() if line.strip()]
    result = evaluate(args.database, codes, args.first, args.last, all_offsets=args.all_offsets,
                      pairwise=args.pairwise, intraday_rank=args.intraday_rank,
                      market_packages=args.market_packages, market_rank=args.market_rank, peer_rank=args.peer_rank)
    data = json.dumps(result, ensure_ascii=False, allow_nan=False)
    notes = markdown(result)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / 'morning-scan.json').write_text(data, encoding='utf-8')
    (args.output / 'morning-scan.md').write_text(notes, encoding='utf-8')


if __name__ == '__main__':
    main()
