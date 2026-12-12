package com.finscope.domain.marketpulse;

import lombok.Data;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.LinkedHashMap;
import java.util.Map;

/** 同日收盘后已发布的行业净流入，金额单位为元。 */
@Data
public class IndustryFlowSnapshot {
    private LocalDate businessDate;
    private LocalDateTime calculatedAt;
    private Map<String, Double> netInflow = new LinkedHashMap<>();
}
