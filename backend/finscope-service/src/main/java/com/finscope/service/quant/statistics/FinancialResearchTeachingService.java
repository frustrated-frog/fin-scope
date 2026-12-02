package com.finscope.service.quant.statistics;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.finscope.common.exception.BusinessException;
import com.finscope.common.exception.ErrorCode;
import com.finscope.rpc.llm.LunaResponsesClient;
import org.springframework.stereotype.Service;

import javax.annotation.Resource;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;

@Service
public class FinancialResearchTeachingService {
    @Resource(name = "quantDecisionClient")
    private LunaResponsesClient luna;

    private final Map<String, ObjectNode> reports = new LinkedHashMap<>();

    public synchronized String remember(ObjectNode query, ObjectNode result) {
        ObjectNode context = result.objectNode();
        context.set("query", query.deepCopy());
        context.set("tradingDays", result.path("days"));
        context.set("stocksWithReturns", result.path("stocks"));
        ObjectNode sample = context.putObject("sample");
        sample.set("dailyExcessDistribution", result.path("distribution"));
        sample.set("groupsLowMidHigh", result.path("factorStudy").path("comparisons"));
        sample.set("pairedFactorStatistics", result.path("factorStudy").path("decay"));
        JsonNode cross = result.path("crossSection");
        ObjectNode snapshot = context.putObject("snapshot");
        snapshot.set("day", cross.path("day"));
        snapshot.set("membershipDate", cross.path("sourceDay"));
        snapshot.set("fieldCoverage", cross.path("fields"));
        snapshot.put("stocks", cross.path("rows").size());
        JsonNode events = result.path("events");
        ObjectNode event = context.putObject("event");
        event.set("curve", events.path("curve"));
        event.set("eligible", events.path("eligible"));
        event.put("completeWindows", events.path("observations").size());
        return save(context);
    }

    public synchronized String rememberPricing(ObjectNode query, ObjectNode result) {
        ObjectNode context = result.objectNode();
        context.set("query", query.deepCopy());
        JsonNode study = result.required("study");
        for (String view : java.util.List.of("pricing", "drawdown")) {
            ObjectNode focus = context.putObject(view);
            focus.set("subject", result.path("name"));
            focus.set("method", study.path("method"));
            focus.set("marketModel", study.path("market"));
            focus.set("styleModel", study.path("multi"));
            focus.set("period", study.path("periods").path("pricing".equals(view) ? "latest" : "drawdown"));
            focus.set("factors", result.path("factors"));
        }
        return save(context);
    }

    private String save(ObjectNode context) {
        String id = UUID.randomUUID().toString();
        reports.put(id, context);
        if (reports.size() > 64) {
            reports.remove(reports.keySet().iterator().next());
        }
        return id;
    }

    public ObjectNode explain(String id, String view) {
        String focus = switch (view) {
            case "pricing", "drawdown" -> "讲解指定账户或资产在 period 起止日期的贡献与拖累。actual 是原始股票行情或账户收盘权益算出的实际收益，fitted 才是模型估算。贡献按期初实际权益链接；alpha 是回归截距，residual 是剩余收益，不能直接解释为能力。REGRESSION 为样本内回归，HOLDINGS 为按期初持仓加权的事前股票暴露估算，说明持仓覆盖率。period 为空时只说明数据情况，不推断贡献。";
            case "sample" -> "解释因子预处理选择、IC、Rank IC 和 1、5、20 日同期高低组收益差。spread 已按相同信号日配对，IC 是相关系数。全池与行业内分组覆盖可不同，指出差异与局限。";
            case "event" -> "解释本类事件的反应日与累计平均异常收益、完整窗口数。财报以公告后的首个交易日为 T0。";
            case "snapshot" -> "讲解本截面的估值和财报字段、公告日期和样本覆盖。区分财报期、市值日期与当时可用版本。";
            default -> throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID, "未知研究视图");
        };
        ObjectNode context;
        synchronized (this) {
            context = reports.get(id);
        }
        if (context == null || !context.has(view)) {
            throw new BusinessException(ErrorCode.RESOURCE_NOT_FOUND, "本次样本已过期，请重新计算后生成讲解");
        }
        ObjectNode excerpt = context.deepCopy().retain("query", "tradingDays", "stocksWithReturns", view);
        if (!luna.isConfigured()) {
            throw new BusinessException(ErrorCode.LLM_SERVICE_ERROR, "请配置本机 OpenAI 密钥后生成研究讲解");
        }
        try {
            String text = luna.completeText("你是中文量化研究助教。" + focus
                    + "根据本次计算写两至三段，写明研究区间。引用具体数字，收益小数转为百分比。"
                    + "区分描述统计和因果，缺失值保留未知。", excerpt.toString(), 1100);
            if (text != null && !text.isBlank()) {
                return context.objectNode().put("text", text).put("model", luna.model());
            }
        } catch (Exception error) {
            throw new BusinessException(ErrorCode.LLM_SERVICE_ERROR, "本次研究讲解暂时无法生成，请重试", error);
        }
        throw new BusinessException(ErrorCode.LLM_SERVICE_ERROR, "本次讲解为空，请重试");
    }
}
