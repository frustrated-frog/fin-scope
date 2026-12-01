package com.finscope.domain.quant.statistics;

import java.time.LocalDate;
import java.util.List;

public record PortfolioAllocationInput(String source, LocalDate asOf, int days, List<Asset> assets, Policy policy, Forecast forecast) {
    public PortfolioAllocationInput(String source, LocalDate asOf, int days, List<Asset> assets, Policy policy) {
        this(source, asOf, days, assets, policy, null);
    }

    public record Forecast(String model, String prior, Integer horizon, Double aversion,
                           Double uncertainty, List<View> views) {}

    public record View(String asset, String relativeTo, Double periodReturn, Double confidence) {}

    public record Asset(String key, Double current, Double budget) {}

    public record Policy(String method, Double cash, Double cap, Double sectorCap, Double maxTurnover,
                         Double costBps, Double targetReturn, Double riskFree) {}
}
