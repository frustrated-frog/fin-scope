package com.finscope.web.controller;

import com.fasterxml.jackson.databind.JsonNode;
import com.finscope.common.api.ApiResponse;
import com.finscope.service.quant.paper.StrategyBasketService;
import com.finscope.web.response.ApiResponses;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import javax.annotation.Resource;

@RestController
@RequestMapping("/api/quant/strategy-baskets")
public class StrategyBasketController {
    @Resource
    private StrategyBasketService baskets;

    @GetMapping
    public ApiResponse<JsonNode> catalog() {
        return ApiResponses.success(baskets.catalog());
    }

    @PostMapping("/observe")
    public ApiResponse<JsonNode> observe(@RequestBody JsonNode input) {
        return ApiResponses.success(baskets.observe(input));
    }

    @PostMapping("/save")
    public ApiResponse<JsonNode> save(@RequestBody JsonNode input) {
        return ApiResponses.success(baskets.save(input));
    }

    @PostMapping("/lesson")
    public ApiResponse<JsonNode> lesson(@RequestBody JsonNode input, @RequestParam String window) {
        return ApiResponses.success(baskets.explain(input, window));
    }
}
