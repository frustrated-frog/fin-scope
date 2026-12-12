package com.finscope.rpc.quant;

import com.finscope.common.enums.quant.PortfolioOperation;
import com.fasterxml.jackson.databind.JsonNode;
import com.finscope.common.enums.quant.PaperLedgerSource;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.common.enums.quant.PaperAccountState;
import com.finscope.common.enums.quant.CapitalTimingMethod;
import com.finscope.common.exception.BusinessException;
import com.finscope.common.exception.ErrorCode;
import com.finscope.common.exception.ExternalServiceException;
import com.finscope.rpc.marketintel.FinanceHttpClient;
import com.finscope.rpc.marketintel.FinanceHttpResponse;
import com.finscope.rpc.marketintel.ProviderContractException;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import javax.annotation.Resource;
import java.net.URI;
import java.time.LocalDate;
import java.util.Map;

@Component
public class PythonPaperClient {
    private static final int ALPHA_RESEARCH_MAX_BYTES = 8 * 1024 * 1024;

    @Resource
    private FinanceHttpClient http;
    @Resource
    private ObjectMapper json;
    @Value("${finscope.python-market-data.base-url:http://127.0.0.1:8000}")
    private String baseUrl;
    @Value("${finscope.python-market-data.evaluation-timeout-ms:30000}")
    private int timeoutMs;

    public JsonNode deskStudy(JsonNode input) {
        return call("/desk-studies", input);
    }

    public JsonNode dailyMatrix(JsonNode request) {
        return call("/daily-matrix", request);
    }

    public JsonNode portfolios() {
        return call("/portfolios", null);
    }

    public JsonNode savePortfolio(JsonNode definition) {
        return call("/portfolios", definition);
    }

    public JsonNode portfolio(long id) {
        return call("/portfolios/" + id, null);
    }

    public JsonNode portfolioOrders(long id, JsonNode query) {
        return call("/portfolios/" + id + "/orders", query);
    }

    public JsonNode amendPortfolioOrder(long id, JsonNode change) {
        return call("/portfolios/" + id + "/orders/amend", change);
    }

    public JsonNode portfolioRiskPlan(long id, JsonNode input) {
        return call("/portfolios/" + id + "/risk-plan", input);
    }

    public JsonNode operatePortfolio(long id, PortfolioOperation operation) {
        return call("/portfolios/" + id + "/" + operation.name().toLowerCase(java.util.Locale.ROOT), json.createObjectNode());
    }

    public JsonNode basketCatalog() {
        return call("/strategy-baskets", null);
    }

    public JsonNode observeBasket(JsonNode input) {
        return call("/strategy-baskets", input);
    }

    public JsonNode saveBasket(JsonNode input) {
        return call("/strategy-baskets/save", input);
    }

    public JsonNode capitalCatalog() {
        return call("/capital-studies", null);
    }

    public JsonNode capitalMarket() {
        return call("/capital-studies/market", null);
    }

    public JsonNode capitalStudy(long id) {
        return call("/capital-studies/" + id, null);
    }

    public JsonNode runCapitalStudy(long version, CapitalTimingMethod method) {
        return call("/capital-studies/source/" + version + "?method=" + method.name(), json.createObjectNode());
    }

    public JsonNode deployCapitalStudy(long id) {
        return call("/capital-studies/" + id + "/accounts", json.createObjectNode());
    }

    public JsonNode portfolioAllocation(JsonNode request) {
        return call("/portfolio-allocation", request);
    }

    public JsonNode assetPricing(JsonNode request) {
        return call("/asset-pricing", request);
    }

    public JsonNode financialResearch(JsonNode request) {
        return call("/financial-research", request);
    }

    public JsonNode financialStatistics(JsonNode request) {
        return call("/financial-statistics", request);
    }

    public JsonNode studySources() {
        return call("/research-center/sources", null);
    }

    public JsonNode computeStudy(JsonNode input) {
        return call("/research-center/compute", input);
    }

    public JsonNode versions() {
        return call("", null);
    }

    public JsonNode detail(long id, LocalDate day) {
        return call("/" + id + (day == null ? "" : "?day=" + day), null);
    }

    public JsonNode factors() {
        return call("/factors", null);
    }

    public JsonNode factor(String id) {
        return call("/factors/" + id, null);
    }

    public JsonNode walkResults(long version) {
        return call("/walk-forward/" + version, null);
    }

    public JsonNode runWalk(long version, JsonNode input) {
        return call("/walk-forward/" + version, input);
    }

    public JsonNode gridResults(long version) {
        return call("/grids/" + version, null);
    }

    public JsonNode runGrid(long version, JsonNode input) {
        return call("/grids/" + version, input);
    }

    public JsonNode performanceLedger(long version, PaperLedgerSource source, LocalDate start, LocalDate end) {
        String path = "/" + version + "/performance-ledger?source=" + source.name();
        if (start != null) {
            path += "&start=" + start;
        }
        if (end != null) {
            path += "&end=" + end;
        }
        return call(path, null);
    }

    public JsonNode ledgerFactorRisk(long version, PaperLedgerSource source, LocalDate day) {
        return call("/" + version + "/factor-risk?source=" + source.name() + (day == null ? "" : "&day=" + day), null);
    }

    public JsonNode portfolioRisk(long version, LocalDate day, int window) {
        return call("/" + version + "/portfolio-risk?window=" + window + (day == null ? "" : "&day=" + day), null);
    }

    public JsonNode attribution(long version) {
        return call("/attribution/" + version, null);
    }

    public JsonNode learning(long version, LocalDate day) {
        return call("/learning/" + version + (day == null ? "" : "?day=" + day), null);
    }

    public JsonNode learningEvidence(long version, long entry) {
        return call("/learning/" + version + "/entries/" + entry, null);
    }

    public JsonNode registerLearning(long version, JsonNode input) {
        return call("/learning/" + version + "/entries", input);
    }

    public JsonNode concludeLearning(long version, long entry, JsonNode input) {
        return call("/learning/" + version + "/entries/" + entry, input);
    }

    public JsonNode datasets() {
        return call("/datasets", null);
    }

    public JsonNode syncDatasetPools(JsonNode codes) {
        return call("/datasets/pools", codes);
    }

    public JsonNode jobs() {
        return call("/jobs", null);
    }

    public JsonNode submitJob(JsonNode request) {
        return call("/jobs", request);
    }

    public JsonNode evidence(long job) {
        return call("/jobs/" + job + "/evidence", null);
    }

    public JsonNode retry(long id) {
        return call("/jobs/" + id + "/retry", json.createObjectNode());
    }

    public JsonNode replay(long id) {
        return call("/" + id + "/replay", json.createObjectNode());
    }

    public JsonNode transition(long id, PaperAccountState state) {
        return call("/" + id + "/state/" + state.name(), json.createObjectNode());
    }

    public JsonNode pendingReviews() {
        return call("/pending-reviews", null);
    }

    public JsonNode deploy(long id) {
        return call("/" + id + "/deploy", json.createObjectNode());
    }

    public JsonNode saveReview(long id, JsonNode review) {
        return call("/" + id + "/review", review);
    }

    public JsonNode research(JsonNode spec, boolean autoStart) {
        return call(autoStart ? "?auto_start=true" : "", spec);
    }

    private JsonNode call(String suffix, JsonNode payload) {
        URI uri = URI.create(baseUrl + "/v1/paper/versions" + suffix);
        try {
            FinanceHttpResponse response;
            if (payload == null) {
                response = http.get("PYTHON_PAPER", uri, Map.of(), 8 * 1024 * 1024, timeoutMs);
            } else if ("/desk-studies".equals(suffix) && "alphaResearch".equals(payload.path("mode").asText())) {
                // Includes daily curves and decision details for multiple archived studies.
                response = http.postJson("PYTHON_PAPER", uri, payload.toString(), Map.of(),
                        timeoutMs, ALPHA_RESEARCH_MAX_BYTES);
            } else if ("/financial-research".equals(suffix) || "/asset-pricing".equals(suffix)) {
                response = http.postJson("PYTHON_PAPER", uri, payload.toString(), Map.of(),
                        Math.max(timeoutMs, 120_000), 16 * 1024 * 1024);
            } else {
                response = http.postJson("PYTHON_PAPER", uri, payload.toString(), Map.of(), timeoutMs);
            }
            JsonNode result = json.readTree(response.getBody());
            if (response.getStatus() == 422 || response.getStatus() == 404 || response.getStatus() == 409) {
                throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID,
                        result.path("detail").asText("盘中策略未通过校验，请调整假设或股票池"));
            }
            if (response.getStatus() != 200 || result == null) {
                throw new ExternalServiceException("盘中实验服务暂不可用");
            }
            return result;
        } catch (ProviderContractException error) {
            if (suffix.startsWith("/learning/") && "HTTP_422".equals(error.getErrorType())) {
                String hint = payload == null ? "请选择策略创建日至今天之间的观察日期"
                        : payload.has("outcome") ? "结论已锁定或验证依据不符。请选择登记后的新增模拟记录或由本策略衍生的对照实验"
                        : "请检查观察日期、研究假设与验证标准；已登记的标准不可覆盖";
                throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID, hint, error);
            }
            if (suffix.startsWith("/learning/") && "HTTP_404".equals(error.getErrorType())) {
                throw new BusinessException(ErrorCode.RESOURCE_NOT_FOUND, "策略版本或学习记录不存在", error);
            }
            if ("/asset-pricing".equals(suffix) && "HTTP_404".equals(error.getErrorType())) {
                throw new BusinessException(ErrorCode.RESOURCE_NOT_FOUND, "模拟账户不存在", error);
            }
            if ("/asset-pricing".equals(suffix) && "HTTP_422".equals(error.getErrorType())) {
                throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID, "请检查定价样本、标的、利率与估计窗口", error);
            }
            if ("/financial-research".equals(suffix) && "HTTP_422".equals(error.getErrorType())) {
                throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID,
                        "请选择有效的研究股票池、基准、指标和事件窗口", error);
            }
            if ("/portfolio-allocation".equals(suffix) && "HTTP_422".equals(error.getErrorType())) {
                throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID,
                        "请检查配置目标、资金权重、现金、换手和风险预算的取值", error);
            }
            if (suffix.startsWith("/portfolios") && "HTTP_422".equals(error.getErrorType())) {
                String hint = suffix.endsWith("/start") ? "请先完成组合回测，并确认每个成员策略均有运行中的模拟账户"
                        : "组合未能执行，请检查所选策略的共同冻结行情及配置参数";
                throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID, hint, error);
            }
            if (suffix.startsWith("/strategy-baskets") && "HTTP_422".equals(error.getErrorType())) {
                throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID,
                        "请检查策略、权重及所选日期的收盘记录", error);
            }
            if (suffix.startsWith("/capital-studies/") && "HTTP_422".equals(error.getErrorType())) {
                throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID,
                        "冻结行情、选股时点或前一交易日的择时输入不足，请更换策略或方法", error);
            }
            if ("HTTP_422".equals(error.getErrorType())) {
                throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID,
                        "回测未能执行，请检查规则阈值、因子窗口与股票池的五分钟行情覆盖", error);
            }
            if ("HTTP_404".equals(error.getErrorType())) {
                throw new BusinessException(ErrorCode.RESOURCE_NOT_FOUND, "未找到模拟实验，请检查行情服务版本", error);
            }
            throw new ExternalServiceException(ErrorCode.MARKET_DATA_UNAVAILABLE, "模拟行情请求未完成，请重试", error);
        } catch (BusinessException error) {
            throw error;
        } catch (Exception error) {
            throw new ExternalServiceException(ErrorCode.EXTERNAL_SERVICE_UNAVAILABLE, "盘中实验请求失败，请检查行情服务", error);
        }
    }
}
