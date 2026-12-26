"""Rebuild 14:20/14:40 snapshots from local, unadjusted five-minute bars, for research only."""
import argparse
from contextlib import closing
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import sqlite3

from finscope_market_data.overnight import opening_scan_replay as simulation
from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.return_distribution import digest


def _sessions(db, dates, counts, signature):
    for day in dates:
        market = {}
        end = str(date.fromisoformat(day) + timedelta(days=1))
        for code in counts:
            records = db.execute("""SELECT ended_at,payload FROM overnight_historical_minute
                WHERE code=? AND ended_at>=? AND ended_at<? ORDER BY ended_at""", (code, day, end))
            bars = {}
            for stamp, payload in records:
                key = stamp[11:16]
                bar = MinuteBar.model_validate_json(payload)
                if stamp != bar.ended_at.isoformat() or key in bars:
                    raise ValueError('Conflicting or duplicate historical minute')
                bars[key] = bar
                signature.update(f'{code}\t{stamp}\t{payload}\n'.encode())
            if bars:
                market[code] = bars
                counts[code] += len(bars)
        yield day, market


def evaluate(database, codes, first, last, *, modes=(False, True), location=False):
    dates = list(simulation.sessions(first, last))
    if len(dates) <= simulation.WARMUP:
        raise ValueError('Not enough declared sessions after warm-up')
    signature = hashlib.sha256()
    counts = dict.fromkeys(sorted(codes), 0)
    with closing(sqlite3.connect(Path(database).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        inputs = _sessions(db, dates, counts, signature)
        reports = simulation.compare(inputs, codes, modes=modes, location=location)
    for report in reports.values():
        report['source'] = dict(first=dates[0], last=dates[-1], sessions=dates, table='overnight_historical_minute',
                                counts=counts, inputId=signature.hexdigest(), listsId=digest(report['lists']))
    return reports


def _location_notes(result):
    lines = [f"{result['days']} 个预测日中，有 {result['trainedDays']} 日在此前 120 个交易日内具备至少 60 天有效样本。"
             "历史不足时位置修正为零。开盘位置只用于判方向。", '']
    for key, title, control, baseline in [('location', '双位置修正', 'vsWithoutLocation', '只重定中心'),
                                           ('position', '单位置修正', 'vsSupported', '放开名额')]:
        item = result[key]
        diff = item['vsBase']
        note = (f"{title}相比基础版判对数变化 {diff['gain']:+,} 条，抓涨变化 {diff['confirmedGain']:+,} 条，"
                f"误报变化 {item['falseAlarms'] - result['base']['falseAlarms']:+,} 条。"
                f"相对全判未涨、{baseline}分别变化 {item['vsAllNonUp']['gain']:+,}、{item[control]['gain']:+,} 条。")
        if 'directionInterval95' in diff:
            lower, upper = diff['directionInterval95']
            note += f"相对基础版的连续五日分块 95% 区间为 {lower * 100:+.2f} 至 {upper * 100:+.2f} 个百分点。"
        lines.extend([note, ''])
    return lines


def markdown(report):
    source = report['source']
    method = '前五个完整交易日的成交量按时间折算' if report['estimateVolume'] else '只用价格强度，不估算量比'
    missing = sum(n == 0 for n in source['counts'].values())
    lines = ['# 随尾盘名单变化的开盘方向回放', '',
             f"{source['first']} 至 {source['last']}，固定池 {len(report['codes'])} 只，含 {missing} 只无行情。"
             f"前 {report['warmupSessions']} 日预热，完成 {len(report['days'])} 日预测，跳过 {len(report['skipped'])} 日。",
             f'扫描方式为{method}。只用 14:20、14:40 当时已结束的线，各取最多 18 只。合并去重后核验下一交易日 09:35 至 10:00。',
             '放开名额时，若基础版有判涨，则以流动性排序分是否严格超过 0.5 定方向，否则沿用量价修正。排序分不作概率。',
             '静态股票池有幸存者偏差，缺历史风险警示和除权核验。所有结果只作回放，不参与主预测或交易。', '']
    if not report['days']:
        return '\n'.join([*lines, '没有可评分的预测日，具体原因见 JSON 的 skipped。', ''])
    for target, label in [('move', '原始结算'), ('priceMove', '补入有成交额的十点单价线')]:
        results = report['combined'][target]
        check = results['supportedDirection']
        fixed = results['liquidityOrder']
        samples = check['samples']
        lines.extend([f'## {label}', '', f"共 {check['quotes']:,} 条报价，{samples:,} 条有效。平盘计入未涨，缺价不补位。", '',
                      '| 方法 | 判涨 | 判对 | 准确率 | 抓涨 | 漏涨 | 误报 | 判涨缺价 |',
                      '|---|---:|---:|---:|---:|---:|---:|---:|'])
        methods = [('基础版', check['base']), ('基础名额重排', fixed['trial']),
                   ('量价修正', check['activity']), ('量价名额重排', check['rotation']), ('放开名额', check['trial'])]
        location = results.get('openingLocation')
        if location:
            methods.extend([('只重定中心', location['withoutLocation']), ('双位置修正', location['location']),
                            ('单位置修正', location['position'])])
        methods.extend([('全判未涨', check['allNonUp']), ('全判涨', check['allUp'])])
        for title, method in methods:
            calls = method.get('calls', fixed['slots'])
            missed = check['allUp']['correct'] - method['hits']
            rate = f"{method['correct'] / samples:.2%}" if samples else '—'
            lines.append(f"| {title} | {calls:,} | {method['correct']:,} | {rate} | {method['hits']:,} | "
                         f"{missed:,} | {method['falseAlarms']:,} | {method['missing']:,} |")
        lines.append('')
        for field, title in [('vsBase', '基础版'), ('vsAllNonUp', '全判未涨')]:
            diff = check[field]
            note = (f"放开名额相对{title}的判对数变化为 {diff['gain']:+,} 条。考虑改判后无结果的股票，变化范围为 "
                    f"{diff['minCorrectGain']:+,} 至 {diff['maxCorrectGain']:+,} 条。")
            if 'directionInterval95' in diff:
                lower, upper = diff['directionInterval95']
                note += f'连续五日分块的准确率差 95% 区间为 {100 * lower:+.2f} 至 {100 * upper:+.2f} 个百分点。'
            lines.extend([note, ''])
        if location:
            lines.extend(_location_notes(location))
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True, type=Path)
    parser.add_argument('--codes', required=True, type=Path, help='UTF-8 text, one 600000.SH style code per line')
    parser.add_argument('--first', required=True, type=date.fromisoformat)
    parser.add_argument('--last', required=True, type=date.fromisoformat)
    parser.add_argument('--mode', choices=('both', 'price', 'volume'), default='both')
    parser.add_argument('--opening-location', action='store_true', help='Also evaluate first-bar location votes')
    parser.add_argument('--output', required=True, type=Path, help='A new directory for JSON and Markdown')
    args = parser.parse_args()
    codes = [line.strip() for line in args.codes.read_text(encoding='utf-8').splitlines() if line.strip()]
    modes = {'both': (False, True), 'price': (False,), 'volume': (True,)}[args.mode]
    if args.output.exists():
        parser.error('Expected a new output directory')
    reports = evaluate(args.database, codes, args.first, args.last, modes=modes, location=args.opening_location)
    args.output.mkdir(parents=True, exist_ok=False)
    for mode, result in reports.items():
        folder = args.output / ('volume' if mode else 'price')
        folder.mkdir()
        raw = json.dumps(result, ensure_ascii=False, allow_nan=False)
        (folder / 'scan.json').write_text(raw, encoding='utf-8')
        (folder / 'scan.md').write_text(markdown(result), encoding='utf-8')


if __name__ == '__main__':
    main()
