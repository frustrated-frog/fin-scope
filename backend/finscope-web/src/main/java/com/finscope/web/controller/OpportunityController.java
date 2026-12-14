package com.finscope.web.controller;

import com.finscope.common.api.ApiResponse;
import com.finscope.domain.investmentobservation.OpportunityBoard;
import com.finscope.service.investmentobservation.OpportunityService;
import com.finscope.domain.investmentobservation.OpportunityStudy;
import org.springframework.web.bind.annotation.PathVariable;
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

    @GetMapping("/{id}/study")
    public ApiResponse<OpportunityStudy> study(@PathVariable long id, @RequestParam(defaultValue = "5") int exit,
            @RequestParam(defaultValue = "20") int costBp, @RequestParam(defaultValue = "false") boolean afternoon,
            @RequestParam(defaultValue = "false") boolean isolated) {
        return ApiResponses.success(service.study(id, exit, costBp, afternoon, isolated));
    }

    @GetMapping
    public ApiResponse<OpportunityBoard> discover(@RequestParam(defaultValue = "7") int days) {
        return ApiResponses.success(service.discover(days));
    }
}
