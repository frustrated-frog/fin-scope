package com.finscope.rpc.discoveries;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.common.exception.ErrorCode;
import com.finscope.common.exception.ExternalServiceException;
import com.finscope.rpc.marketintel.FinanceHttpClient;
import com.finscope.rpc.marketintel.FinanceHttpResponse;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import javax.annotation.Resource;
import java.net.URI;
import java.util.Map;

@Component
public class IndustrySnapshotClient {
    @Resource
    private FinanceHttpClient http;
    @Resource
    private ObjectMapper json;
    @Value("${finscope.python-market-data.base-url:http://127.0.0.1:8000}")
    private String baseUrl;

    public JsonNode load() {
        try {
            FinanceHttpResponse response = http.get("INDUSTRY_SNAPSHOT",
                    URI.create(baseUrl + "/v1/discoveries/industries"), Map.of(), 4 * 1024 * 1024, 8000);
            if (response.getStatus() != 200) {
                throw new ExternalServiceException("行业截面暂不可用，请检查行情服务版本");
            }
            JsonNode result = json.readTree(response.getBody());
            if (result == null || !result.path("companies").isArray()) {
                throw new ExternalServiceException("行业截面格式异常");
            }
            return result;
        } catch (ExternalServiceException error) {
            throw error;
        } catch (Exception error) {
            if (error instanceof InterruptedException) {
                Thread.currentThread().interrupt();
            }
            throw new ExternalServiceException(ErrorCode.EXTERNAL_SERVICE_UNAVAILABLE, "行业截面读取失败", error);
        }
    }
}
