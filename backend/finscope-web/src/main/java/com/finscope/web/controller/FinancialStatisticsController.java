package com.finscope.web.controller;

import com.fasterxml.jackson.databind.JsonNode;
import com.finscope.common.api.ApiResponse;
import com.finscope.domain.quant.statistics.FinancialPanelInput;
import com.finscope.domain.quant.statistics.AssetPricingInput;
import com.finscope.domain.quant.statistics.FinancialStatisticsInput;
import com.finscope.domain.quant.statistics.PortfolioAllocationInput;
import com.finscope.service.quant.statistics.PortfolioAllocationService;
import com.finscope.service.quant.statistics.FinancialStatisticsService;
import com.finscope.service.quant.statistics.FinancialResearchTeachingService;
import org.springframework.web.bind.annotation.PathVariable;
import com.finscope.web.response.ApiResponses;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

import javax.annotation.Resource;

@RestController
public class FinancialStatisticsController {
    @Resource
    private FinancialStatisticsService statistics;

    @Resource
    private PortfolioAllocationService allocation;

    @PostMapping("/api/quant/portfolio-allocation")
    public ApiResponse<JsonNode> allocate(@RequestBody PortfolioAllocationInput input) {
        return ApiResponses.success(allocation.analyze(input));
    }

    @PostMapping("/api/quant/asset-pricing")
    public ApiResponse<JsonNode> price(@RequestBody AssetPricingInput input) {
        return ApiResponses.success(statistics.price(input));
    }

    @PostMapping("/api/quant/financial-research")
    public ApiResponse<JsonNode> research(@RequestBody FinancialPanelInput input) {
        return ApiResponses.success(statistics.research(input));
    }

    @Resource
    private FinancialResearchTeachingService teaching;

    @PostMapping("/api/quant/financial-research/{id}/explanations/{view}")
    public ApiResponse<JsonNode> explain(@PathVariable String id, @PathVariable String view) {
        return ApiResponses.success(teaching.explain(id, view));
    }

    @PostMapping("/api/quant/financial-statistics")
    public ApiResponse<JsonNode> analyze(@RequestBody FinancialStatisticsInput input) {
        return ApiResponses.success(statistics.analyze(input));
    }
}
