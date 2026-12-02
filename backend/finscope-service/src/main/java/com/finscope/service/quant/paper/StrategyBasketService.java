package com.finscope.service.quant.paper;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.finscope.common.exception.BusinessException;
import com.finscope.common.exception.ErrorCode;
import com.finscope.rpc.llm.LunaResponsesClient;
import com.finscope.rpc.quant.PythonPaperClient;
import org.springframework.stereotype.Service;

import javax.annotation.Resource;
import java.time.LocalDate;

@Service
public class StrategyBasketService {
    @Resource
    private PythonPaperClient paper;
    @Resource
    private PaperPortfolioRiskService exposures;
    @Resource(name = "quantDecisionClient")
    private LunaResponsesClient luna;

    public JsonNode catalog() {
        return paper.basketCatalog();
    }

    public JsonNode save(JsonNode input) {
        return paper.saveBasket(input);
    }

    public ObjectNode observe(JsonNode input) {
        ObjectNode result = (ObjectNode) paper.observeBasket(input);
        if (result.path("exposure") instanceof ObjectNode exposure) {
            LocalDate day = LocalDate.parse(exposure.required("day").asText());
            exposures.addIndustries(exposure, day.atTime(15, 0));
        }
        return result;
    }

    public JsonNode explain(JsonNode input, String window) {
        if (!"week".equals(window) && !"drawdown".equals(window)) {
            throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID, "请选择最差五日或最大回撤");
        }
        ObjectNode report = observe(input);
        JsonNode period = report.path(window);
        if (!period.isObject() || report.path("common").asInt() < 2) {
            throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID, "当前共同收盘记录不足以解释该区间");
        }
        ObjectNode evidence = report.objectNode();
        evidence.set("mode", report.required("mode"));
        evidence.set("window", period);
        evidence.put("question", "week".equals(window) ? "最差连续五个交易日" : "收盘最大回撤");
        evidence.set("dailySamples", report.required("dailySamples"));
        evidence.set("pairs", report.required("pairs"));
        for (JsonNode sleeve : report.required("sleeves")) {
            ObjectNode row = evidence.withArray("strategies").addObject();
            row.set("id", sleeve.required("version"));
            row.set("name", sleeve.required("name"));
            row.set("initialWeight", sleeve.required("initial"));
        }
        if (!luna.isConfigured()) {
            throw new BusinessException(ErrorCode.LLM_SERVICE_ERROR, "请配置本机 OpenAI 密钥后生成组合讲解");
        }
        addPeriodExposure(evidence, "opening", input, report, period.required("start").asText());
        addPeriodExposure(evidence, "closing", input, report, period.required("end").asText());
        String explanation;
        try {
            explanation = luna.completeText("你是量化学习助教，阅读已核对的组合账本。用中文两小段解释所选区间的各策略贡献和分散效果。"
                    + "window.contributions 与 strategies 一一对应，以区间期初组合净值为分母，加总为组合收益。"
                    + "pairs 与 dailySamples 是全样本数据。区分历史和模拟。opening 与 closing 是期初期末核对的穿透快照，只描述已知现金和共同持股，不能据此断言因果。"
                    + "只能引用输入中的证据，数字换算为百分比，写明起止日。", evidence.toString(), 1000);
        } catch (Exception error) {
            throw new BusinessException(ErrorCode.LLM_SERVICE_ERROR, "组合讲解暂时无法生成，可以重试", error);
        }
        if (explanation == null || explanation.isBlank()) {
            throw new BusinessException(ErrorCode.LLM_SERVICE_ERROR, "本次讲解为空，请重试");
        }
        return evidence.objectNode().put("text", explanation).put("model", luna.model())
                .put("start", period.required("start").asText()).put("end", period.required("end").asText());
    }
    private void addPeriodExposure(ObjectNode evidence, String key, JsonNode input, ObjectNode report, String day) {
        JsonNode exposure = report.path("exposure");
        if (!day.equals(exposure.path("day").asText())) {
            ObjectNode dated = input.deepCopy();
            dated.put("day", day);
            exposure = observe(dated).path("exposure");
        }
        ObjectNode snapshot = evidence.putObject(key);
        snapshot.put("day", day);
        snapshot.set("cash", exposure.path("cash"));
        snapshot.set("missing", exposure.path("missing"));
        if (!exposure.path("missing").isEmpty()) {
            return;
        }
        for (JsonNode holding : exposure.path("holdings")) {
            if (holding.path("parts").size() > 1) {
                ObjectNode shared = snapshot.withArray("sharedHoldings").addObject();
                shared.set("stock", holding.path("name"));
                shared.set("weight", holding.path("weight"));
            }
        }
    }
}
