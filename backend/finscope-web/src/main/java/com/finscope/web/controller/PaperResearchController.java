package com.finscope.web.controller;

import com.finscope.common.enums.quant.PortfolioOperation;
import com.fasterxml.jackson.databind.JsonNode;
import com.finscope.common.enums.quant.PaperLedgerSource;
import com.finscope.common.api.ApiResponse;
import com.finscope.common.enums.quant.PaperAccountState;
import com.finscope.domain.quant.paper.LearningEntryInput;
import com.finscope.domain.quant.paper.LearningVerdictInput;
import com.finscope.domain.quant.paper.PaperResearchInput;
import com.finscope.domain.quant.paper.ClassicPaperResearchInput;
import com.finscope.domain.quant.paper.ClassicGridInput;
import com.finscope.domain.quant.paper.WalkForwardInput;
import com.finscope.service.quant.paper.PaperResearchService;
import com.finscope.service.quant.paper.PaperPortfolioRiskService;
import com.finscope.web.response.ApiResponses;
import org.springframework.format.annotation.DateTimeFormat;
import org.springframework.web.bind.annotation.*;

import javax.annotation.Resource;
import java.time.LocalDate;
import java.util.UUID;

@RestController
@RequestMapping("/api/quant/paper/versions")
public class PaperResearchController {
    @Resource
    private PaperResearchService service;

    @Resource
    private PaperPortfolioRiskService portfolioRisk;

    @PostMapping("/daily-matrix")
    public ApiResponse<JsonNode> dailyMatrix(@RequestBody JsonNode request) {
        return ApiResponses.success(service.dailyMatrix(request));
    }

    @GetMapping("/portfolios")
    public ApiResponse<JsonNode> portfolios() {
        return ApiResponses.success(service.portfolios());
    }

    @PostMapping("/portfolios")
    public ApiResponse<JsonNode> savePortfolio(@RequestBody JsonNode definition) {
        return ApiResponses.success(service.savePortfolio(definition));
    }

    @GetMapping("/portfolios/{id}")
    public ApiResponse<JsonNode> portfolio(@PathVariable long id) {
        return ApiResponses.success(service.portfolio(id));
    }

    @PostMapping("/portfolios/{id}/orders")
    public ApiResponse<JsonNode> portfolioOrders(@PathVariable long id, @RequestBody JsonNode query) {
        return ApiResponses.success(service.portfolioOrders(id, query));
    }

    @PostMapping("/portfolios/{id}/orders/amend")
    public ApiResponse<JsonNode> amendPortfolioOrder(@PathVariable long id, @RequestBody JsonNode change) {
        return ApiResponses.success(service.amendPortfolioOrder(id, change));
    }

    @PostMapping("/portfolios/{id}/risk-plan")
    public ApiResponse<JsonNode> portfolioRiskPlan(@PathVariable long id, @RequestBody JsonNode query) {
        return ApiResponses.success(service.portfolioRiskPlan(id, query));
    }

    @PostMapping("/portfolios/{id}/risk-plan/lesson")
    public ApiResponse<JsonNode> teachPortfolioRiskPlan(@PathVariable long id, @RequestBody JsonNode query) {
        return ApiResponses.success(service.teachPortfolioRiskPlan(id, query));
    }

    @PostMapping("/portfolios/{id}/{operation}")
    public ApiResponse<JsonNode> operatePortfolio(@PathVariable long id, @PathVariable PortfolioOperation operation) {
        return ApiResponses.success(service.operatePortfolio(id, operation));
    }

    @PostMapping("/desk-studies")
    public ApiResponse<JsonNode> deskStudy(@RequestBody JsonNode query) {
        return ApiResponses.success(service.deskStudy(query));
    }

    @PostMapping("/desk-studies/lesson")
    public ApiResponse<JsonNode> teachDeskStudy(@RequestBody JsonNode query) {
        return ApiResponses.success(service.teachDeskStudy(query));
    }

    @PostMapping("/allocation-decision")
    public ApiResponse<JsonNode> allocationDecision(@RequestBody JsonNode evidence) {
        return ApiResponses.success(service.allocationDecision(evidence));
    }

    @GetMapping("/{version}/performance-ledger")
    public ApiResponse<JsonNode> performanceLedger(@PathVariable long version, @RequestParam PaperLedgerSource source,
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate start,
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate end) {
        return ApiResponses.success(service.performanceLedger(version, source, start, end));
    }

    @PostMapping("/{version}/performance-ledger/lesson")
    public ApiResponse<JsonNode> ledgerLesson(@PathVariable long version, @RequestParam PaperLedgerSource source,
            @RequestParam @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate start,
            @RequestParam @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate end,
            @RequestParam @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate day) {
        return ApiResponses.success(service.teachLedgerDay(version, source, start, end, day));
    }

    @GetMapping("/{version}/factor-risk")
    public ApiResponse<JsonNode> ledgerFactorRisk(@PathVariable long version, @RequestParam PaperLedgerSource source,
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate day) {
        return ApiResponses.success(portfolioRisk.ledgerFactorRisk(version, source, day));
    }

    @GetMapping("/{version}/portfolio-risk")
    public ApiResponse<JsonNode> portfolioRisk(@PathVariable long version,
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate day,
            @RequestParam(defaultValue = "60") int window) {
        return ApiResponses.success(portfolioRisk.analyze(version, day, window));
    }

    @GetMapping
    public ApiResponse<JsonNode> versions() {
        return ApiResponses.success(service.versions());
    }

    @PostMapping
    public ApiResponse<JsonNode> generate(@RequestBody PaperResearchInput input) {
        return ApiResponses.success(service.generate(input));
    }

    @GetMapping("/factors")
    public ApiResponse<JsonNode> factors() {
        return ApiResponses.success(service.factors());
    }

    @GetMapping("/factors/{id:[a-f0-9]{64}}")
    public ApiResponse<JsonNode> factor(@PathVariable String id) {
        return ApiResponses.success(service.factor(id));
    }

    @GetMapping("/walk-forward/{version}")
    public ApiResponse<JsonNode> walkResults(@PathVariable long version) {
        return ApiResponses.success(service.walkResults(version));
    }

    @PostMapping("/walk-forward/{version}")
    public ApiResponse<JsonNode> runWalk(@PathVariable long version, @RequestBody WalkForwardInput input,
            @RequestHeader("Idempotency-Key") UUID requestId) {
        return ApiResponses.success(service.runWalk(version, input, requestId));
    }

    @PostMapping("/walk-forward/{version}/{job}/teach")
    public ApiResponse<JsonNode> teachWalk(@PathVariable long version, @PathVariable long job) {
        return ApiResponses.success(service.teachWalk(version, job));
    }

    @GetMapping("/grids/{version}")
    public ApiResponse<JsonNode> gridResults(@PathVariable long version) {
        return ApiResponses.success(service.gridResults(version));
    }

    @PostMapping("/grids/{version}")
    public ApiResponse<JsonNode> runGrid(@PathVariable long version, @RequestBody ClassicGridInput input,
            @RequestHeader("Idempotency-Key") UUID requestId) {
        return ApiResponses.success(service.runGrid(version, input, requestId));
    }

    @GetMapping("/attribution/{version}")
    public ApiResponse<JsonNode> attribution(@PathVariable long version) {
        return ApiResponses.success(service.attribution(version));
    }

    @PostMapping("/attribution/{version}/teach")
    public ApiResponse<JsonNode> teachAttribution(@PathVariable long version) {
        return ApiResponses.success(service.teachAttribution(version));
    }

    @GetMapping("/learning/{version}")
    public ApiResponse<JsonNode> learning(@PathVariable long version,
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate day) {
        return ApiResponses.success(service.learning(version, day));
    }

    @PostMapping("/learning/{version}/teach/{period}")
    public ApiResponse<JsonNode> teach(@PathVariable long version, @PathVariable String period,
            @RequestParam @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate day) {
        return ApiResponses.success(service.teach(version, day, period));
    }

    @GetMapping("/learning/{version}/entries/{entry}")
    public ApiResponse<JsonNode> learningEvidence(@PathVariable long version, @PathVariable long entry) {
        return ApiResponses.success(service.learningEvidence(version, entry));
    }

    @PostMapping("/learning/{version}/entries")
    public ApiResponse<JsonNode> registerLearning(@PathVariable long version, @RequestBody LearningEntryInput input) {
        return ApiResponses.success(service.registerLearning(version, input));
    }

    @PostMapping("/learning/{version}/entries/{entry}")
    public ApiResponse<JsonNode> concludeLearning(@PathVariable long version, @PathVariable long entry,
            @RequestBody LearningVerdictInput input) {
        return ApiResponses.success(service.concludeLearning(version, entry, input));
    }

    @GetMapping("/datasets")
    public ApiResponse<JsonNode> datasets() {
        return ApiResponses.success(service.datasets());
    }

    @GetMapping("/jobs")
    public ApiResponse<JsonNode> jobs() {
        return ApiResponses.success(service.jobs());
    }

    @GetMapping("/jobs/{id}/evidence")
    public ApiResponse<JsonNode> evidence(@PathVariable long id) {
        return ApiResponses.success(service.evidence(id));
    }

    @PostMapping("/jobs")
    public ApiResponse<JsonNode> submit(@RequestBody PaperResearchInput input,
            @RequestParam(defaultValue = "false") boolean autoIterate,
            @RequestHeader(value = "Idempotency-Key", required = false) UUID requestId) {
        return ApiResponses.success(service.submitCoding(input, autoIterate, requestId));
    }

    @PostMapping("/jobs/classic")
    public ApiResponse<JsonNode> submitClassic(@RequestBody ClassicPaperResearchInput input,
            @RequestHeader(value = "Idempotency-Key", required = false) UUID requestId) {
        return ApiResponses.success(service.submitClassic(input, requestId));
    }

    @PostMapping("/jobs/ridge")
    public ApiResponse<JsonNode> submitRidge(@RequestBody PaperResearchInput input,
            @RequestHeader(value = "Idempotency-Key", required = false) UUID requestId) {
        return ApiResponses.success(service.submitRidge(input, requestId));
    }

    @PostMapping("/jobs/{id}/retry")
    public ApiResponse<JsonNode> retry(@PathVariable long id) {
        return ApiResponses.success(service.retry(id));
    }

    @PostMapping("/{id}/replay")
    public ApiResponse<JsonNode> replay(@PathVariable long id) {
        return ApiResponses.success(service.replay(id));
    }

    @PostMapping("/{id}/state/{state}")
    public ApiResponse<JsonNode> transition(@PathVariable long id, @PathVariable PaperAccountState state) {
        return ApiResponses.success(service.transition(id, state));
    }

    @GetMapping("/{id}")
    public ApiResponse<JsonNode> detail(@PathVariable long id,
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate day) {
        return ApiResponses.success(service.detail(id, day));
    }

    @PostMapping("/{id}/review")
    public ApiResponse<JsonNode> review(@PathVariable long id,
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate day) {
        return ApiResponses.success(service.review(id, day));
    }

    @PostMapping("/{id}/deploy")
    public ApiResponse<JsonNode> deploy(@PathVariable long id) {
        return ApiResponses.success(service.deploy(id));
    }
}
