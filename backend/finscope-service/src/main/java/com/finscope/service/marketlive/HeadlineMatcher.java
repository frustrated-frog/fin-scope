package com.finscope.service.marketlive;

import com.finscope.domain.marketlive.MinuteLine;
import com.finscope.domain.marketlive.PulseHeadline;
import com.finscope.domain.marketlive.PulseHeadline.Match;
import com.finscope.domain.marketlive.PulseHeadline.Mention;
import com.finscope.service.discoveries.TopicDigest;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

import static com.finscope.domain.marketlive.MinuteLine.CLOSE;

/** Explicit mentions and named sector rules only. No semantic expansion from a price move. */
final class HeadlineMatcher {
    private static final Pattern SPACE = Pattern.compile("[\\s　]+");
    private static final Pattern QUOTE = Pattern.compile("涨停|跌停|走高|走强|走低|走弱|拉升|异动|反弹|领涨|领跌|回升|冲高|跳水|回落|涨超|跌超|涨逾|跌逾|早评|午评|收评|[涨跌]幅|[涨跌][0-9]|[0-9一二三四五六七八九十]连[板阳阴]|ETF.{0,10}[+−-][0-9.]+%");
    private static final Pattern FORECAST = Pattern.compile("预计|预测|有望|或将|将在|明年|后年|预期|展望|目标价");
    private static final Pattern TRADING = Pattern.compile("盘中|早盘|午后|尾盘|收盘|涨停|跌停|连板|现涨|现跌|ETF|[早午收]评");
    private static final Pattern POLICY = Pattern.compile("国务院|发改委|工信部|财政部|证监会|人民银行|国家能源局|印发|新政|政策|征求意见");
    private static final Pattern MARKET = Pattern.compile("A股|资本市场|股票市场|沪深两市");
    private static final Pattern STOCK_CODE = Pattern.compile("(?<![0-9])([036][0-9]{5})(?:\\.(?:SH|SZ)|(?=[）)]))");
    private static final Pattern SECTOR = Pattern.compile("(银行|证券|煤炭|保险|游戏|电力|燃气|教育|物流|零售|中药|电池|白酒|钢铁|电机|造纸|元件)(?:板块|股(?!份)|行业|概念|指数|ETF)");
    private record Theme(String sector, Pattern words) {
        Theme(String sector, String pattern) {
            this(sector, Pattern.compile(pattern, Pattern.CASE_INSENSITIVE));
        }
    }

    private static final List<Theme> THEMES = List.of(
            new Theme("半导体", "芯片|集成电路"), new Theme("通信设备", "光互联|光互连|CPO|光纤光缆"),
            new Theme("元件", "PCB|印制电路板|覆铜板"), new Theme("电网设备", "特高压|电网建设|电网投资"),
            new Theme("证券", "券商|证券板块"), new Theme("煤炭开采加工", "动力煤|焦煤|煤炭板块"),
            new Theme("港口航运", "集运指数|集装箱运价|航运板块"), new Theme("风电设备", "海上风电|风电装机"),
            new Theme("电池", "锂电池|锂电板块"), new Theme("白酒", "白酒"), new Theme("钢铁", "钢铁行业|钢铁板块"));
    private static final Set<String> AMBIGUOUS = Set.of("综合", "贸易", "元件", "其他电子", "其他社会服务");
    private final Map<String, MinuteLine> universe;
    private final Map<String, String> sectors = new HashMap<>();
    private final List<MinuteLine> direct = new ArrayList<>();
    private final List<MinuteLine> stocks = new ArrayList<>();

    HeadlineMatcher(Map<String, MinuteLine> universe) {
        this.universe = universe;
        for (var line : universe.values()) {
            if (!line.index() && !line.industry()) {
                stocks.add(line);
                continue;
            }
            if (line.industry()) {
                sectors.put(line.name(), line.code());
            }
            if (line.name().length() >= 3 && !AMBIGUOUS.contains(line.name())) {
                direct.add(line);
            }
        }
    }

    /** Keep only matched titles and the cumulative size of each visible prefix. */
    record Book(List<Match> matches, int[] counts, boolean truncated) {
        List<Match> through(int minute) {
            return matches.stream().filter(m -> m.anchor() <= minute).toList();
        }
    }

    Book index(List<PulseHeadline> reports, LocalDate day, int end, boolean truncated) {
        var counts = new int[CLOSE + 1];
        for (var report : reports) {
            int anchor = report.anchor(day);
            if (anchor <= end) {
                counts[anchor]++;
            }
        }
        for (int t = 1; t <= end; t++) {
            counts[t] += counts[t - 1];
        }
        return new Book(match(reports, day, end), counts, truncated);
    }

    List<Match> match(List<PulseHeadline> reports, LocalDate day, int end) {
        var result = new ArrayList<Match>();
        var seen = new HashSet<String>();
        var ordered = reports.stream().filter(h -> h.anchor(day) <= end)
                .sorted(Comparator.comparing(PulseHeadline::visible).thenComparing(PulseHeadline::id)).toList();
        for (var report : ordered) {
            String text = SPACE.matcher(report.title()).replaceAll("");
            if (text.isEmpty() || !seen.add((report.announcement() ? "公告" : "新闻") + text)) {
                continue;
            }
            var links = mentions(text, report.announcement());
            if (!links.isEmpty()) {
                boolean quote = QUOTE.matcher(text).find()
                        && (!FORECAST.matcher(text).find() || TRADING.matcher(text).find());
                String kind = report.announcement() ? "公告" : quote ? "行情报道"
                        : POLICY.matcher(text).find() ? "政策线索" : "产业及公司";
                result.add(new Match(report, report.anchor(day), kind, links));
            }
        }
        return result.reversed();
    }

    private List<Mention> mentions(String text, boolean announcement) {
        var found = new LinkedHashMap<String, Mention>();
        for (var line : stocks) {
            if (line.name().length() >= 3 && text.contains(line.name())) {
                add(found, line.code(), line.name(), "证券简称");
            }
        }
        var code = STOCK_CODE.matcher(text);
        while (code.find()) {
            add(found, "hs_" + code.group(1), code.group(1), "证券代码");
        }
        if (announcement) {
            return List.copyOf(found.values());
        }
        TopicDigest.industryTopics(text).forEach((sector, topic) -> add(found, sectors.get(sector), topic, "产业主题"));
        for (var rule : THEMES) {
            var word = rule.words.matcher(text);
            if (word.find()) {
                add(found, sectors.get(rule.sector), word.group(), "产业关键词");
            }
        }
        var sector = SECTOR.matcher(text);
        while (sector.find()) {
            add(found, sectors.get(sector.group(1)), sector.group(1), "行业词");
        }
        for (var line : direct) {
            if (text.contains(line.name())) {
                add(found, line.code(), line.name(), line.index() ? "指数名称" : "行业名称");
            }
        }
        if (MARKET.matcher(text).find() && POLICY.matcher(text).find()) {
            add(found, PulseEngine.BENCHMARK, "A股政策", "宽基对照");
        }
        return List.copyOf(found.values());
    }

    private void add(Map<String, Mention> found, String code, String topic, String evidence) {
        if (code != null && universe.containsKey(code)) {
            var line = universe.get(code);
            found.putIfAbsent(code, new Mention(code, line.name(), topic, evidence));
        }
    }
}
