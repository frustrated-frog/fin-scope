package com.finscope.domain.quant.statistics;

import java.time.LocalDate;

public record AssetPricingInput(LocalDate start, LocalDate end, String asset, Long account,
                               double annualRiskFree, int window, String universe,
                               String market, LocalDate poolDay, String benchmark) {
}
