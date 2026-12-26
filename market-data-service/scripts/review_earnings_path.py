"""Report holding-period risk from the sealed, post-selection earnings experiment only."""
import argparse
from datetime import date
import gzip
import io
import json
from math import isclose, isfinite, prod
from pathlib import Path

from finscope_market_data.long_horizon import archive, earnings_check, forward, results, style_funds


def read(root):
    primary = results.read(root)
    baseline = forward.load_baseline(root)
    check = earnings_check.read(root, baseline)
    if not check:
        raise ValueError("请先复核简化规则")
    study = primary["study"]
    dates = study["dates"]
    fund = style_funds.read(root, date.fromisoformat(dates[-1]), primary)["curves"][earnings_check.FUND]
    path = earnings_check.folder(root) / (check["proof"] + ".json.gz")
    raw = path.read_bytes()
    if archive.fingerprint(raw) != check["proof"]:
        raise ValueError("简化规则账本摘要有变")
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        payload = stream.read(128 * 1024**2 + 1)
    if len(payload) > 128 * 1024**2:
        raise ValueError("诊断账本超限")
    account = json.loads(payload)["full"]["EP_ONLY"]
    if [day["day"] for day in account["curve"]] != dates[1:] or account["capital"] != study["capital"]:
        raise ValueError("日期或本金与原账户不符")
    nav = [1.] + [row["equity"] / account["capital"] for row in account["curve"]]
    broad = [p / study["passive"][0] for p in study["passive"]]
    expected = check["intervals"]["full"]
    if (not isclose(nav[-1] - 1, expected["rows"]["EP_ONLY"]["net"], abs_tol=1e-10)
            or not isclose(fund[-1] / fund[0] - 1, expected["fund"], abs_tol=1e-10)):
        raise ValueError("曲线与摘要不符")
    return dates, nav, fund, broad, check["digest"]


def review(dates, nav, fund, broad):
    calendar = [date.fromisoformat(d) for d in dates]
    if (calendar != sorted(set(calendar)) or len(dates) < 2 or any(
            len(x) != len(dates) or x[0] != 1. or any(not isfinite(v) or v <= 0 for v in x)
            for x in (nav, fund, broad))):
        raise ValueError("曲线日期或数值错误")
    ends = [0] + [i for i, day in enumerate(dates[1:], 1)
                  if i == len(dates) - 1 or dates[i + 1][:4] != day[:4]]
    years = {dates[b][:4]: [x[b] / x[a] - 1 for x in (nav, fund, broad)] for a, b in zip(ends, ends[1:])}
    skipped = {key: [prod(1 + row[i] for year, row in years.items() if year != key) - 1 for i in range(3)]
               for key in years}
    return dict(days=len(dates) - 1, ahead=sum(a > b for a, b in zip(nav[1:], fund[1:], strict=True)),
                years=years, without=skipped, boundaries=ends)


def chart(dates, nav, fund, broad, digest):
    """One point per close, no smoothing. Both panels use the same session scale."""
    data = review(dates, nav, fund, broad)
    years, ends, count = data["years"], data["boundaries"], data["days"]
    a, b, c = [[100 * (value - 1) for value in line] for line in (nav, fund, broad)]
    difference = [p - q for p, q in zip(a, b, strict=True)]
    if (min(*a, *b, *c) < -40 or max(*a, *b, *c) > 70 or max(map(abs, difference)) > 18
            or not {"2022", "2023", "2024", "2025", "2026"} == set(years)):
        raise ValueError("请重新选择适合该批数据的坐标范围")
    ink, muted, grid = "#e1ebf5", "#a1b5c5", "#30414e"
    blue, amber, gray = "#64afff", "#e9bc72", "#97a8b9"
    up, down = "#ff817e", "#46ceab"
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="1160" height="754" viewBox="0 0 1160 754" '
           'lang="zh-CN" role="img" aria-labelledby="title descr">',
           '<title id="title">简化规则、红利低波基金和沪深 300 基金的累计收益</title>',
           '<desc id="descr">同一收盘起点连续核算。下图为简化规则相对 512890 的累计收益差。</desc>',
           '<rect width="1160" height="754" rx="14" fill="#0d151d"/>',
           '<g font-family="PingFang SC, Microsoft YaHei, Noto Sans CJK SC, sans-serif" font-size="15">']

    def x(i):
        return 85 + i * 1036 / count

    def label(px, py, value, color=ink, size=15, anchor="start", weight=400):
        out.append(f'<text x="{px:.1f}" y="{py}" fill="{color}" font-size="{size}" text-anchor="{anchor}" '
                   f'font-weight="{weight}">{value}</text>')

    def line(values, axis):
        return "M" + " ".join(f"{x(i):.1f},{axis(v):.1f}" for i, v in enumerate(values))

    def main(v):
        return 337 - v * 3.02

    def gap(v):
        return 552 - v * 5.1

    label(32, 44, "简化规则的五年表现", size=24, weight=600)
    label(1122, 42, f"{dates[1]} 至 {dates[-1]}   ·   {count:,} 个交易日   ·   25 万元连续账户",
          muted, 15, "end")
    for px, name, path, color in [(34, "L1 加盈价比", a, blue), (322, "512890 红利低波", b, amber),
                                  (660, "510300 沪深 300", c, gray)]:
        out.append(f'<path d="M{px} 85h25" stroke="{color}" stroke-width="3"/>')
        label(px + 35, 91, f"{name}   {path[-1]:+.2f}%", color, 17, weight=600)
    label(1122, 91, "累计收益 / %", muted, 14, "end")
    for year, left, right in zip(years, ends[:-1], ends[1:], strict=True):
        start, width = x(left), x(right) - x(left)
        if year == "2024":
            out.append(f'<rect x="{start:.1f}" y="114" width="{width:.1f}" height="344" fill="#152b3c"/>')
        if left:
            out.append(f'<path d="M{start:.1f} 114V458M{start:.1f} 466V638" stroke="{grid}"/>')
        label(start + width / 2, 659, year, muted, 15, "middle")
    for marks, axis in [((-40, -20, 0, 20, 40, 60), main), ((-15, -10, -5, 0, 5, 10, 15), gap)]:
        for v in marks:
            y = axis(v)
            color = grid if v else "#607585"
            out.append(f'<path d="M85 {y:.1f}H1121" stroke="{color}" stroke-width="1"/>')
            label(71, round(y) + 5, str(v) if v <= 0 else "+" + str(v), muted, 13, "end")
    for values, color in [(c, gray), (b, amber), (a, blue)]:
        out.append(f'<path d="{line(values, main)}" fill="none" stroke="{color}" stroke-width="2.1" '
                   'stroke-linejoin="round"/>')
    path = line(difference, gap)
    for name, y, color in [("lead", 452, up), ("trail", 552, down)]:
        out.append(f'<clipPath id="{name}"><rect y="{y}" width="1160" height="100"/></clipPath>'
                   f'<g clip-path="url(#{name})"><path d="{path} L1121 552 L85 552Z" fill="{color}" '
                   f'opacity=".19"/><path d="{path}" fill="none" stroke="{color}" stroke-width="1.9"/></g>')
    label(85, 495, "与 512890 的累计收益差 / 百分点", ink, 15, weight=600)
    yearly = years["2024"]
    center = (x(ends[2]) + x(ends[3])) / 2
    label(center, 138, f"2024 年相差 {(yearly[0] - yearly[1])*100:+.2f} 个百分点", blue, 14, "middle", 600)
    label(34, 700, f"累计领先 {data['ahead']:,} 天  /  {count:,} 天", ink, 17, weight=600)
    omitted = data["without"]["2024"]
    label(1122, 700, f"剔除 2024 年再连乘其他年份    简化规则 {omitted[0]:+.2%}    红利低波 {omitted[1]:+.2%}",
          ink, 16, "end", 500)
    label(34, 731, "历史回放  ·  简化规则含费用及滑点，股息保守计应收。基金回报近似含分配。剔除年份仅作归因。", muted, 13)
    label(1122, 731, f"FinScope   /   {digest[:12]}", muted, 13, "end")
    return "\n".join([*out, "</g></svg>"]) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="从已核验账本复算逐年收益和剔除单年的影响")
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--svg", type=Path)
    options = parser.parse_args()
    source = read(options.root)
    print(json.dumps(review(*source[:-1]), allow_nan=False, ensure_ascii=False))
    if options.svg:
        if options.svg.suffix.lower() != ".svg":
            parser.error("输出扩展名应为 .svg")
        archive.publish(options.svg, chart(*source).encode())
