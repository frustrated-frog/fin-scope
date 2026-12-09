package com.finscope.service.quant.paper;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.common.enums.quant.PaperLedgerSource;
import com.finscope.common.enums.quant.PaperUniverse;
import com.finscope.common.exception.BusinessException;
import com.finscope.dao.instrument.WatchlistRepository;
import com.finscope.dao.quant.PaperStockNameRepository;
import com.finscope.domain.instrument.WatchlistItem;
import com.finscope.domain.quant.paper.ClassicPaperResearchInput;
import com.finscope.domain.quant.paper.PaperResearchInput;
import com.finscope.rpc.llm.LunaResponsesClient;
import com.finscope.rpc.quant.PythonPaperClient;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.Spy;
import org.mockito.junit.jupiter.MockitoExtension;
import org.junit.jupiter.api.extension.ExtendWith;

import java.math.BigDecimal;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.*;

@ExtendWith(MockitoExtension.class)
class PaperResearchServiceTest {
    @Mock private WatchlistRepository watchlist;
    @Mock private PythonPaperClient paper;
    @Mock private PaperStockNameRepository stockNames;
    @Mock private LunaResponsesClient llm;
    @Mock private LunaResponsesClient researchModel;
    @Spy private ObjectMapper json = new ObjectMapper();
    @InjectMocks private PaperResearchService service;

    @Test
    void portfolioLessonAcceptsOnlyFeasibleMethodsAndExcludesTheFollowingReturn() throws Exception {
        var input = json.readTree("{\"mode\":\"portfolio\",\"version\":17}");
        var result = json.readTree("""
                {"codes":[],"result":{"at":"2026-11-26T15:00","attribution":{"nextClose":"future-only"},
                 "methods":[{"method":"EQUAL","blocked":null,"breaches":[]},
                            {"method":"MIN_VARIANCE","blocked":null,"breaches":["单股上限"]}]}}
                """);
        when(paper.deskStudy(input)).thenReturn(result);
        var reply = new LunaResponsesClient.Reply();
        reply.setCompleted(true);
        reply.setText("""
                {"lesson":"等权换手较低。","hypothesis":"改变资金预算。","criterion":"比较费用。","method":"EQUAL"}
                """);
        when(llm.complete(any())).thenReturn(reply);
        assertEquals("EQUAL", service.teachDeskStudy(input).path("method").asText());
        var evidence = ArgumentCaptor.forClass(String.class);
        verify(llm).prepare(anyString(), evidence.capture(), eq(2100), anyMap());
        assertEquals(json.readTree("[\"HOLD\",\"EQUAL\"]"),json.readTree(evidence.getValue()).get("eligibleMethods"));
        assertFalse(evidence.getValue().contains("future-only"));
        reply.setText(reply.getText().replace("EQUAL","MIN_VARIANCE"));
        assertThrows(BusinessException.class, () -> service.teachDeskStudy(input));
    }

    @Test
    void teachesTheRequestedBudgetTrialWithItsOriginalFillsAndStockNames() throws Exception {
        var input = json.readTree("""
                {"source":"history","day":"2026-11-25","stockCap":0.2}
                """);
        var result = json.readTree("""
                {"trial":true,"targets":{"600001":{"shares":200}},"cost":5.5,"trades":[]}
                """);
        when(paper.portfolioRiskPlan(7, input)).thenReturn(result);
        when(stockNames.findNames(List.of("600001"))).thenReturn(java.util.Map.of("600001", "样本股票"));
        when(llm.completeText(anyString(), anyString(), eq(1800))).thenReturn("""
                {"lesson":"试算目标两百股。","execution":"预计费用五元五角。"}
                """);
        var lesson = service.teachPortfolioRiskPlan(7, input);
        assertTrue(lesson.hasNonNull("execution"));
        var sample = ArgumentCaptor.forClass(String.class);
        verify(llm).completeText(anyString(), sample.capture(), eq(1800));
        var data = json.readTree(sample.getValue());
        assertEquals(input, data.path("parameters"));
        assertEquals("样本股票", data.at("/stockNames/600001").textValue());
        assertTrue(data.path("trial").asBoolean());
    }

    @Test
    void archivesExecutionLessonWithTheCaseKnownAtTheReviewedClose() throws Exception {
        var day = java.time.LocalDate.parse("2026-11-25");
        var detail = json.readTree("""
                {"spec":{"codes":["600001"],"rule":{}},"history":{},"day":"2026-11-25","daySummary":{"at":"close"},
                 "executionQuality":{"cases":[{"code":"600001","laterPrice":"future-only"}],
                 "lesson":{"caseId":"case-one","source":"rule","asOf":"close","total":17}}}
                """);
        when(paper.detail(17, day)).thenReturn(detail);
        when(llm.isConfigured()).thenReturn(true);
        when(llm.model()).thenReturn("test-model");
        when(llm.completeText(anyString(), anyString(), eq(2400))).thenReturn("""
                {"report":"观察期内有规则成交。","insight":"规则对照的剩余买单遇到价格上涨。"}
                """);
        when(paper.saveReview(eq(17L), any())).thenAnswer(call -> call.getArgument(1));
        var review = service.review(17, day);
        assertEquals("case-one", review.at("/executionLesson/caseId").asText());
        assertEquals("rule", review.at("/executionLesson/source").asText());
        assertEquals("close", review.at("/executionLesson/asOf").asText());
        var evidence = ArgumentCaptor.forClass(String.class);
        verify(llm).completeText(anyString(), evidence.capture(), eq(2400));
        assertEquals(17, json.readTree(evidence.getValue()).at("/execution/total").intValue());
        assertFalse(evidence.getValue().contains("future-only"));
    }

    @Test
    void teachesOnlyTheSelectedLedgerInterval() throws Exception {
        var end = java.time.LocalDate.parse("2026-11-27");
        var start = end.minusDays(2);
        var payload = json.readTree("""
                {"rows":[{"end":"2026-11-26","net":100},{"end":"2026-11-27","net":7,"market":-2.5,"gap":9.5,"marketClosing":100,"stocks":null}]}
                """);
        when(llm.isConfigured()).thenReturn(true);
        when(paper.performanceLedger(8, PaperLedgerSource.HISTORY, start, end)).thenReturn(payload);
        when(llm.completeText(anyString(), anyString(), eq(1600))).thenReturn("""
                {"observation":"增加","calculation":"7元","limits":"持仓明细缺失"}
                """);
        assertEquals("账户净损益 7.00 元 − 沪深300损益（-2.50 元）= 相对差额 9.50 元。", service.teachLedgerDay(8, PaperLedgerSource.HISTORY, start, end, end).path("calculation").asText());
        var evidence = ArgumentCaptor.forClass(String.class);
        verify(llm).completeText(anyString(), evidence.capture(), eq(1600));
        assertEquals(7, json.readTree(evidence.getValue()).path("net").asInt());
        assertFalse(json.readTree(evidence.getValue()).has("marketClosing"));
        assertThrows(BusinessException.class, () -> service.teachLedgerDay(8, PaperLedgerSource.HISTORY, start, end, start));
    }

    @Test
    void performanceLedgerPreservesUnpricedDaysAndResolvesStockNamesOnce() throws Exception {
        var end = java.time.LocalDate.parse("2026-11-27");
        var start = end.minusDays(2);
        var payload = json.readTree("""
                {"rows":[{"stocks":[{"code":"600001"}]},{"stocks":null},{"stocks":[{"code":"600001"}]}],"market":null}
                """);
        when(paper.performanceLedger(8, PaperLedgerSource.HISTORY, start, end)).thenReturn(payload);
        when(stockNames.findNames(List.of("600001"))).thenReturn(java.util.Map.of("600001", "示例股票"));
        var report = service.performanceLedger(8, PaperLedgerSource.HISTORY, start, end);
        assertEquals("示例股票", report.at("/names/600001").asText());
        assertTrue(report.at("/rows/1/stocks").isNull());
        assertTrue(report.path("market").isNull());
        assertThrows(BusinessException.class, () -> service.performanceLedger(8, PaperLedgerSource.HISTORY, end, start));
        verifyNoInteractions(llm);
    }

    @Test
    void walkLessonOffersOnlyAFeasibleSingleChangeForTheCompletedRun() throws Exception {
        JsonNode reports = json.readTree("""
                [{"id":14,"state":"DONE","plan":{"parameter":"window","values":[4,6,8],"trainDays":15,"testDays":5},
                "result":{"coverage":{"spans":1,"closeDays":37}}}]
                """);
        when(paper.walkResults(9)).thenReturn(reports);
        when(llm.isConfigured()).thenReturn(true);
        when(llm.completeText(anyString(), anyString(), eq(2200))).thenReturn("""
                {"observation":"持平","calculation":"零个百分点","limits":"四个窗口","hypothesis":"延长训练期","nextTrainDays":"20"}
                """);
        var plan = service.teachWalk(9, 14).path("nextPlan");
        assertEquals(20, plan.path("trainDays").asInt());
        assertEquals(5, plan.path("testDays").asInt());
        assertEquals(3, plan.path("values").size());
    }

    @Test
    void freezesDistinctStocksAndPassesExecutableRuleToReplay() throws Exception {
        WatchlistItem stock = new WatchlistItem();
        stock.setCode("600001");
        when(watchlist.findByTypes(List.of("STOCK"))).thenReturn(List.of(stock, stock));
        when(researchModel.isConfigured()).thenReturn(true);
        when(researchModel.completeText(anyString(), anyString(), eq(2400))).thenReturn("{\"name\":\"动量\"}");
        service.generate(new PaperResearchInput("研究动量", PaperUniverse.WATCHLIST, BigDecimal.TEN, null, null, true));
        ArgumentCaptor<JsonNode> payload = ArgumentCaptor.forClass(JsonNode.class);
        verify(paper).research(payload.capture(), eq(true));
        assertEquals(1, payload.getValue().path("codes").size());
        assertEquals("动量", payload.getValue().path("rule").path("name").asText());
        verify(paper, never()).deploy(anyLong());
    }

    @Test
    void codingJobFreezesTheUniverseAndUsesTheRequestedAgent() {
        WatchlistItem stock = new WatchlistItem();
        stock.setCode("000001");
        when(watchlist.findByTypes(List.of("STOCK"))).thenReturn(List.of(stock));
        var token = java.util.UUID.randomUUID();
        service.submitCoding(new PaperResearchInput("", PaperUniverse.WATCHLIST,
                BigDecimal.TEN, null, null, true), true, token);
        ArgumentCaptor<JsonNode> payload = ArgumentCaptor.forClass(JsonNode.class);
        verify(paper).submitJob(payload.capture());
        JsonNode job = payload.getValue();
        assertEquals(token.toString(), job.path("requestId").asText());
        assertEquals("000001", job.path("codes").get(0).asText());
        assertTrue(job.path("autoIterate").asBoolean());
        assertTrue(job.path("autoStart").asBoolean());
        verifyNoInteractions(llm);
    }

    @Test
    void submitsDatedCohortExperimentWithExplicitCapital() {
        var token = java.util.UUID.randomUUID();
        service.submitRidge(new PaperResearchInput(null, null, BigDecimal.TEN, null, null, false), token);
        ArgumentCaptor<JsonNode> payload = ArgumentCaptor.forClass(JsonNode.class);
        verify(paper).submitJob(payload.capture());
        assertEquals("RIDGE", payload.getValue().path("researchMode").asText());
        assertEquals(token.toString(), payload.getValue().path("requestId").asText());
        assertEquals(10, payload.getValue().path("capital").asInt());
        assertFalse(payload.getValue().path("autoStart").asBoolean());
        verifyNoInteractions(llm, watchlist);
    }

    @Test
    void submitsClassicComparisonUsingExecutionEngineDefaultsForOmittedComponents() {
        var token = java.util.UUID.randomUUID();
        var recipe = new ClassicPaperResearchInput.Components("MOMENTUM", null, null, 7, null,
                null, null, "RISK_PARITY", null, null, null, BigDecimal.valueOf(30), 10,
                new BigDecimal("0.15"), new BigDecimal("0.08"), null);
        var input = new ClassicPaperResearchInput(BigDecimal.valueOf(10000), false, 4L, recipe, "2026-09-01", "2026-11-26", "检验调仓频率");
        service.submitClassic(input, token);
        ArgumentCaptor<JsonNode> payload = ArgumentCaptor.forClass(JsonNode.class);
        verify(paper).submitJob(payload.capture());
        JsonNode job = payload.getValue();
        assertEquals(token.toString(), job.path("requestId").asText());
        assertEquals("CLASSIC", job.path("researchMode").asText());
        assertEquals("检验调仓频率", job.path("question").asText());
        assertEquals("2026-09-01", job.path("startDate").asText());
        assertEquals("2026-11-26", job.path("endDate").asText());
        assertEquals(30, job.path("recipe").path("maxFeeBps").asInt());
        assertEquals("RISK_PARITY", job.path("recipe").path("allocation").asText());
        assertEquals(0.08, job.path("recipe").path("stopLoss").asDouble());
        assertEquals(4L, job.path("reference").asLong());
        assertEquals(10000, job.path("capital").asInt());
        assertFalse(job.path("autoStart").asBoolean());
        assertEquals("MOMENTUM", job.path("recipe").path("family").asText());
        assertEquals(7, job.path("recipe").path("window").asInt());
        assertFalse(job.path("recipe").has("period"));
        verifyNoInteractions(llm, watchlist);
    }

    @Test
    void teachesFromSelectedPeriodAndAccountWithoutRunningResearch() throws Exception {
        var day = java.time.LocalDate.of(2026, 11, 27);
        when(llm.isConfigured()).thenReturn(true);
        when(llm.model()).thenReturn("test-luna");
        var report = json.readTree("""
                {"name":"选中策略","day":"2026-11-27","daily":{"returnDays":5},"quarterly":{"irrelevant":true},
                 "accounts":[{"version":1,"rejected":18},{"version":2,"rejected":0}],"entries":[]}
                """);
        when(paper.learning(1, day)).thenReturn(report);
        when(llm.completeText(anyString(), anyString(), eq(2000))).thenReturn("""
                {"lesson":"18 笔未成交需要核对原因","hypothesis":"执行成本与订单大小有关","criterion":"同规则比较五个交易日"}
                """);
        var answer = service.teach(1, day, "daily");
        var evidence = ArgumentCaptor.forClass(String.class);
        verify(llm).completeText(anyString(), evidence.capture(), eq(2000));
        JsonNode sent = json.readTree(evidence.getValue());
        assertEquals(18, sent.path("execution").path("rejected").asInt());
        assertFalse(sent.has("quarterly"));
        assertEquals("test-luna", answer.path("model").asText());
        verify(paper, never()).deploy(anyLong());
    }

    @Test
    void teachesAttributionFromTheSelectedFrozenLedgerAndResolvesNames() throws Exception {
        JsonNode report = json.readTree("""
                {"current":{"id":9},"base":{"id":8},"paired":true,"bridge":{"net":290.53},
                 "stocks":[{"code":"600001","name":null,"gap":170}],"days":[{"privateDetail":true}]}
                """);
        when(paper.attribution(9)).thenReturn(report);
        when(stockNames.findNames(List.of("600001"))).thenReturn(java.util.Map.of("600001", "样本股票"));
        when(llm.isConfigured()).thenReturn(true);
        when(llm.model()).thenReturn("test-luna");
        when(llm.completeText(anyString(), anyString(), eq(3600))).thenReturn("""
                {"observation":"周频费用较少","theory":"换手产生交易费用","calculation":"按本金换算",
                 "limits":"只有一个区间","hypothesis":"检验双周调仓","criterion":"使用相同费用与本金"}
                """);
        var answer = service.teachAttribution(9);
        var evidence = ArgumentCaptor.forClass(String.class);
        verify(llm).completeText(anyString(), evidence.capture(), eq(3600));
        JsonNode sent = json.readTree(evidence.getValue());
        assertEquals(290.53, sent.path("bridge").path("net").asDouble());
        assertEquals("样本股票", sent.path("largestStockContributions").get(0).path("name").asText());
        assertFalse(sent.has("days"));
        assertFalse(evidence.getValue().contains("600001"));
        assertEquals("test-luna", answer.path("model").asText());
        assertEquals(9, answer.path("version").asInt());
        verify(paper, never()).submitJob(any());
    }

    @Test
    void refusesEmptyPoolBeforeGenerating() {
        assertThrows(BusinessException.class, () -> service.generate(
                new PaperResearchInput("研究动量", PaperUniverse.WATCHLIST, BigDecimal.TEN, null, null, true)));
        verifyNoInteractions(llm, paper);
    }
}
