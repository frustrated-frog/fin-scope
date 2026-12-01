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
    @Resource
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
        String id = UUID.randomUUID().toString();
        reports.put(id, context);
        if (reports.size() > 64) {
            reports.remove(reports.keySet().iterator().next());
        }
        return id;
    }

    public ObjectNode explain(String id, String view) {
        String focus = switch (view) {
            case "sample" -> "解释因子预处理选择、IC、Rank IC 和 1、5、20 日同期高低组收益差。spread 已按相同信号日配对，IC 是相关系数。全池与行业内分组覆盖可不同，指出差异与局限。";
            case "event" -> "解释本类事件的反应日与累计平均异常收益、完整窗口数。财报以公告后的首个交易日为 T0。";
            case "snapshot" -> "讲解本截面的估值和财报字段、公告日期和样本覆盖。区分财报期、市值日期与当时可用版本。";
            default -> throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID, "未知研究视图");
        };
        ObjectNode context;
        synchronized (this) {
            context = reports.get(id);
        }
        if (context == null) {
            throw new BusinessException(ErrorCode.RESOURCE_NOT_FOUND, "本次样本已过期，请重新计算后生成讲解");
        }
        ObjectNode excerpt = context.deepCopy().retain("query", "tradingDays", "stocksWithReturns", view);
        if (!luna.isConfigured()) {
            throw new BusinessException(ErrorCode.LLM_SERVICE_ERROR, "请配置本机 Luna 后生成研究讲解");
        }
        try {
            String text = luna.completeText("你是中文量化研究助教。" + focus
                    + "根据本次计算写两至三段，写明研究区间。引用具体数字，收益小数转为百分比。"
                    + "同组先对股票等权再对日期等权，多日窗口可能重叠。区分描述统计和因果，缺失值保留未知。", excerpt.toString(), 1100);
            if (text != null && !text.isBlank()) {
                return context.objectNode().put("text", text).put("model", luna.model());
            }
        } catch (Exception error) {
            throw new BusinessException(ErrorCode.LLM_SERVICE_ERROR, "本次研究讲解暂时无法生成，请重试", error);
        }
        throw new BusinessException(ErrorCode.LLM_SERVICE_ERROR, "本次讲解为空，请重试");
    }
}
