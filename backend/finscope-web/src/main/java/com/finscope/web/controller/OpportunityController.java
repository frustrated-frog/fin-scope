package com.finscope.web.controller;

import com.finscope.common.api.ApiResponse;
import com.finscope.domain.investmentobservation.OpportunityBoard;
import com.finscope.service.investmentobservation.OpportunityService;
import com.finscope.web.response.ApiResponses;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import javax.annotation.Resource;

@RestController
@RequestMapping("/api/investment-reactions/opportunities")
public class OpportunityController {
    @Resource
    private OpportunityService service;

    @GetMapping
    public ApiResponse<OpportunityBoard> discover(@RequestParam(defaultValue = "7") int days) {
        return ApiResponses.success(service.discover(days));
    }
}
