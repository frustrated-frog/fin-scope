package com.finscope.service.discoveries;

import com.fasterxml.jackson.databind.JsonNode;
import com.finscope.common.enums.discoveries.IndustryFeed;
import com.finscope.common.enums.discoveries.IndustryIndicator;
import com.finscope.domain.discoveries.Transmission;
import com.finscope.domain.discoveries.Transmission.Earnings;
import com.finscope.domain.discoveries.Transmission.Leg;
import com.finscope.domain.discoveries.Transmission.Period;
import com.finscope.domain.discoveries.Transmission.Route;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static com.finscope.common.enums.discoveries.IndustryIndicator.*;

/** Economic links are hypotheses. Each leg has its own source, unit and missing dates. */
public final class IndustryRoutes {
    private record Path(String name, String question, String caveat, List<IndustryIndicator> inputs, List<String> sectors) {}

    private static final List<Path> PATHS = List.of(
            new Path("锂电池", "锂价变化先反映在资源端，还是电池和整车端？",
                    "锂价上涨会增加采购成本，也可能伴随需求回升。对照电池企业利润、整车销量和长协价格。",
                    List.of(LITHIUM, LITHIUM_STOCK), List.of("能源金属", "电池", "汽车整车")),
            new Path("铜与电网", "铜价与电网设备的表现是否一致？",
                    "设备商的套保和订单调价条款会改变成本影响。工业金属板块也包含其他品种。",
                    List.of(COPPER, COPPER_STOCK), List.of("工业金属", "电网设备")),
            new Path("铝与家电", "铝价变化后，家电板块与金属板块谁更强？",
                    "家电还受终端需求、汇率和其他原料价格影响。仓单不能代表全部社会库存。",
                    List.of(ALUMINIUM, ALUMINIUM_STOCK), List.of("工业金属", "白色家电")),
            new Path("铁矿与钢材", "铁矿石和螺纹钢的价格变化是否同步？",
                    "两种期货涨幅之差不能直接换算成吨钢利润，还需核对焦炭成本、品位和产量。",
                    List.of(IRON, REBAR, REBAR_STOCK), List.of("钢铁", "工程机械")),
            new Path("原油与航空", "油价变化是否伴随开采、炼化和航空板块分化？",
                    "炼化取决于加工价差，航司还受客座率、汇率和燃油附加费影响。",
                    List.of(OIL), List.of("油气开采及服务", "石油加工贸易", "机场航运")),
            new Path("干散货航运", "干散货运价变化是否伴随航运和钢铁板块同向波动？",
                    "运力供给也能推动运价。港口航运含集运等业务，BDI 与 A 股收盘时间不同。",
                    List.of(BDI, BPI), List.of("港口航运", "钢铁")));

    private IndustryRoutes() {}

    public static List<String> peers(String sector) {
        return PATHS.stream().filter(path -> path.sectors.contains(sector)).flatMap(path -> path.sectors.stream())
                .filter(name -> !name.equals(sector)).distinct().toList();
    }

    static List<String> sectors() {
        return PATHS.stream().flatMap(p -> p.sectors.stream()).distinct().toList();
    }

    // Ambiguous sector exposures (e.g. industrial metals) have no single commodity proxy.
    static List<IndustryIndicator> inputs(String name, String sector) {
        var paths = PATHS.stream().filter(p -> p.inputs.stream().anyMatch(i -> i.label.equals(name))).toList();
        if (paths.isEmpty()) {
            paths = PATHS.stream().filter(p -> p.sectors.contains(sector)).toList();
        }
        return paths.size() == 1 ? paths.getFirst().inputs : List.of();
    }

    static Transmission build(StudyBook book, JsonNode reports, List<String> warnings) {
        var dates = book.calendar.subList(Math.max(0, book.calendar.size() - 21), book.calendar.size());
        Map<String, List<JsonNode>> groups = new HashMap<>();
        for (var row : reports.path("companies")) {
            if (row.path("profit").isNumber() && row.path("priorProfit").isNumber()) {
                groups.computeIfAbsent(row.path("sector").asText(), key -> new ArrayList<>()).add(row);
            }
        }
        var routes = new ArrayList<Route>();
        for (var path : PATHS) {
            var stages = new ArrayList<Leg>();
            for (var input : path.inputs) {
                String source = switch (input.feed) {
                    case FUTURES -> "新浪连续期货";
                    case WARRANT -> "东财仓单";
                    case FREIGHT -> "东财运价";
                };
                stages.add(new Leg(input.label + (input.feed == IndustryFeed.WARRANT ? "仓单" : ""), input.unit,
                        source, book.values(input.symbol, dates), null));
            }
            for (var name : path.sectors) {
                stages.add(new Leg(name, "点", "同花顺行业指数", book.values(name, dates), earnings(groups.get(name))));
            }
            var periods = new ArrayList<Period>();
            for (int span : List.of(1, 5, 20)) {
                if (dates.size() <= span) {
                    continue;
                }
                int start = dates.size() - span - 1;
                var changes = stages.stream().map(s -> StudyBook.delta(s.values().get(start), s.values().getLast(),
                        s.unit().equals("原值"))).toList();
                var flows = stages.stream().map(s -> book.flow(s.name(), dates, start, span)).toList();
                periods.add(new Period(span, dates.get(start), changes, flows));
            }
            routes.add(new Route(path.name, path.question, path.caveat, stages, periods, dates));
        }
        return new Transmission(dates.isEmpty() ? null : dates.getLast(), reports.path("quarter").asText(null),
                reports.path("prior").asText(null), reports.path("day").asText(null), reports.path("base").asText(null),
                routes, warnings);
    }

    private static Earnings earnings(List<JsonNode> rows) {
        if (rows == null || rows.size() < 5) {
            return null;
        }
        return new Earnings(rows.size(), field(rows, "revenue"), field(rows, "profit"), field(rows, "priorProfit"),
                field(rows, "earningsChange"), field(rows, "peChange"));
    }

    private static Double field(List<JsonNode> rows, String name) {
        var values = rows.stream().map(row -> row.path(name)).filter(JsonNode::isNumber)
                .map(JsonNode::doubleValue).filter(Double::isFinite).toList();
        return values.size() < 5 ? null : StudyBook.median(values);
    }
}
