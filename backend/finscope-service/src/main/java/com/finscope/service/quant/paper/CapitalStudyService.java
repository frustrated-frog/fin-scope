package com.finscope.service.quant.paper;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.finscope.common.enums.marketpulse.MarketStage;
import com.finscope.common.enums.quant.CapitalTimingMethod;
import com.finscope.dao.marketpulse.MarketPulseRepository;
import com.finscope.rpc.quant.PythonPaperClient;
import org.springframework.stereotype.Service;

import javax.annotation.Resource;
import java.time.LocalDate;

@Service
public class CapitalStudyService {
    @Resource
    private PythonPaperClient paper;
    @Resource
    private MarketPulseRepository pulse;

    public JsonNode catalog() {
        return paper.capitalCatalog();
    }

    public JsonNode market() {
        JsonNode days = paper.capitalMarket();
        addPublishedStages(days);
        return days;
    }

    public JsonNode read(long id) {
        JsonNode report = paper.capitalStudy(id);
        addPublishedStages(report.required("market"));
        return report;
    }

    public JsonNode run(long version, CapitalTimingMethod method) {
        JsonNode report = paper.runCapitalStudy(version, method);
        addPublishedStages(report.required("market"));
        return report;
    }

    public JsonNode deploy(long id) {
        return paper.deployCapitalStudy(id);
    }

    /** 附上当日发布的 Market Pulse 原始判断，回放使用的收盘信号独立保存在实验里。 */
    private void addPublishedStages(JsonNode days) {
        if (days.isEmpty()) {
            return;
        }
        LocalDate first = LocalDate.parse(days.get(0).required("day").asText());
        LocalDate last = LocalDate.parse(days.get(days.size() - 1).required("day").asText());
        var observed = pulse.timelyStages(first, last);
        for (JsonNode row : days) {
            MarketStage stage = observed.get(LocalDate.parse(row.required("day").asText()));
            if (stage != null) {
                ((ObjectNode) row).put("publishedStage", stage.name());
            }
        }
    }
}
