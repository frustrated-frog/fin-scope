package com.finscope.web.controller;

import com.finscope.common.api.ApiResponse;
import com.finscope.web.response.ApiResponses;
import com.finscope.common.exception.BusinessException;
import com.finscope.common.exception.ErrorCode;
import com.finscope.domain.factorresearch.ResearchFactorDefinition;
import com.finscope.domain.quant.data.QuantDataset;
import com.finscope.service.factorresearch.CapitalFlowFreezeService;
import com.finscope.service.factorresearch.ResearchFactorCatalog;
import com.finscope.web.request.factorresearch.FreezeCapitalFlowRequest;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import com.finscope.domain.factorresearch.FactorDiagnosticReport;
import com.finscope.service.factorresearch.FactorDiagnosticService;
import org.springframework.web.bind.annotation.RequestParam;
import javax.annotation.Resource;
import java.util.List;
import com.finscope.common.exception.BizErrorCode;

@RestController
@RequestMapping("/api/factor-research")
public class FactorResearchController {
    @Resource private ResearchFactorCatalog catalog;
    @Resource private CapitalFlowFreezeService freezeService;
    @Resource private FactorDiagnosticService diagnostics;

    @GetMapping("/diagnostics")
    public ApiResponse<List<FactorDiagnosticReport>> diagnostics(@RequestParam long datasetId) {
        return ApiResponses.success(diagnostics.list(datasetId));
    }

    @PostMapping("/diagnostics/{code}")
    public ApiResponse<FactorDiagnosticReport> evaluate(@PathVariable String code, @RequestParam long datasetId) {
        return ApiResponses.success(diagnostics.evaluate(datasetId, code));
    }

    @PostMapping("/diagnostics/{code}/lesson")
    public ApiResponse<String> dailyLesson(@PathVariable String code, @RequestParam long datasetId, @RequestParam int days) {
        return ApiResponses.success(diagnostics.dailyLesson(datasetId, code, days));
    }

    @PostMapping("/frozen/{id:[a-f0-9]{64}}/lesson")
    public ApiResponse<String> frozenLesson(@PathVariable String id, @RequestParam long job,
                                            @RequestParam int candidate, @RequestParam String horizon) {
        return ApiResponses.success(diagnostics.frozenLesson(id, job, candidate, horizon));
    }


    /**
     * 查询研究因子定义列表。
     *
     * @return 研究因子定义列表。
     */
    @GetMapping("/factors")
    public ApiResponse<List<ResearchFactorDefinition>> factors() {
        return ApiResponses.success(catalog.list());
    }

    /**
     * 查询指定版本的研究因子定义。
     *
     * @param namespace 因子命名空间。
     * @param code 因子编码。
     * @param version 因子版本。
     * @return 指定版本的研究因子定义。
     */
    @GetMapping("/factors/{namespace}/{code}/versions/{version}")
    public ApiResponse<ResearchFactorDefinition> factor(@PathVariable String namespace,
                                           @PathVariable String code,
                                           @PathVariable String version) {
        return ApiResponses.success(catalog.get(namespace, code, version));
    }

    /**
     * 冻结数据集的资金流数据快照。
     *
     * @param datasetId 数据集 ID。
     * @param request 冻结请求，包含起止时间和快照时点，可为空。
     * @return 冻结后的量化数据集。
     */
    @PostMapping("/datasets/{datasetId}/capital-flow-freeze")
    public ResponseEntity<ApiResponse<QuantDataset>> freeze(@PathVariable Long datasetId,
                                               @RequestBody(required = false) FreezeCapitalFlowRequest request) {
        if (request == null) {
            throw new BusinessException(BizErrorCode.FREEZE_REQUEST_REQUIRED);
        }
        request.validate();
        QuantDataset dataset = freezeService.freeze(datasetId, request.getFrom(), request.getTo(),
                request.getAsOfTime());
        return ResponseEntity.ok(ApiResponses.success(dataset));
    }
}
