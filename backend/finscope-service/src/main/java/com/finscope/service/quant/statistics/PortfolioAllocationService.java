package com.finscope.service.quant.statistics;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.finscope.common.exception.BusinessException;
import com.finscope.common.exception.ErrorCode;
import com.finscope.dao.quant.PaperStockNameRepository;
import com.finscope.domain.quant.statistics.PortfolioAllocationInput;
import com.finscope.rpc.quant.PythonPaperClient;
import org.springframework.stereotype.Service;

import javax.annotation.Resource;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.regex.Pattern;

@Service
public class PortfolioAllocationService {
    private static final Pattern STOCK = Pattern.compile("(SH|SZ):[0-9]{6}");
    private static final Pattern INDUSTRY_STOCK = Pattern.compile("(SH:6|SZ:[03])[0-9]{5}");
    private static final Pattern VERSION = Pattern.compile("[1-9][0-9]{0,17}");

    @Resource
    private PythonPaperClient paper;
    @Resource
    private PaperStockNameRepository stocks;
    @Resource
    private ObjectMapper json;

    public JsonNode analyze(PortfolioAllocationInput input) {
        LocalDateTime now = LocalDateTime.now(ZoneId.of("Asia/Shanghai"));
        if (input == null || input.source() == null || !List.of("STOCK", "HISTORY", "FORWARD").contains(input.source())
                || input.asOf() == null || input.asOf().isAfter(now.toLocalDate()) || input.days() < 30
                || input.days() > 1095 || input.assets() == null || input.assets().size() < 2
                || input.assets().size() > 16 || input.policy() == null) {
            throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID, "请检查样本来源、日期、区间以及配置对象数量（2 至 16 项）");
        }
        boolean stock = "STOCK".equals(input.source());
        Set<String> keys = new HashSet<>();
        double invested = 0;
        for (var asset : input.assets()) {
            if (asset == null || asset.key() == null || !(stock ? STOCK : VERSION).matcher(asset.key()).matches()
                    || !keys.add(asset.key()) || asset.current() == null || !Double.isFinite(asset.current())
                    || asset.current() < 0 || asset.current() > 1) {
                throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID, "请选择不同的配置对象并填写有效参考权重");
            }
            invested += asset.current();
        }
        if (invested > 1 + 1e-9) {
            throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID, "参考权重之和不能超过 100%");
        }
        ObjectNode request = json.createObjectNode();
        request.put("source", input.source()).put("asOf", input.asOf().toString()).put("days", input.days());
        request.set("policy", options(input.policy()));
        if (input.forecast() != null) {
            request.set("forecast", options(input.forecast()));
        }
        var assets = request.putArray("assets");
        for (var asset : input.assets()) {
            ObjectNode row = assets.addObject().put("key", asset.key()).put("current", asset.current());
            if (asset.budget() != null) {
                row.put("budget", asset.budget());
            }
        }
        if (stock && input.policy().sectorCap() != null) {
            var codes = keys.stream().filter(k -> INDUSTRY_STOCK.matcher(k).matches()).map(k -> k.substring(3)).toList();
            LocalDateTime cutoff = input.asOf().atTime(15, 0);
            if (cutoff.isAfter(now)) {
                cutoff = input.asOf().minusDays(1).atTime(15, 0);
            }
            var memberships = stocks.industriesAt(codes, cutoff);
            for (JsonNode row : request.required("assets")) {
                String key = row.required("key").asText();
                var industry = memberships.get(key.substring(3));
                if (industry != null && INDUSTRY_STOCK.matcher(key).matches()) {
                    ((ObjectNode) row).put("sector", industry.name());
                }
            }
        }
        return paper.portfolioAllocation(request);
    }

    private ObjectNode options(Object value) {
        ObjectNode node = json.valueToTree(value);
        var fields = node.elements();
        while (fields.hasNext()) {
            if (fields.next().isNull()) {
                fields.remove();
            }
        }
        return node;
    }
}
