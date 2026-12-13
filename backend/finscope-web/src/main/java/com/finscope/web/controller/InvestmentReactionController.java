package com.finscope.web.controller;

import org.springframework.format.annotation.DateTimeFormat;
import java.time.LocalDate;
import com.finscope.common.enums.investmentobservation.ReactionBoardView;
import com.finscope.common.enums.investmentobservation.ReactionEventSubtype;
import com.finscope.common.enums.investmentobservation.ReactionEventType;
import com.finscope.domain.investmentobservation.ReactionBoard;
import com.finscope.domain.investmentobservation.ReactionBoardQuery;
import com.finscope.web.request.FollowReactionRequest;
import com.finscope.service.investmentobservation.ReactionWorkspaceService;
import com.finscope.domain.investmentobservation.ReactionSource;
import com.finscope.domain.investmentobservation.ReactionHistoryComparison;
import com.finscope.domain.investmentobservation.ReactionChange;
import com.finscope.service.investmentobservation.ReactionRefreshScheduler;
import com.finscope.domain.investmentobservation.ReactionDiscoveryStatus;
import com.finscope.common.api.ApiResponse;
import com.finscope.common.enums.investmentobservation.ReactionSampleState;
import com.finscope.domain.investmentobservation.ReactionCandidate;
import com.finscope.domain.investmentobservation.ReactionRefreshResult;
import com.finscope.service.investmentobservation.ReactionRegistrationService;
import com.finscope.service.investmentobservation.ReactionRefreshService;
import com.finscope.web.request.CreateReactionSampleRequest;
import com.finscope.web.request.ConfirmReactionSampleRequest;
import com.finscope.web.request.ArchiveReactionSampleRequest;
import com.finscope.web.request.ReactionStockQueryRequest;
import com.finscope.web.response.ApiResponses;
import com.finscope.web.response.ReactionSampleResponse;
import com.finscope.web.response.ReactionStockPageResponse;
import org.springframework.web.bind.annotation.*;

import javax.annotation.Resource;
import javax.validation.Valid;
import java.util.List;
import java.util.stream.Collectors;

@RestController
@RequestMapping("/api/investment-reactions")
public class InvestmentReactionController {
    @Resource
    private ReactionRegistrationService registration;
    @Resource
    private ReactionRefreshService refreshService;

    @Resource
    private ReactionRefreshScheduler scheduler;

    @Resource
    private ReactionWorkspaceService workspace;

    @GetMapping("/board")
    public ApiResponse<ReactionBoard> board(@RequestParam(defaultValue = "DAY") ReactionBoardView view,
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate date,
            @RequestParam(required = false) ReactionEventType type, @RequestParam(required = false) ReactionEventSubtype subtype,
            @RequestParam(defaultValue = "") String search, @RequestParam(defaultValue = "false") boolean primaryOnly,
            @RequestParam(defaultValue = "5") int sessions, @RequestParam(defaultValue = "false") boolean ascending,
            @RequestParam(defaultValue = "1") int page, @RequestParam(defaultValue = "20") int size) {
        LocalDate day = date == null ? LocalDate.now(java.time.ZoneId.of("Asia/Shanghai")) : date;
        return ApiResponses.success(workspace.board(new ReactionBoardQuery(view, day, type, subtype, search,
                primaryOnly, sessions, ascending, page, size)));
    }

    @GetMapping("/revision")
    public ApiResponse<Long> revision() {
        return ApiResponses.success(workspace.revision());
    }

    @GetMapping("/events")
    public ApiResponse<com.finscope.web.response.ReactionEventPageResponse> events(
            @ModelAttribute com.finscope.web.request.ReactionEventQueryRequest query) {
        return ApiResponses.success(com.finscope.web.response.ReactionEventPageResponse.from(workspace.query(query.toQuery())));
    }

    @GetMapping("/stocks")
    public ApiResponse<ReactionStockPageResponse> stocks(@ModelAttribute ReactionStockQueryRequest query) {
        return ApiResponses.success(ReactionStockPageResponse.from(workspace.queryStocks(query.toQuery())));
    }

    @GetMapping("/event")
    public ApiResponse<ReactionSampleResponse> event(@RequestParam String key, @RequestParam(required = false) String stock) {
        return ApiResponses.success(ReactionSampleResponse.from(workspace.event(key, stock)));
    }

    @GetMapping("/{id}/versions")
    public ApiResponse<List<ReactionSource>> versions(@PathVariable long id) {
        return ApiResponses.success(workspace.versions(id));
    }

    @PatchMapping("/{id}/exclude")
    public ApiResponse<ReactionSampleResponse> exclude(@PathVariable long id,
            @Valid @RequestBody com.finscope.web.request.ExcludeReactionSampleRequest request) {
        return ApiResponses.success(ReactionSampleResponse.from(workspace.exclude(id, request.getRevision(), request.getExcluded())));
    }

    @GetMapping("/changes")
    public ApiResponse<List<ReactionChange>> changes(
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate date,
            @RequestParam(defaultValue = "9223372036854775807") long beforeId) {
        return ApiResponses.success(workspace.changes(date, beforeId));
    }

    @GetMapping("/followed")
    public ApiResponse<List<ReactionSampleResponse>> followed(@RequestParam(defaultValue = "9223372036854775807") long beforeId) {
        return ApiResponses.success(workspace.followed(beforeId).stream().map(ReactionSampleResponse::from).collect(Collectors.toList()));
    }

    @GetMapping("/{id}/peers")
    public ApiResponse<List<ReactionSampleResponse>> peers(@PathVariable long id) {
        return ApiResponses.success(workspace.peers(id).stream().map(ReactionSampleResponse::from).collect(Collectors.toList()));
    }

    @GetMapping("/{id}/sources")
    public ApiResponse<List<ReactionSource>> sources(@PathVariable long id) {
        return ApiResponses.success(workspace.sources(id));
    }

    @GetMapping("/{id}/extended")
    public ApiResponse<com.finscope.domain.investmentobservation.ReactionCalculation> extended(@PathVariable long id) {
        return ApiResponses.success(refreshService.extended(id));
    }

    @GetMapping("/{id}/overlaps")
    public ApiResponse<List<com.finscope.domain.investmentobservation.ReactionRelatedStage>> overlaps(@PathVariable long id) {
        return ApiResponses.success(workspace.overlaps(id));
    }

    @GetMapping("/{id}/comparables")
    public ApiResponse<ReactionHistoryComparison> comparables(@PathVariable long id,
            @RequestParam(defaultValue = "5") int sessions) {
        return ApiResponses.success(workspace.compare(id, sessions));
    }

    @PatchMapping("/{id}/follow")
    public ApiResponse<List<ReactionSampleResponse>> follow(@PathVariable long id,
            @Valid @RequestBody FollowReactionRequest request) {
        return ApiResponses.success(workspace.follow(id, request.getFollowed()).stream().map(ReactionSampleResponse::from).collect(Collectors.toList()));
    }

    @GetMapping("/discovery")
    public ApiResponse<ReactionDiscoveryStatus> discoveryStatus() {
        return ApiResponses.success(scheduler.status());
    }

    @PostMapping("/sync")
    public ApiResponse<ReactionDiscoveryStatus> sync() {
        scheduler.requestRefresh(true);
        return ApiResponses.success(scheduler.status());
    }

    @GetMapping
    public ApiResponse<List<ReactionSampleResponse>> list(@RequestParam(required = false) ReactionSampleState state,
                                                         @RequestParam(defaultValue = "0") long afterId,
                                                         @RequestParam(defaultValue = "100") int limit) {
        return ApiResponses.success(registration.list(state, afterId, limit).stream()
                .map(ReactionSampleResponse::from).collect(Collectors.toList()));
    }

    @GetMapping("/recent")
    public ApiResponse<List<ReactionSampleResponse>> recent(
            @RequestParam(defaultValue = "9223372036854775807") long beforeId,
            @RequestParam(defaultValue = "100") int limit) {
        return ApiResponses.success(registration.recent(beforeId, limit).stream()
                .map(ReactionSampleResponse::from).collect(Collectors.toList()));
    }

    @GetMapping("/candidates")
    public ApiResponse<List<ReactionCandidate>> candidates() {
        return ApiResponses.success(registration.candidates());
    }

    @GetMapping("/{id}")
    public ApiResponse<ReactionSampleResponse> detail(@PathVariable long id) {
        return ApiResponses.success(ReactionSampleResponse.from(registration.require(id)));
    }

    @PostMapping
    public ApiResponse<ReactionSampleResponse> create(@Valid @RequestBody CreateReactionSampleRequest request) {
        return ApiResponses.success(ReactionSampleResponse.from(registration.createDraft(request.getMajorEventId())));
    }

    @PostMapping("/{id}/confirm")
    public ApiResponse<ReactionSampleResponse> confirm(@PathVariable long id,
                                                       @Valid @RequestBody ConfirmReactionSampleRequest request) {
        return ApiResponses.success(ReactionSampleResponse.from(registration.confirm(id, request.toCommand())));
    }

    @PatchMapping("/{id}/archive")
    public ApiResponse<ReactionSampleResponse> archive(@PathVariable long id,
                                                       @Valid @RequestBody ArchiveReactionSampleRequest request) {
        return ApiResponses.success(ReactionSampleResponse.from(
                registration.archive(id, request.getRevision(), request.getArchived())));
    }

    @PostMapping("/{id}/refresh")
    public ApiResponse<ReactionSampleResponse> refresh(@PathVariable long id) {
        return ApiResponses.success(ReactionSampleResponse.from(refreshService.refresh(id)));
    }

    @PostMapping("/refresh")
    public ApiResponse<ReactionRefreshResult> refreshPending() {
        return ApiResponses.success(refreshService.refreshPending());
    }
}
