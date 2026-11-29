package com.finscope.web.controller;

import com.fasterxml.jackson.databind.JsonNode;
import com.finscope.common.api.ApiResponse;
import com.finscope.common.enums.quant.CapitalTimingMethod;
import com.finscope.service.quant.paper.CapitalStudyService;
import com.finscope.web.response.ApiResponses;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import javax.annotation.Resource;

@RestController
@RequestMapping("/api/quant/capital-studies")
public class CapitalStudyController {
    @Resource
    private CapitalStudyService studies;

    @GetMapping
    public ApiResponse<JsonNode> catalog() {
        return ApiResponses.success(studies.catalog());
    }

    @GetMapping("/market")
    public ApiResponse<JsonNode> market() {
        return ApiResponses.success(studies.market());
    }

    @GetMapping("/{id}")
    public ApiResponse<JsonNode> read(@PathVariable long id) {
        return ApiResponses.success(studies.read(id));
    }

    @PostMapping("/source/{version}")
    public ApiResponse<JsonNode> run(@PathVariable long version, @RequestParam CapitalTimingMethod method) {
        return ApiResponses.success(studies.run(version, method));
    }

    @PostMapping("/{id}/accounts")
    public ApiResponse<JsonNode> deploy(@PathVariable long id) {
        return ApiResponses.success(studies.deploy(id));
    }
}
