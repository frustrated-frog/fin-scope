package com.finscope.domain.quant.statistics;

import java.time.LocalDate;
import java.util.List;

public record PortfolioAllocationInput(String source, LocalDate asOf, int days, List<Asset> assets, Policy policy) {
    public record Asset(String key, Double current, Double budget) {}

    public record Policy(String method, Double cash, Double cap, Double sectorCap, Double maxTurnover,
                         Double costBps, Double targetReturn, Double riskFree) {}
}
