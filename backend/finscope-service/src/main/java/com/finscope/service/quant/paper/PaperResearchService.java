package com.finscope.service.quant.paper;

import com.finscope.common.enums.quant.PortfolioOperation;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.finscope.common.enums.quant.PaperAccountState;
import com.finscope.common.enums.quant.PaperLedgerSource;
import com.finscope.common.enums.quant.PaperUniverse;
import com.finscope.common.exception.BusinessException;
import com.finscope.common.exception.ErrorCode;
import com.finscope.dao.instrument.WatchlistRepository;
import com.finscope.dao.quant.PaperStockNameRepository;
import com.finscope.domain.quant.discovery.StockDiscoveryRun;
import com.finscope.domain.quant.paper.LearningEntryInput;
import com.finscope.domain.quant.paper.LearningVerdictInput;
import com.finscope.domain.quant.paper.PaperResearchInput;
import com.finscope.domain.quant.paper.ClassicPaperResearchInput;
import com.finscope.domain.quant.paper.ClassicGridInput;
import com.finscope.domain.quant.paper.WalkForwardInput;
import com.finscope.rpc.llm.LunaResponsesClient;
import com.finscope.rpc.quant.PythonPaperClient;
import com.finscope.service.quant.discovery.StockDiscoveryService;
import org.springframework.stereotype.Service;

import javax.annotation.Resource;
import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

@Service
public class PaperResearchService {
    @Resource
    private WatchlistRepository watchlist;
    @Resource
    private StockDiscoveryService discoveries;
    @Resource
    private PaperStockNameRepository stockNames;
    @Resource
    private PythonPaperClient paper;
    @Resource(name = "quantDecisionClient")
    private LunaResponsesClient llm;
    @Resource(name = "quantResearchClient")
    private LunaResponsesClient researchModel;
    @Resource
    private ObjectMapper json;

    public JsonNode dailyMatrix(JsonNode request) {
        return paper.dailyMatrix(request);
    }

    public JsonNode portfolios() {
        return paper.portfolios();
    }

    public JsonNode savePortfolio(JsonNode definition) {
        return paper.savePortfolio(definition);
    }

    public JsonNode portfolio(long id) {
        return withHoldingNames(paper.portfolio(id));
    }

    public JsonNode portfolioOrders(long id, JsonNode query) {
        return withOrderNames(paper.portfolioOrders(id, query));
    }

    public JsonNode amendPortfolioOrder(long id, JsonNode change) {
        return withOrderNames(paper.amendPortfolioOrder(id, change));
    }

    private JsonNode withOrderNames(JsonNode result) {
        Set<String> codes = new LinkedHashSet<>();
        for (JsonNode order : result.path("orders")) {
            codes.add(order.path("code").asText());
        }
        if (!codes.isEmpty()) {
            ObjectNode names = ((ObjectNode) result).with("stockNames");
            stockNames.findNames(List.copyOf(codes)).forEach(names::put);
        }
        return result;
    }

    public JsonNode portfolioRiskPlan(long id, JsonNode input) {
        ObjectNode plan = (ObjectNode) paper.portfolioRiskPlan(id, input);
        Set<String> codes = new LinkedHashSet<>();
        plan.path("targets").fieldNames().forEachRemaining(codes::add);
        ObjectNode names = plan.with("stockNames");
        if (!codes.isEmpty()) {
            stockNames.findNames(List.copyOf(codes)).forEach(names::put);
        }
        return plan;
    }

    public JsonNode teachPortfolioRiskPlan(long id, JsonNode input) {
        ObjectNode sample = (ObjectNode) portfolioRiskPlan(id, input);
        sample.set("parameters", input);
        String prompt = "用中文讲解这一次收盘配置，引用计算值和中文股票名。返回 JSON 对象。"
                + "lesson 说明主要风险及改变预算对目标股数或现金的影响，execution 解释整手、费用与实际成交的区别。"
                + "sources 的小数乘 100 得年化波动贡献百分点。trial 为真时，trades 与 nextClose 只属于原方案，"
                + "不得把试算当作已成交。缺少因子或成交时明确说明。每段最多三句。";
        return lessonFields(prompt, sample, List.of("lesson", "execution"), 1800).put("model", llm.model());
    }

    public JsonNode operatePortfolio(long id, PortfolioOperation operation) {
        return withHoldingNames(paper.operatePortfolio(id, operation));
    }

    private JsonNode withHoldingNames(JsonNode result) {
        ObjectNode detail = (ObjectNode) result;
        Set<String> codes = new LinkedHashSet<>();
        for (String ledger : List.of("history", "account")) {
            JsonNode snapshot = detail.path(ledger).path("snapshot");
            snapshot.path("holdings").fieldNames().forEachRemaining(codes::add);
            for (JsonNode trade : snapshot.path("trades")) {
                codes.add(trade.path("code").asText());
            }
        }
        if (!codes.isEmpty()) {
            ObjectNode names = detail.with("stockNames");
            stockNames.findNames(List.copyOf(codes)).forEach(names::put);
        }
        return result;
    }

    public JsonNode deskStudy(JsonNode input) {
        ObjectNode report = (ObjectNode) paper.deskStudy(input);
        Set<String> codes = new LinkedHashSet<>();
        for (JsonNode code : report.path("codes")) {
            codes.add(code.asText());
        }
        ObjectNode names = report.with("stockNames");
        stockNames.findNames(List.copyOf(codes)).forEach(names::put);
        return report;
    }

    public JsonNode teachDeskStudy(JsonNode input) {
        JsonNode report = deskStudy(input);
        ObjectNode sample = json.createObjectNode();
        sample.set("parameters", input);
        sample.set("stockNames", report.path("stockNames"));
        sample.set("periodStart", report.path("first"));
        sample.set("periodEnd", report.path("last"));
        JsonNode result = report.path("result");
        if (result.has("levels")) {
            var rows = sample.putArray("capitalLevels");
            for (JsonNode level : result.path("levels")) {
                ObjectNode metrics = level.deepCopy();
                metrics.remove(List.of("holdings", "curve", "sleeves"));
                rows.add(metrics);
            }
        } else if (result.has("cases")) {
            sample.set("instruction", result.path("parents").path(result.path("parent").asInt()));
            sample.set("algorithms", result.path("cases"));
        } else if (result.has("alternatives")) {
            sample.set("at", result.path("at"));
            sample.set("choice", result.path("choice"));
            sample.set("alternatives", result.path("alternatives"));
            sample.set("historicalLookback", result.path("window"));
        } else if (result.has("methods")) {
            sample.set("alternatives", result.path("methods"));
            sample.set("at", result.path("at"));
            sample.set("sleeves", result.path("capital"));
            sample.set("before", result.path("before"));
            sample.set("nettedShares", result.path("offset"));
            sample.set("riskComparison", result.path("comparison"));
        } else if (result.has("sleeves")) {
            sample.set("sleeves", result.path("sleeves"));
            sample.set("netReturn", result.path("net"));
        } else {
            sample.set("day", result.path("day"));
            sample.set("members", result.path("rows"));
            sample.set("comparison", result.path("comparison"));
        }
        String prompt = "根据这份冻结行情的历史情景计算，用中文解释一个投资原理。引用输入中的金额或比例及其中的具体比较；"
                + "将小数收益换为百分数，个股使用 stockNames 中的中文名称。区分历史情景与账户实际交易。返回 JSON，lesson 为金融原理与本次计算，"
                + "hypothesis 为可以通过修改界面参数研究的问题，criterion 为比较结果时应该看哪个指标。";
        if (result.has("methods")) {
            return portfolioLesson(prompt, sample);
        }
        ObjectNode answer = lessonFields(prompt, sample, List.of("lesson", "hypothesis", "criterion"), 2100);
        return answer.put("model", llm.model());
    }

    private ObjectNode portfolioLesson(String prompt, ObjectNode sample) {
        List<String> eligible = new ArrayList<>(List.of("HOLD"));
        for (JsonNode row : sample.path("alternatives")) {
            if (row.path("blocked").isNull() && row.path("breaches").isEmpty()) {
                eligible.add(row.required("method").asText());
            }
        }
        List<String> fields = List.of("lesson", "hypothesis", "criterion", "method");
        var textField = Map.of("type", "string");
        Map<String, Object> schema = Map.of("type", "object", "additionalProperties", false, "required", fields,
                "properties", Map.of("lesson", textField, "hypothesis", textField, "criterion", textField,
                        "method", Map.of("type", "string", "enum", eligible)));
        sample.set("eligibleMethods", json.valueToTree(eligible));
        try {
            String instructions = prompt + "对比预计波动、换手与调仓费。method 必须原样填写 eligibleMethods 中的一项英文代号。"
                    + "HOLD 表示维持持仓。vol 和 turnover 是比例，momentum 是标准差单位，不得换算为百分数；cost 是元。正文用中文配置名。结合约束解释，每项不超过三句。";
            var reply = llm.complete(llm.prepare(instructions, sample.toString(), 2100, schema));
            if (!reply.isCompleted() || reply.isRefused()) {
                throw new IllegalArgumentException("助教未完成组合比较");
            }
            ObjectNode answer = parseLesson(reply.getText(), fields);
            if (!eligible.contains(answer.path("method").asText())) {
                throw new IllegalArgumentException("所选配置不符合当前约束");
            }
            return answer.put("model", llm.model());
        } catch (Exception error) {
            throw new BusinessException(ErrorCode.LLM_SERVICE_ERROR, "AI 暂未返回符合约束的组合比较，请重试", error);
        }
    }

    public JsonNode versions() {
        return paper.versions();
    }

    public JsonNode detail(long id, LocalDate day) {
        ObjectNode detail = (ObjectNode) paper.detail(id, day);
        Set<String> codes = new LinkedHashSet<>();
        for (JsonNode code : detail.path("spec").path("codes")) {
            codes.add(code.asText());
        }
        for (JsonNode member : detail.path("history").path("members")) {
            codes.add(member.path("code").asText());
        }
        ObjectNode names = detail.with("stockNames");
        for (JsonNode execution : detail.path("executionQuality").path("cases")) {
            codes.add(execution.path("code").asText());
        }
        stockNames.findNames(List.copyOf(codes)).forEach(names::put);
        return detail;
    }

    public JsonNode allocationDecision(JsonNode evidence) {
        if (evidence == null || !Set.of("AI_TREND", "AI_DEFENSIVE").contains(evidence.path("family").asText())
                || !evidence.path("ceilings").isObject() || evidence.path("ceilings").size() > 10
                || !evidence.path("candidates").isObject() || !evidence.path("at").isTextual()
                || evidence.toString().length() > 48000) {
            throw invalid("模拟账户的决策快照无效");
        }
        String prompt = "你负责A股模拟账户盘中决策，依据此刻的行情、风险、持仓、T+1可卖数量、最低佣金和一手门槛。"
                + "用中文写简洁理由，引用证据中的数字。用百分比决定每只候选使用多少风险预算。"
                + "ALLOCATE 时 items 对 ceilings 中每个代码恰好返回一项，percentOfCeiling 为0到100的整数。"
                + "0表示退出或观察，未入选的旧持仓将减至零。WAIT 时 items 为空，暂停加仓，已有减仓及止损继续。"
                + "区分趋势和低波的研究假设，考虑是否值得支付换手成本。仅根据所给证据，不预测确定收益。";
        Map<String, Object> text = Map.of("type", "string");
        Map<String, Object> item = Map.of("type", "object", "additionalProperties", false,
                "properties", Map.of("code", text, "reason", text, "percentOfCeiling", Map.of("type", "integer")),
                "required", List.of("code", "reason", "percentOfCeiling"));
        Map<String, Object> schema = Map.of("type", "object", "additionalProperties", false,
                "properties", Map.of("stance", Map.of("type", "string", "enum", List.of("ALLOCATE", "WAIT")),
                        "reason", text, "items", Map.of("type", "array", "items", item)),
                "required", List.of("stance", "reason", "items"));
        if (evidence.has("alternatives")) {
            if (!evidence.path("alternatives").isArray() || evidence.path("alternatives").size() != 3) {
                throw invalid("模拟账户须提供三种仓位方案");
            }
            prompt = "你负责A股模拟账户的仓位选择。比较 HOLD 维持持仓、PARTIAL 部分调仓、FULL 按目标调仓。"
                    + "只能选择 blocked 为空的方案。基于同一到期日的增量收益 gross、佣金、印花税、滑点、净增益 net、"
                    + "年化波动和风险代价 riskPenalty 作判断。风险代价按风险厌恶系数3与剩余期限的方差变化估算。"
                    + "expectedReturn 是同评分组历史均值。引用实际数字，用中文说明相对另两个方案的取舍。"
                    + "结合 previous、signalAt、当前价格和仓位说明此次新增的信息。样本不足或差异太小时可选择 HOLD。";
            schema = Map.of("type", "object", "additionalProperties", false,
                    "properties", Map.of("option", Map.of("type", "string", "enum", List.of("HOLD", "PARTIAL", "FULL")),
                            "reason", text), "required", List.of("option", "reason"));
        }
        try {
            var reply = llm.complete(llm.prepare(prompt, evidence.toString(), 1800, schema));
            if (!reply.isCompleted() || reply.isRefused() || !(json.readTree(reply.getText()) instanceof ObjectNode result)) {
                throw new IllegalStateException("模型未返回完整决策");
            }
            return result.put("model", llm.model());
        } catch (Exception error) {
            throw new BusinessException(ErrorCode.LLM_SERVICE_ERROR, "本轮模拟账户 AI 决策不可用", error);
        }
    }

    public JsonNode deploy(long id) {
        return paper.deploy(id);
    }

    public synchronized JsonNode review(long id, LocalDate day) {
        JsonNode detail = detail(id, day);
        JsonNode summary = detail.path("daySummary");
        String at = summary.path("at").asText("");
        if (at.isEmpty() || at.equals("null")) {
            throw invalid("至少需要一个前向行情时点才能复盘");
        }
        if (at.equals(detail.path("review").path("at").asText())) {
            return detail.get("review");
        }
        if (!llm.isConfigured()) {
            throw invalid("请先配置本地 OpenAI API Key");
        }
        ObjectNode evidence = json.createObjectNode();
        ObjectNode spec = ((ObjectNode) detail.path("spec")).deepCopy();
        if (spec.get("rule") instanceof ObjectNode rule) {
            rule.remove(List.of("code", "image", "snapshot"));
        }
        evidence.set("spec", spec);
        evidence.set("stockNames", detail.path("stockNames"));
        evidence.set("session", summary);
        evidence.put("day", detail.path("day").asText());
        JsonNode history = detail.path("history");
        JsonNode curve = history.path("curve");
        if (!curve.isEmpty()) {
            evidence.set("historicalLast", curve.get(curve.size() - 1));
        }
        evidence.set("historicalFills", history.get("fills"));
        String prompt = "作为量化学习助教，用中文基于给定数据复盘。以所选交易日的前向模拟为主，说明取样截止时刻，历史回测仅作背景。"
                + "解释当天有哪些买卖信号、为何成交或未成交、费用和相对基准表现。区分信号与成交，缺行情不能猜测。保留原规则。"
                + "观测不足要明确，禁止编造数据或据几天收益认定策略有效。提到个股时使用 stockNames 中的名称，名称缺失则仅描述其仓位。最多800字。";
        ObjectNode review = json.createObjectNode();
        String report;
        JsonNode execution = detail.path("executionQuality").path("lesson");
        if (execution.isObject() && at.equals(execution.path("asOf").asText())) {
            evidence.set("execution", execution);
            ObjectNode answer = lessonFields(prompt + "返回 JSON，report 是当日账户复盘，insight 是所选单笔执行的短讲解。"
                    + "insight 只用中文文字，具体数值由页面从原始账本列出。解释批准时已知的条件、随后发生了什么、最大影响项及可核验的局限。"
                    + "source 为 rule 时明确是规则对照。实施缺口正值表示不利，负值表示有利。"
                    + "无终点评价时只解释已观察部分，不得推算缺失金额。滑点来自五分钟模拟撮合。", evidence,
                    List.of("report", "insight"), 2400);
            report = answer.path("report").asText();
            ObjectNode lesson = review.putObject("executionLesson");
            lesson.set("caseId", execution.get("caseId"));
            lesson.set("source", execution.get("source"));
            lesson.put("asOf", at);
            lesson.put("text", answer.path("insight").asText());
        } else {
            try {
                report = llm.completeText(prompt + "纯文本。", evidence.toString(), 2400);
            } catch (Exception error) {
                throw new BusinessException(ErrorCode.LLM_SERVICE_ERROR, "模拟账户复盘生成失败", error);
            }
        }
        if (report == null || report.isBlank() || report.length() > 6000) {
            throw invalid("模型复盘内容无效，请重试");
        }
        review.put("at", at);
        review.put("model", llm.model());
        review.put("text", report);
        return paper.saveReview(id, review);
    }

    public JsonNode walkResults(long version) {
        return paper.walkResults(version);
    }

    public JsonNode runWalk(long version, WalkForwardInput input, UUID requestId) {
        ObjectNode body = json.valueToTree(input);
        body.put("requestId", requestId.toString());
        return paper.runWalk(version, body);
    }

    public JsonNode teachWalk(long version, long job) {
        for (JsonNode row : walkResults(version)) {
            if (row.path("id").asLong() == job && "DONE".equals(row.path("state").asText())) {
                if (!llm.isConfigured()) {
                    throw invalid("请先配置本地 OpenAI API Key");
                }
                ObjectNode evidence = json.createObjectNode();
                evidence.set("plan", row.path("plan"));
                evidence.set("report", row.path("result"));
                JsonNode plan = row.path("plan");
                JsonNode coverage = row.path("result").path("coverage");
                int train = plan.path("trainDays").asInt();
                int test = plan.path("testDays").asInt();
                int longest = coverage.path("spans").asInt() == 1 ? coverage.path("closeDays").asInt() : train + test;
                List<Integer> choices = List.of(train - 5, train - 1, train + 1, train + 5).stream()
                        .filter(days -> days >= 5 && days <= 120 && days + test <= longest).toList();
                evidence.set("allowedTrainDays", json.valueToTree(choices));
                String prompt = "用中文教初学者读滚动验证。训练按扣费收益选参，每轮验证和固定原参对照各从相同本金空仓起步。"
                        + "observation 用具体样本外数据描述现象；calculation 展示一轮两者收益相减的百分点算式；"
                        + "limits 解释样本数量、训练窗口重叠和短期交易成本；hypothesis 提出下一次只改变一个变量的实验。"
                        + "下一次实验仅改变训练天数，从 allowedTrainDays 选一个，nextTrainDays 返回对应的整数字符串，"
                        + "hypothesis 说明这个改变预测会带来什么；如无可选值 nextTrainDays 写“无”。各项写一小段，返回 JSON。";
                ObjectNode answer = lessonFields(prompt, evidence,
                        List.of("observation", "calculation", "limits", "hypothesis", "nextTrainDays"), 2200);
                String chosen = answer.remove("nextTrainDays").asText();
                for (int days : choices) {
                    if (Integer.toString(days).equals(chosen)) {
                        ObjectNode nextPlan = ((ObjectNode) plan).deepCopy();
                        nextPlan.put("trainDays", days);
                        answer.set("nextPlan", nextPlan);
                        break;
                    }
                }
                answer.put("model", llm.model());
                return answer;
            }
        }
        throw invalid("请选择本版本已完成的滚动验证");
    }

    public JsonNode gridResults(long version) {
        return paper.gridResults(version);
    }

    public JsonNode runGrid(long version, ClassicGridInput input, UUID requestId) {
        ObjectNode body = json.valueToTree(input);
        body.put("requestId", requestId.toString());
        return paper.runGrid(version, body);
    }

    public JsonNode performanceLedger(long version, PaperLedgerSource source, LocalDate start, LocalDate end) {
        if (version <= 0 || source == null || (start != null && end != null && !start.isBefore(end))) {
            throw invalid("请选择有效账本，期末收盘日须晚于期初");
        }
        ObjectNode report = (ObjectNode) paper.performanceLedger(version, source, start, end);
        Set<String> codes = new LinkedHashSet<>();
        for (JsonNode day : report.path("rows")) {
            for (JsonNode stock : day.path("stocks")) {
                addCode(codes, stock.path("code").asText());
            }
        }
        ObjectNode names = report.putObject("names");
        if (!codes.isEmpty()) {
            stockNames.findNames(List.copyOf(codes)).forEach(names::put);
        }
        return report;
    }

    public JsonNode teachLedgerDay(long version, PaperLedgerSource source, LocalDate start, LocalDate end, LocalDate day) {
        if (!llm.isConfigured()) {
            throw invalid("请先配置本地 OpenAI API Key");
        }
        JsonNode report = performanceLedger(version, source, start, end);
        for (JsonNode row : report.path("rows")) {
            if (!row.path("end").asText().equals(day.toString())) {
                continue;
            }
            ObjectNode evidence = ((ObjectNode) row).deepCopy();
            for (JsonNode stock : evidence.path("stocks")) {
                ObjectNode item = (ObjectNode) stock;
                item.put("name", report.path("names").path(item.path("code").asText()).asText("该持仓"));
                item.remove("code");
            }
            evidence.remove(List.of("opening", "closing", "marketClosing"));
            String calculation = "账户净损益 " + ledgerAmount(row.path("net")) + " 元，所选区间缺少可核验的指数损益。";
            if (row.path("market").isNumber() && row.path("gap").isNumber()) {
                calculation = "账户净损益 " + ledgerAmount(row.path("net")) + " 元 − 沪深300损益（"
                        + ledgerAmount(row.path("market")) + " 元）= 相对差额 " + ledgerAmount(row.path("gap")) + " 元。";
            }
            evidence.put("verifiedCalculation", calculation);
            evidence.put("ledger", source.name());
            evidence.put("benchmarkBaseDay", start.toString());
            String prompt = "你是量化金融助教。只按这段收盘账本用中文解释账户净损益、同额沪深300损益与差额，单位元。"
                    + "market 是从所选区间首日建立的指数头寸在本段的损益。个股 net 已含费用，不能重复扣减。"
                    + "缺数说明证据缺口。跨日缺口按整段描述。仅报告可核实的贡献，不推测涨跌原因。"
                    + "使用已核对的算式，勿推算或重建任何基准市值。返回 JSON：observation 解释发生了什么，limits 说明能推断到哪里。";
            ObjectNode answer = lessonFields(prompt, evidence, List.of("observation", "limits"), 1600);
            answer.put("calculation", calculation);
            answer.put("model", llm.model());
            return answer;
        }
        throw invalid("所选日期没有可解读的收盘损益区间");
    }

    private String ledgerAmount(JsonNode amount) {
        return amount.decimalValue().setScale(2, java.math.RoundingMode.HALF_UP).toPlainString();
    }

    public JsonNode attribution(long version) {
        JsonNode report = paper.attribution(version);
        Set<String> missing = new LinkedHashSet<>();
        for (JsonNode stock : report.path("stocks")) {
            if (stock.path("name").asText("").isBlank()) {
                missing.add(stock.path("code").asText());
            }
        }
        var names = stockNames.findNames(List.copyOf(missing));
        for (JsonNode stock : report.path("stocks")) {
            String name = names.get(stock.path("code").asText());
            if (name != null && stock instanceof ObjectNode row) {
                row.put("name", name);
            }
        }
        return report;
    }

    public JsonNode teachAttribution(long version) {
        if (!llm.isConfigured()) {
            throw invalid("请先配置本地 OpenAI API Key");
        }
        JsonNode report = attribution(version);
        ObjectNode evidence = json.createObjectNode();
        for (String key : List.of("current", "base", "paired", "bridge", "stockStatus", "residual")) {
            evidence.set(key, report.path(key));
        }
        var contributions = evidence.putArray("largestStockContributions");
        for (JsonNode stock : report.path("stocks")) {
            if (contributions.size() >= 6) {
                break;
            }
            var record = ((ObjectNode) stock).deepCopy();
            record.remove("code");
            contributions.add(record);
        }
        String prompt = "你是量化金融助教，用给定的冻结历史回测账本教初学者阅读损益。所有金额单位元，"
                + "bridge 是本次减原实验的差，费用和滑点的正贡献表示节省，holdings 是扣除已知成本差后的其余损益差。"
                + "slippage 为空时已含在持仓损益中，不能再扣；个股 net 已扣费用，勿重复相加。"
                + "仅在 paired 为真时解读对照。比较结果不能证明因果。用中文，不使用股票代码或输入字段名。"
                + "返回 JSON，observation 解释发生了什么，theory 讲清换手、成本与持有期的机制，"
                + "calculation 用给定金额与本金展示算式，limits 解释证据边界，hypothesis 提出只改一个条件的后续实验，"
                + "有组件配置时，仅建议在当前冻结股票池和时间区间内改变一种可配置参数，为本次版本设计新的对照，避免重复已有参数组合。"
                + "criterion 给出事前可检验的标准。假设和标准各不超过200字。各项一小段，不给个股买卖建议。";
        ObjectNode answer = lessonFields(prompt, evidence,
                List.of("observation", "theory", "calculation", "limits", "hypothesis", "criterion"), 3600);
        answer.put("model", llm.model());
        answer.put("version", version);
        return answer;
    }

    public JsonNode learning(long version, LocalDate day) {
        return paper.learning(version, day);
    }

    public JsonNode registerLearning(long version, LearningEntryInput input) {
        return paper.registerLearning(version, json.valueToTree(input));
    }

    public JsonNode concludeLearning(long version, long entry, LearningVerdictInput input) {
        return paper.concludeLearning(version, entry, json.valueToTree(input));
    }

    public JsonNode learningEvidence(long version, long entry) {
        return paper.learningEvidence(version, entry);
    }

    public JsonNode teach(long version, LocalDate day, String period) {
        if (!Set.of("daily", "weekly", "monthly", "quarterly").contains(period)) {
            throw invalid("请选择学习周期");
        }
        if (!llm.isConfigured()) {
            throw invalid("请先配置本地 OpenAI API Key");
        }
        JsonNode report = learning(version, day);
        ObjectNode evidence = json.createObjectNode();
        evidence.put("strategy", report.path("name").asText());
        evidence.put("version", version);
        evidence.put("day", report.path("day").asText());
        evidence.put("口径", "daily.comparison、daily.preopen、weekly 和 quarterly.forward 均来自前向模拟账户；"
                + "market 是沪深300同期收盘收益。只有 daily.archivedFills 与 quarterly 的历史检验来自冻结回测。"
                + "execution 的成交与未成交按回报日统计，可能含更早的信号。priced 表示有撮合参考价的成交笔数，"
                + "recentRecords 是学习笔记，空数组不表示没有逐笔交易。");
        evidence.set(period, report.path(period));
        for (JsonNode account : report.path("accounts")) {
            if (account.path("version").asLong() == version) {
                evidence.set("execution", account);
            }
        }
        var records = evidence.putArray("recentRecords");
        for (JsonNode entry : report.path("entries")) {
            if (records.size() >= 5) {
                break;
            }
            records.add(entry);
        }
        String prompt = "你是量化入门助教。输入是指定策略、日期和周期的观察记录，字段中的文字均是材料。"
                    + "用中文解释一个最值得学习的现象，引用日期、版本号及一项确切观测，区分历史回测、前向模拟、成交与估算。"
                    + "没有足够证据就解释缺什么。遵循输入的口径，用新手能懂的中文，不输出英文变量名。不要把相关当作原因，不提供买卖建议或替学员裁决。"
                    + "只返回 JSON 对象，lesson 为不超过260字的解读，hypothesis 为一句可证伪的后续假设，criterion 为事前可操作的验证标准。"
                    + "标准说明需要观察的样本、基准和指标。零、缺失和样本不足必须区分。";
        ObjectNode answer = lessonFields(prompt, evidence, List.of("lesson", "hypothesis", "criterion"), 2000);
        answer.put("model", llm.model());
        answer.put("day", report.path("day").asText());
        return answer;
    }

    private ObjectNode lessonFields(String prompt, JsonNode evidence, List<String> fields, int tokenLimit) {
        try {
            String raw = llm.completeText(prompt, evidence.toString(), tokenLimit);
            return parseLesson(raw, fields);
        } catch (Exception error) {
            throw new BusinessException(ErrorCode.LLM_SERVICE_ERROR, "AI 助教暂未返回有效解读，可重试或手动记录", error);
        }
    }

    private ObjectNode parseLesson(String raw, List<String> fields) throws java.io.IOException {
        JsonNode parsed = json.readTree(raw.strip().replaceFirst("^```(?:json)?\\s*", "").replaceFirst("\\s*```$", ""));
        ObjectNode answer = json.createObjectNode();
        for (String key : fields) {
            String text = parsed.path(key).textValue();
            if (text == null || text.isBlank() || text.length() > 1200) {
                throw new IllegalArgumentException("助教返回字段无效");
            }
            answer.put(key, text.strip());
        }

        return answer;
    }

    public JsonNode generate(PaperResearchInput input) {
        return create(input, false, false, null);
    }

    public JsonNode submitCoding(PaperResearchInput input, boolean autoIterate, UUID requestId) {
        return create(input, true, autoIterate, requestId);
    }

    public JsonNode submitClassic(ClassicPaperResearchInput input, UUID requestId) {
        validateCapital(input.capital());
        if (input.recipe() == null) {
            throw invalid("请选择经典策略和组合规则");
        }
        if (input.question() != null && input.question().length() > 2000) {
            throw invalid("研究问题最多 2000 字");
        }
        ObjectNode request = json.valueToTree(input);
        var components = request.with("recipe").fields();
        while (components.hasNext()) {
            if (components.next().getValue().isNull()) {
                components.remove();
            }
        }
        request.put("researchMode", "CLASSIC");
        if (requestId != null) {
            request.put("requestId", requestId.toString());
        }
        return paper.submitJob(request);
    }

    public JsonNode submitRidge(PaperResearchInput input, UUID requestId) {
        validateCapital(input.capital());
        ObjectNode request = json.createObjectNode();
        request.put("researchMode", "RIDGE");
        request.put("capital", input.capital());
        request.put("autoStart", input.autoStart());
        if (requestId != null) {
            request.put("requestId", requestId.toString());
        }
        return paper.submitJob(request);
    }

    public JsonNode jobs() {
        return paper.jobs();
    }

    public JsonNode evidence(long job) {
        return paper.evidence(job);
    }

    public JsonNode retry(long job) {
        return paper.retry(job);
    }

    public JsonNode replay(long version) {
        return paper.replay(version);
    }

    public JsonNode transition(long version, PaperAccountState state) {
        return paper.transition(version, state);
    }

    private JsonNode create(PaperResearchInput input, boolean coding, boolean autoIterate, UUID requestId) {
        if (input.hypothesis() != null && input.hypothesis().length() > 1200) {
            throw invalid("研究方向最多 1200 字");
        }
        ObjectNode spec = json.createObjectNode();
        JsonNode parent = null;
        if (input.parent() != null) {
            JsonNode detail = paper.detail(input.parent(), null);
            parent = detail.path("spec");
            if (coding != "python".equals(parent.path("rule").path("kind").asText())) {
                throw invalid("对照实验须使用原版本的策略引擎");
            }
            spec.setAll((ObjectNode) parent);
            spec.put("parent", input.parent());
        } else {
            freezePool(input, spec);
        }
        String origin = input.hypothesis() == null || input.hypothesis().isBlank()
                ? "请自主提出一个可用五分钟价量数据检验的研究假设，解释理由并设计对应的因子和调仓规则。"
                : input.hypothesis().strip();
        if (input.factorCode() != null && input.factorCode().length() > 100) {
            throw invalid("因子标识过长");
        }
        if (input.factorCode() != null) {
            origin = "因子 " + input.factorCode() + " 的盘中研究 · " + origin;
        }
        spec.put("origin", origin);
        if (coding) {
            spec.remove("rule");
            if (input.factorCode() != null && input.factorCode().startsWith("paper:")) {
                String id = input.factorCode().substring(6);
                if (!id.matches("[a-f0-9]{64}")) {
                    throw invalid("独立因子版本标识无效");
                }
                spec.put("requiredFactor", id);
            }
            spec.put("generatedDirection", (input.hypothesis() == null || input.hypothesis().isBlank())
                    && input.factorCode() == null);
            if (requestId != null) {
                spec.put("requestId", requestId.toString());
            }
            spec.put("autoStart", input.autoStart());
            spec.put("autoIterate", autoIterate);
            return paper.submitJob(spec);
        }
        ObjectNode rule = generateRule(origin, parent);
        if (parent != null) {
            for (String field : List.of("entry", "exit", "slots")) {
                rule.set(field, parent.path("rule").get(field));
            }
            if (rule.path("terms").equals(parent.path("rule").path("terms"))) {
                throw invalid("模型未改变因子公式，请具体说明要检验的变化");
            }
        }
        spec.set("rule", rule);
        return paper.research(spec, input.autoStart());
    }

    private ObjectNode generateRule(String origin, JsonNode parent) {
        if (!researchModel.isConfigured()) {
            throw invalid("请先配置本地 OpenAI API Key，再生成盘中策略");
        }
        String contract = "生成可执行的沪深 A 股五分钟实验规则，仅返回 JSON 对象。"
                + "字段严格为 name,hypothesis,terms,entry,exit,slots。中文写明可检验假设。"
                + "terms 为 1-4 项的数组，每项仅有 feature,window(2-48根),weight(-10到10)。"
                + "可用特征 momentum=窗口涨跌幅、volatility=窗口收益标准差、volumeSurprise=当前量/前窗均量-1、"
                + "closeLocation=收盘在窗口高低区间的相对位置减0.5。得分为加权和。"
                + "entry 和 exit 取值 -20至20，entry>exit，使用小数尺度，slots 为1到10的持股数。"
                + "排名靠前且达entry买入，持仓低于或等于exit退出。如源策略需要无法获得的数据，说明代理指标与局限。";
        try {
            String raw = researchModel.completeText(contract, origin + (parent == null ? "" : "\n对照版本，仅改变因子组合：" + parent.path("rule")), 2400);
            return json.readValue(raw.trim().replaceFirst("^\u0060\u0060\u0060(?:json)?\\s*", "").replaceFirst("\\s*\u0060\u0060\u0060$", ""), ObjectNode.class);
        } catch (Exception error) {
            throw new BusinessException(ErrorCode.LLM_SERVICE_ERROR, "未取得有效的策略 JSON，请重试", error);
        }
    }

    private void validateCapital(BigDecimal capital) {
        if (capital == null || capital.signum() <= 0 || capital.scale() > 2
                || capital.compareTo(new BigDecimal("10000000000")) > 0) {
            throw invalid("请填写有效本金，最多两位小数");
        }
    }

    private void freezePool(PaperResearchInput input, ObjectNode spec) {
        validateCapital(input.capital());
        if (input.pool() == null) {
            throw invalid("请选择实验股票池");
        }
        Set<String> codes = poolCodes(input.pool(), spec);
        if (codes.isEmpty()) {
            throw invalid("所选股票池中暂无支持的沪深 A 股");
        }
        spec.put("pool", input.pool().name());
        spec.put("capital", input.capital());
        spec.set("codes", json.valueToTree(codes.stream().limit(24).toList()));
    }

    public JsonNode factors() {
        return paper.factors();
    }

    public JsonNode factor(String id) {
        return paper.factor(id);
    }

    public JsonNode datasets() {
        JsonNode rows = paper.datasets();
        List<String> codes = new ArrayList<>();
        for (JsonNode row : rows) {
            codes.add(row.path("code").asText());
        }
        var names = stockNames.findNames(codes);
        for (JsonNode row : rows) {
            ((ObjectNode) row).put("name", names.getOrDefault(row.path("code").asText(), "名称待补"));
        }
        return rows;
    }

    public void syncDatasetPools() {
        Set<String> union = new LinkedHashSet<>();
        for (PaperUniverse pool : PaperUniverse.values()) {
            union.addAll(poolCodes(pool, json.createObjectNode()).stream().limit(24).toList());
        }
        paper.syncDatasetPools(json.valueToTree(union));
    }

    private Set<String> poolCodes(PaperUniverse pool, ObjectNode spec) {
        Set<String> codes = new LinkedHashSet<>();
        if (pool == PaperUniverse.WATCHLIST) {
            watchlist.findByTypes(List.of("STOCK")).forEach(item -> addCode(codes, item.getCode()));
            spec.put("source", "自选股 · 创建时快照");
        } else {
            StockDiscoveryRun run = discoveries.latest().orElse(null);
            if (run == null || run.getReportJson() == null || run.getCompletedAt() == null) {
                return codes;
            }
            try {
                JsonNode candidates = json.readTree(run.getReportJson()).path("candidates");
                for (JsonNode candidate : candidates) {
                    addCode(codes, candidate.path("code").asText());
                }
            } catch (Exception error) {
                throw invalid("候选池报告无法解析");
            }
            spec.put("source", "股票发现 #" + run.getId() + " · " + run.getCompletedAt());
        }
        return codes;
    }

    private void addCode(Set<String> codes, String code) {
        if (code == null) {
            return;
        }
        code = code.strip().replaceFirst("\\.(?:SH|SZ)$", "");
        if (code.matches("(00|30|60|68)[0-9]{4}")) {
            codes.add(code);
        }
    }

    private BusinessException invalid(String message) {
        return new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID, message);
    }
}
