package com.finscope.rpc.discoveries;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.common.exception.ErrorCode;
import com.finscope.common.exception.ExternalServiceException;
import com.finscope.rpc.marketintel.FinanceHttpClient;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import javax.annotation.Resource;
import java.net.URI;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.Map;
import java.util.NavigableMap;
import java.util.TreeMap;

@Component
public class SectorCloseClient {
    @Resource
    private FinanceHttpClient http;
    @Resource
    private ObjectMapper json;
    @Value("${finscope.discoveries.sector-url}")
    private String baseUrl;

    public NavigableMap<LocalDate, Double> load(int code, LocalDate through, Integer year) {
        String file = year == null ? "last" : year.toString();
        try {
            URI uri = URI.create(baseUrl + code + "/01/" + file + ".js");
            var response = http.get("TONGHUASHUN_SECTOR_HISTORY", uri,
                    Map.of("Referer", "https://q.10jqka.com.cn/"), 256 * 1024, 5000);
            String body = response.getBody().strip();
            String prefix = "quotebridge_v4_line_bk_" + code + "_01_" + file + "(";
            if (response.getStatus() != 200 || !body.startsWith(prefix) || !body.endsWith(")")) {
                throw new IllegalArgumentException("行业代码或响应格式异常");
            }
            var root = json.readTree(body.substring(prefix.length(), body.length() - 1));
            var result = new TreeMap<LocalDate, Double>();
            for (String bar : root.path("data").asText().split(";")) {
                String[] fields = bar.split(",", 6);
                if (fields.length < 5) {
                    throw new IllegalArgumentException("缺少行业收盘价");
                }
                LocalDate day = LocalDate.parse(fields[0], DateTimeFormatter.BASIC_ISO_DATE);
                if (day.isAfter(through)) {
                    continue;
                }
                double value = Double.parseDouble(fields[4]);
                if (!Double.isFinite(value) || value <= 0 || (year != null && year != day.getYear())
                        || result.putIfAbsent(day, value) != null) {
                    throw new IllegalArgumentException("行业收盘日或价格异常");
                }
            }
            if (result.isEmpty()) {
                throw new IllegalArgumentException("没有已完成的日线");
            }
            return result;
        } catch (Exception error) {
            if (error instanceof InterruptedException) {
                Thread.currentThread().interrupt();
            }
            throw new ExternalServiceException(ErrorCode.EXTERNAL_SERVICE_UNAVAILABLE, code + " 行业收盘历史不可用", error);
        }
    }
}
