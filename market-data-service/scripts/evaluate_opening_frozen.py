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
            **({'flatHistoryVersion': inputs['flatHistoryVersion']} if 'flatHistoryVersion' in inputs else {}),
            **({'activityShiftVersion': inputs['activityShiftVersion']} if 'activityShiftVersion' in inputs else {}),
            **({'activityQuotaVersion': inputs['activityQuotaVersion']} if 'activityQuotaVersion' in inputs else {}),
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


def _history_summary(group):
    previous, updated = group['paired']['trial'], group['paired']['flatHistory']
    effect = opening_transfer_metrics.selection_effect(
        (d['day'], d['paired']['trial'], d['paired']['flatHistory']) for d in group['days'] if d['paired'])
    return (f"个股平盘修正相对量价校准的命中数变化为 {effect['gain']:+} 条，"
            f"避免 {previous['falseAlarms'] - updated['falseAlarms']} 次误报，"
            f"新增 {previous['hits'] - updated['hits']} 次漏涨。"
            f"同样本 Brier 从 {previous['brier']:.5f} 变为 {updated['brier']:.5f}。"
            f"其中判涨数量变化贡献 {effect['callCountEffect']:+.2f} 条，选股贡献 {effect['stockEffect']:+.2f} 条。")


def _shift_quota(quota):
    return (f"按平盘修正原定的 {quota['slots']} 个名额核对量价条件修正，换股 {quota['replaced']} 次。"
            f"确认上涨 {quota['baseUp']} → {quota['trialUp']} 次，"
            f"缺结果 {quota['baseMissing']} → {quota['trialMissing']} 次。"
            f"考虑缺失后上涨次数差为 {quota['minGain']:+} 至 {quota['maxGain']:+}。"
            f"跳过边界并列 {quota['tied']} 组、概率不齐 {quota['incomplete']} 组。")


def _rotation(summary, *, prices=False):
    label = '十点原价' if prices else '原榜结算'
    change = summary['vsActivity']
    prior, trial = summary['activity'], summary['trial']
    text = (f"**合并两档 · {label}**　仅纳入当天冻结排序分且已结束取价的 {summary['days']} 天，"
            f"{summary['quotes']} 条报价，保留量价条件修正的 {summary['slots']} 个判涨名额。"
            f"换股 {change['replaced']} 次，基础判断同向 {summary['unanimousLists']} 天，"
            f"边界同分 {summary['tied']} 天。主预测保持不变。")
    if not summary['samples']:
        return text + '暂无有效结果。'
    return (text + f"同样本 {summary['samples']} 条，主预测判对 {summary['primary']['correct']} 条，"
            f"全判上涨 {summary['allUp']} 条，全判未涨 {summary['allNonUp']} 条。"
            f"重排前后判对 {prior['correct']} → {trial['correct']} 条，"
            f"抓涨 {prior['hits']} → {trial['hits']} 次，误报 {prior['falseAlarms']} → {trial['falseAlarms']} 次，"
            f"判涨后缺结果 {prior['missing']} → {trial['missing']} 次。"
            f"计入换股中的未知结果后，命中差为 {change['minCorrectGain']:+} 至 {change['maxCorrectGain']:+} 条。")


def _price_lines(check, trial, corrected, shifted=None):
    lines = ['', '### 当天冻结的十点价格', '',
             '按冻结首根到十点收价独立判涨。单一价格可核对方向，不能据此认定成交。缺价不补取，不改写交易结算。',
             f"共 {check['days']} 天 {check['quotes']} 条报价，取得有效价格 {check['samples']} 条，"
             f"其中单一价格 {check['onePrice']} 条、无有效交易结算 {check['withoutTradeLabel']} 条、"
             f"与交易结算方向不同 {check['directionChanges']} 条。"
             f"缺价 {check['missing']} 条，记录无效 {check['invalid']} 条，排除除权 {check['exDates']} 条。"
             f"有效价格中有 {check['verified']} 条已完成除权核验。"]
    if check['scores']:
        lines.extend(['', '| 配对范围 | 方法 | 命中 / 样本 | 命中率 | 抓涨 | 漏涨 | 误报 |',
                      '|---|---|---:|---:|---:|---:|---:|'])
        methods = [('primary', '主预测'), ('trial', trial), ('flatHistory', corrected)]
        if shifted:
            methods.append(('activityShift', shifted))
        for key, label in [('scores', '全部配对'), ('verifiedScores', '已核除权')]:
            if not check[key]:
                continue
            for field, name in methods:
                lines.append(f"| {label} | {name} | {_score(check[key].get(field))} |")
        paired = check['scores']
        primary = paired['primary']
        lines.extend(['', f"同一批配对样本全猜上涨命中 {primary['up']} 条，"
                      f"全猜未涨命中 {primary['samples'] - primary['up']} 条。"
                      f"主预测、量价校准和平盘修正的 Brier 误差依次为 {primary['brier']:.5f}、"
                      f"{paired['trial']['brier']:.5f}、{paired['flatHistory']['brier']:.5f}。"])
        if shifted:
            lines.append(f"{shifted}的 Brier 误差为 {paired['activityShift']['brier']:.5f}。")
    elif shifted:
        lines.extend(['', '暂无四种概率齐全且十点价格有效的配对样本。'])
    else:
        lines.extend(['', '暂无三种概率齐全且十点价格有效的配对样本。'])
    if quota := check.get('flatHistoryQuota'):
        summary = '没有可比较的判涨名额。'
        if quota['slots']:
            summary = (f"固定 {quota['slots']} 个判涨名额，换股 {quota['replaced']} 次。"
                       f"按冻结价格确认上涨 {quota['baseUp']} → {quota['trialUp']} 次，"
                       f"缺有效价格 {quota['baseMissing']} → {quota['trialMissing']} 次。"
                       f"计入未知结果后，上涨次数差为 {quota['minGain']:+} 至 {quota['maxGain']:+}。")
        lines.extend(['', summary + f"跳过边界并列 {quota['tied']} 组、概率不齐 {quota['incomplete']} 组。"])
    if quota := check.get('activityShiftQuota'):
        lines.extend(['', _shift_quota(quota)])
    if rotation := check.get('activityQuota'):
        lines.extend(['', _rotation(rotation, prices=True)])
    differences = [r for r in check['rows'] if 'up' in r and (not r['tradeLabel'] or r.get('directionChanged'))]
    if differences:
        lines.extend(['', '| 兑现日 | 股票 | 09:35 价 / 元 | 10:00 价 / 元 | 价格方向 | 交易结算 |',
                      '|---|---|---:|---:|---|---|'])
        for r in differences:
            reason = '方向相反' if r['tradeLabel'] else '无有效结算'
            lines.append(f"| {r['day']} | {r['code']} | {r['start']:.2f} | {r['end']:.2f} | "
                         f"{'上涨' if r['up'] else '未涨'} | {reason} |")
    return lines


def _location_lines(group):
    rows = group['comparison']
    lines = ['', '### 09:40 后封存的整组方向', '',
             '只比较有独立封存记录的日期。使用 09:35 首根线，收齐名单后生成。双位置为本项主要对照，'
             '单位置仅检查敏感性。表中判涨数含缺价，漏涨和误报仅统计有结算的股票。', '',
             '| 样本 | 方法 | 判涨 | 判对 / 有效 | 准确率 | 抓涨 | 漏涨 | 误报 | 判涨缺价 |',
             '|---|---|---:|---:|---:|---:|---:|---:|---:|']
    for title, data in [('全部', rows), ('已核除权', group['verified'])]:
        if not data:
            continue
        for field, name in [('primary', '主预测'), ('activity', '量价修正'), ('rotation', '量价名额重排'),
                            ('supported', '放开名额'), ('withoutLocation', '只重定中心'), ('location', '双位置'),
                            ('position', '单位置'), ('allNonUp', '全判未涨'), ('allUp', '全判涨')]:
            value = data[field]
            rate = f"{value['correct'] / data['samples']:.2%}" if data['samples'] else '—'
            lines.append(f"| {title} | {name} | {value['calls']} | {value['correct']} / {data['samples']} | {rate} | "
                         f"{value['hits']} | {data['allUp']['correct'] - value['hits']} | "
                         f"{value['falseAlarms']} | {value['missing']} |")
    diff = rows['location']['vsPrimary']
    lines.extend(['', f"共 {rows['days']} 个交易日，{rows['trainedDays']} 日达到 60 日历史门槛。"
                  f"双位置相对主预测判对数变化 {diff['gain']:+} 条，"
                  f"计入改判中全部未知结果后范围为 {diff['minCorrectGain']:+} 至 {diff['maxCorrectGain']:+} 条。"])
    if not group['verified']:
        lines.append('暂无已核验除权的有效结算。')
    if 'directionInterval95' in diff:
        low, high = diff['directionInterval95']
        lines.append(f"按连续五日分块估计，准确率差的 95% 区间为 {100 * low:+.2f} 至 {100 * high:+.2f} 个百分点。")
    for day in group['days']:
        changes = [r for r in day['rows'] if (r['primary'] > .5) != r['locationRise']]
        lines.extend(['', f"**{day['frozenAt'][:19].replace('T', ' ')}** 封存，训练 {day['location']['training']} 日，"
                      f"双位置改判 {len(changes)} 只。"])
        for row in changes:
            action = '改判涨' if row['locationRise'] else '改判未涨'
            value = row['actualMove']
            if value is None:
                outcome = {'CONFLICT': '结算冲突', 'PENDING': '待结算', 'EX_DATE': '除权日'}.get(row['status'], '缺价')
            else:
                correct = '改对' if row['locationRise'] == (value > 0) else '改错'
                outcome = f"{value:+.2%}，{correct}，" + ('已核除权' if row['verified'] else '除权待核')
            lines.append(f"- {row['code']} {action}，{outcome}。")
    return lines


def markdown(result):
    history = 'flatHistoryVersion' in result
    activity_shift = 'activityShiftVersion' in result
    lines = ['# 开盘方向复盘', '', f"截至 {result['through'][:19].replace('T', ' ')}，上海时间。",
             '核对 09:35 至 10:00 的涨跌。上涨概率超过 50% 才判涨，平盘计未涨。'
             '同日同股同费率只计一次。使用原榜首次有效交易结算，缺失或冲突不计分。', '']
    if not result['groups']:
        lines.append('本次所查交易日没有可验证的冻结开盘报价。')
    for group in result['groups']:
        refit = group['mode'] == 'REFIT_ON_FROZEN_BAR'
        supplemented = group['mode'] == 'HISTORY_ON_FROZEN_RESOLUTION'
        trial = ('量价校准 · ' if history else '') + ('事后试算' if refit else '冻结试验')
        corrected = '平盘修正 · ' + ('事后试算' if refit or supplemented else '已冻结')
        shifted = None
        if refit:
            title = '主预测与两项事后试算'
            note = ('主预测取当时实际冻结值。试算使用同一首根报价和后来取得的历史训练档案。'
                    '训练截止到预测日前，档案可能有事后修订。试算不能计入前向成绩。')
        elif supplemented:
            title = '主预测、冻结量价与事后平盘修正'
            note = '主预测与量价校准均取当天冻结值。仅补算预测日前的个股平盘记录，修正结果不计前向成绩。'
        else:
            title = '主预测与两项冻结试验'
            note = '三种概率均取当天冻结值。' if history else '两种概率均取当天冻结值。'
        if not history:
            title = f'主预测与{trial}'
        if activity_shift:
            sealed = group['mode'] == 'FROZEN_PAIR'
            shifted = '量价条件修正 · ' + ('已冻结' if sealed else '事后试算')
            if sealed:
                title = '主预测与三项冻结试验'
                note = '四种概率均取当天冻结值。'
            elif group['mode'] == 'SHIFT_ON_FROZEN_HISTORY':
                title = '三种冻结概率与事后量价条件修正'
                note = '仅补算量价条件修正，复用冻结的平盘概率和开盘参照，不计入前向成绩。'
            elif refit:
                title = '主预测与三项事后试算'
            else:
                title = '主预测、冻结量价与两项事后试算'
                note = '量价校准取当天冻结值，平盘与量价条件修正均为事后试算，不计入前向成绩。'
        lines.extend([f"## {title} · 往返 {group['costBps']:g} 基点", '', note, '',
                      '| 兑现日 | 冻结 | 方法 | 命中 / 样本 | 命中率 | 抓涨 | 漏涨 | 误报 |',
                      '|---|---:|---|---:|---:|---:|---:|---:|'])
        for item in [*group['days'], group]:
            stamp = item.get('day', '合计')
            lines.append(f"| {stamp} | {item['quotes']} | 主预测 | {_score(item['actual'])} |")
            if item['paired'].get('primary') != item['actual']:
                lines.append(f"| {stamp} | — | 同样本主预测 | {_score(item['paired'].get('primary'))} |")
            lines.append(f"| {stamp} | — | {trial} | {_score(item['paired'].get('trial'))} |")
            if history:
                lines.append(f"| {stamp} | — | {corrected} | {_score(item['paired'].get('flatHistory'))} |")
            if shifted:
                lines.append(f"| {stamp} | — | {shifted} | {_score(item['paired'].get('activityShift'))} |")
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
            if history:
                lines.append(_history_summary(group))
            if shifted:
                changes = group['activityShiftChanges']
                lines.append(f"{shifted}相对平盘修正多抓到 {changes['recovered']} 次上涨，新增 {changes['falseAlarms']} 次误报，"
                             f"少抓到 {changes['missed']} 次上涨，避免 {changes['avoided']} 次误报。"
                             f"同样本 Brier 误差为 {paired['activityShift']['brier']:.5f}。")
        if quota := group.get('flatHistoryQuota'):
            lines.extend(['', '仅比较 09:40 已结束取价的交易日。按每日量价判涨数固定名额，再按修正概率重排，缺结算不补位。'
                          f"共 {quota['slots']} 个名额，换股 {quota['replaced']} 次。"
                          f"确认上涨 {quota['baseUp']} → {quota['trialUp']} 次，"
                          f"未结算 {quota['baseMissing']} → {quota['trialMissing']} 次。"
                          f"计入换股中所有未知结果后，上涨次数差最少 {quota['minGain']:+}，最多 {quota['maxGain']:+}。"
                          f"跳过边界并列 {quota['tied']} 组、概率不齐 {quota['incomplete']} 组。"])
        if quota := group.get('activityShiftQuota'):
            lines.extend(['', _shift_quota(quota)])
        if rotation := group.get('activityQuota'):
            lines.extend(['', _rotation(rotation)])
        if location := group.get('openingLocation'):
            lines.extend(_location_lines(location))
        if check := group.get('priceCheck'):
            lines.extend(_price_lines(check, trial, corrected, shifted))
        for day in group['days']:
            lines.extend(['', f"### {day['day']} 逐股核对", ''])
            if 'trainingThrough' in day:
                note = '与当时记录存在差异' if day['trainingChanged'] else '与当时记录一致'
                lines.extend([f"试算训练与校准截至 {day['trainingThrough']}，可对照的训练样本摘要{note}。", ''])
            extras = f' 平盘 / 有效日 | {corrected} |' if history else ''
            columns = '---:|---:|' if history else ''
            if shifted:
                extras += f' {shifted} |'
                columns += '---:|'
            ranked = 'activityQuota' in group
            if ranked:
                extras += ' 两档合并后 |'
                columns += '---|'
            lines.extend([f'| 股票 | 原榜 | 冻结时刻 | 09:35 价 / 元 | 主预测 | {trial} |{extras} 实际涨跌 | 除权 |',
                          f'|---|---|---|---:|---:|---:|{columns}---:|---|'])
            for row in group['rows']:
                if row['day'] != day['day']:
                    continue
                move = (f"{row['actualMove']:+.2%}" if 'up' in row else
                        '结算冲突' if row.get('conflict') else '无有效结算')
                verified = '已核' if row.get('verified') else '待核' if 'up' in row else '—'
                symbol = row['code']
                name = ' '.join(row['name'].split()).replace('|', '｜').replace('<', '＜')
                extra = ''
                if history:
                    counts = (f"{row['flatHistoryFlats']} / {row['flatHistorySamples']}"
                              if 'flatHistorySamples' in row else '—')
                    fallback = ' · 沿用量价' if row.get('flatHistoryFallback') else ''
                    extra = f"{counts} | {_probability(row, 'flatHistory')}{fallback} | "
                if shifted:
                    extra += f"{_probability(row, 'activityShift')} | "
                if ranked:
                    choice = '未纳入'
                    if 'rotationSelected' in row:
                        choice = '判涨' if row['rotationSelected'] else '判未涨'
                        if row['rotationSelected'] != (row['activityShift'] > .5):
                            choice += ' · 换入' if row['rotationSelected'] else ' · 换出'
                    extra += f'{choice} | '
                lines.append(f"| {name} {symbol} | {'、'.join(row['cutoffs'])} | {row['frozenAt'][11:19]} | "
                             f"{row['close']:.2f} | {_probability(row, 'primary')} | {_probability(row, 'trial')} | "
                             f"{extra}{move} | {verified} |")
        lines.append('')
    return '\n'.join(lines) + '\n'


def run(database, output, *, count=5, archive=None, flat_history=False, activity_shift=False):
    now = datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)
    if archive:
        saved = json.loads(archive.read_text())
        inputs = saved['inputs']
        if (saved['version'] != opening_frozen.VERSION or saved['trialVersion'] != opening_resolution.VERSION
                or saved.get('flatHistoryVersion') != inputs.get('flatHistoryVersion')
                or saved.get('activityShiftVersion') != inputs.get('activityShiftVersion')
                or saved.get('activityQuotaVersion') != inputs.get('activityQuotaVersion')
                or (activity_shift and 'activityShiftVersion' not in inputs)
                or (flat_history and 'flatHistoryVersion' not in inputs) or saved['inputsId'] != digest(inputs)):
            raise ValueError('Wrong version or modified evaluation inputs')
    else:
        if not 1 <= count <= 60:
            raise ValueError('Choose between 1 and 60 sessions')
        with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro')) as db:
            db.execute('BEGIN')
            inputs = opening_frozen.capture(db, now, count, flat_history=flat_history, activity_shift=activity_shift)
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
    parser.add_argument('--flat-history', action='store_true',
                        help='Compare per-stock flat-rate correction and separately score sealed 10:00 prices')
    parser.add_argument('--activity-shift', action='store_true',
                        help='Compare conditional odds, sealed rankings and post-09:40 votes separately from refits')
    parser.add_argument('--output', type=Path, default=Path('data/overnight-opening-frozen'))
    args = parser.parse_args()
    run(args.database, args.output, count=args.count, archive=args.archive,
        flat_history=args.flat_history, activity_shift=args.activity_shift)
