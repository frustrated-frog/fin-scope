package com.finscope.web.controller;

import com.fasterxml.jackson.databind.JsonNode;
import com.finscope.common.api.ApiResponse;
import com.finscope.domain.discoveries.DiscoveryRadar;
import com.finscope.domain.discoveries.DiscoveryStudy;
import com.finscope.domain.discoveries.Transmission;
import com.finscope.service.discoveries.DiscoveryStudyService;
import org.springframework.web.bind.annotation.PathVariable;
import com.finscope.domain.discoveries.DiscoveryTape;
import com.finscope.domain.discoveries.DiscoveryTopic;
import com.finscope.domain.discoveries.IndustryHistory;
import com.finscope.service.discoveries.DiscoveryService;
import com.finscope.web.response.ApiResponses;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import javax.annotation.Resource;

@RestController
@RequestMapping("/api/discoveries")
public class DiscoveryController {
    @Resource
    private DiscoveryService service;

    @Resource
    private DiscoveryStudyService studies;

    @GetMapping("/reviews")
    public ApiResponse<DiscoveryStudy> reviews() {
        return ApiResponses.success(studies.index());
    }

    @GetMapping("/reviews/{id}")
    public ApiResponse<DiscoveryStudy.Review> review(@PathVariable("id") long id) {
        return ApiResponses.success(studies.review(id));
    }

    @GetMapping("/transmission")
    public ApiResponse<Transmission> transmission() {
        return ApiResponses.success(studies.routes());
    }

    @GetMapping("/radar")
    public ApiResponse<DiscoveryRadar> radar() {
        return ApiResponses.success(service.radar());
    }

    @GetMapping("/indicators")
    public ApiResponse<IndustryHistory.Panel> indicators() {
        return ApiResponses.success(service.indicators());
    }

    @GetMapping("/tape")
    public ApiResponse<DiscoveryTape> tape() {
        return ApiResponses.success(service.tape());
    }

    @GetMapping("/topics")
    public ApiResponse<DiscoveryTopic.Digest> topics() {
        return ApiResponses.success(service.digest());
    }

    @GetMapping("/industries")
    public ApiResponse<JsonNode> industries() {
        return ApiResponses.success(service.industries());
    }
}
