package com.finscope.web.controller;

import com.finscope.common.api.ApiResponse;
import com.finscope.common.enums.marketlive.FollowState;
import com.finscope.domain.marketlive.LivePanel;
import com.finscope.domain.marketlive.PulseNews;
import com.finscope.domain.marketlive.PulseHistory;
import com.finscope.domain.marketlive.LiveAnalysis;
import com.finscope.domain.marketlive.PulseStructure;
import com.finscope.domain.marketlive.PulseTrack;
import com.finscope.service.marketlive.MarketLiveService;
import com.finscope.web.response.ApiResponses;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import javax.annotation.Resource;

@RestController
@RequestMapping("/api/market-live")
public class MarketLiveController {
    @Resource
    private MarketLiveService service;

    @GetMapping
    public ApiResponse<LivePanel> panel(@RequestParam(defaultValue = "5") int span,
                                        @RequestParam(required = false) Integer minute) {
        return ApiResponses.success(service.panel(span, minute));
    }

    @GetMapping("/structure")
    public ApiResponse<LiveAnalysis<PulseStructure>> structure(@RequestParam int span, @RequestParam int minute) {
        return ApiResponses.success(service.structure(span, minute));
    }

    @GetMapping("/tracking")
    public ApiResponse<LiveAnalysis<PulseTrack.Page>> tracking(@RequestParam int span, @RequestParam int minute,
            @RequestParam(defaultValue = "") String query, @RequestParam(defaultValue = "") String phase,
            @RequestParam(required = false) FollowState state, @RequestParam(defaultValue = "1") int page) {
        return ApiResponses.success(service.tracking(span, minute, query, phase, state, page));
    }

    @GetMapping("/news")
    public ApiResponse<LiveAnalysis<PulseNews>> news(@RequestParam int span, @RequestParam int minute) {
        return ApiResponses.success(service.news(span, minute));
    }

    @GetMapping("/history")
    public ApiResponse<LiveAnalysis<PulseHistory>> history(@RequestParam int span, @RequestParam int minute,
                                                          @RequestParam(defaultValue = "false") boolean sameSide) {
        return ApiResponses.success(service.history(span, minute, sameSide));
    }

    @GetMapping("/{code}")
    public ApiResponse<LivePanel.Trace> trace(@PathVariable String code) {
        return ApiResponses.success(service.trace(code));
    }
}
