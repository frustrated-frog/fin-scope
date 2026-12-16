package com.finscope.service.discoveries;

import com.finscope.domain.discoveries.DiscoveryTopic;
import com.finscope.domain.discoveries.DiscoveryTopic.Digest;
import com.finscope.domain.discoveries.DiscoveryTopic.Reading;
import com.finscope.domain.discoveries.DiscoveryTopic.Story;

import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Search original headlines. Numeric series require an explicit instrument, measure and unit. */
public final class TopicDigest {
    private static final Pattern SPACING = Pattern.compile("[\\p{P}\\s　]+");
    private static final List<Rule> RULES = List.of(
            new Rule("铜库存", "工业金属", "伦铜库存|伦敦金属交易所铜库存|LME铜库存",
                    "吨", "铜库存(增加|减少)([0-9]+)吨"),
            new Rule("电池级碳酸锂", "能源金属", "MMLC电池级碳酸锂（早盘）",
                    "元/吨", "中间价报()([0-9]+)元/吨"),
            new Rule("干散货运价", "港口航运", "波罗的海干散货运价指数",
                    "点", "波罗的海干散货运价指数[^。；]{0,24}?(?:至|报)()([0-9]+)点"),
            new Rule("存储芯片", "半导体", "存储芯片|存储器|DRAM|NAND|HBM|内存涨价"),
            new Rule("芯片制造", "半导体", "晶圆|光刻机|芯片制造|先进制程"),
            new Rule("服务器与算力", "计算机设备", "算力|服务器|数据中心"),
            new Rule("光通信", "通信设备", "光模块|光通信|光纤|光芯片"),
            new Rule("机器人", "自动化设备", "机器人|灵巧手|减速器"),
            new Rule("光伏", "光伏设备", "光伏|硅片|硅料|组件价格"),
            new Rule("汽车产销", "汽车整车", "(车|乘联|中汽协).{0,15}(产量|销量|产销|交付|零售)"),
            new Rule("动力电池", "电池", "动力电池|电池装车|储能电池|固态电池"),
            new Rule("楼市", "房地产", "商品房|二手房|新房成交|房价|土地出让"),
            new Rule("原油", "油气开采及服务", "原油|布伦特|WTI|OPEC"),
            new Rule("黄金", "贵金属", "现货黄金|黄金价格|金价|黄金期货"),
            new Rule("利率与央行", null, "美联储|联邦基金利率|美债收益率|降准|央行|利率决议"),
            new Rule("数据公布", null, "(?:CPI|PPI|GDP|物价指数).{1,20}%[，, ]*(?:市场)?预期.{1,12}%"),
            new Rule("物价", null, "\\bCPI\\b|\\bPPI\\b|通胀|消费者价格|[0-9月国]CPI|[0-9月国]PPI"),
            new Rule("就业", null, "非农|失业率|初请失业|美国就业|新增就业"),
            new Rule("增长与信贷", null, "GDP|采购经理|PMI|社会融资|社融|新增贷款|工业增加值"));

    private TopicDigest() {}

    /** The live view uses the same headline rules as cross-day discovery. */
    public static Map<String, String> industryTopics(String headline) {
        var result = new LinkedHashMap<String, String>();
        for (Rule rule : RULES) {
            if (rule.sector != null && rule.match.matcher(headline).find()) {
                result.putIfAbsent(rule.sector, rule.name);
            }
        }
        return result;
    }

    static Digest collect(List<Story> rows, boolean truncated) {
        return collect(rows, truncated, Map.of());
    }

    static Digest collect(List<Story> rows, boolean truncated, Map<String, List<Reading>> archived) {
        var seen = new HashSet<String>();
        Map<String, Integer> totals = new TreeMap<>();
        var topics = RULES.stream().map(rule -> new Group(rule)).toList();
        for (Story story : rows) {
            String day = story.published().substring(0, 10);
            if (!seen.add(day + SPACING.matcher(story.title()).replaceAll(""))) {
                continue;
            }
            totals.merge(day, 1, Integer::sum);
            for (Group topic : topics) {
                if (topic.rule.match.matcher(story.title()).find()) {
                    topic.add(day, story);
                }
            }
        }
        for (var topic : topics) {
            for (var reading : archived.getOrDefault(topic.rule.name, List.of())) {
                String day = reading.story().published().substring(0, 10);
                topic.readings.merge(day, reading, (a, b) ->
                        a.story().published().compareTo(b.story().published()) >= 0 ? a : b);
            }
        }
        return new Digest(totals, topics.stream().filter(t -> !t.stories.isEmpty() || !t.readings.isEmpty())
                .map(Group::result).toList(), truncated);
    }

    private record Rule(String name, String sector, Pattern match, String unit, Pattern number) {
        Rule(String name, String sector, String match) {
            this(name, sector, match, null, null);
        }

        Rule(String name, String sector, String match, String unit, String number) {
            this(name, sector, Pattern.compile(match, Pattern.CASE_INSENSITIVE), unit,
                    number == null ? null : Pattern.compile(number));
        }
    }

    private static final class Group {
        private final Rule rule;
        private final Map<String, Integer> counts = new TreeMap<>();
        private final Map<String, Reading> readings = new TreeMap<>(java.util.Comparator.reverseOrder());
        private final Map<String, Story> stories = new LinkedHashMap<>();

        private Group(Rule rule) {
            this.rule = rule;
        }

        void add(String day, Story story) {
            counts.merge(day, 1, Integer::sum);
            if (stories.size() < 12) {
                stories.put(story.published() + story.title(), story);
            }
            if (rule.number == null || readings.containsKey(day)) {
                return;
            }
            Matcher matcher = rule.number.matcher(story.excerpt());
            if (matcher.find()) {
                double value = Double.parseDouble(matcher.group(2));
                if (!Double.isFinite(value) || (value <= 0 && !"吨".equals(rule.unit))) {
                    return;
                }
                readings.put(day, new Reading("减少".equals(matcher.group(1)) ? -value : value, story));
            }
        }

        DiscoveryTopic result() {
            return new DiscoveryTopic(rule.name, rule.sector, rule.unit, rule.sector == null,
                    counts, List.copyOf(stories.values()), List.copyOf(readings.values()));
        }
    }
}
