package com.finscope.domain.quant.statistics;

import java.time.LocalDate;

public record FinancialPanelInput(LocalDate start, LocalDate end, LocalDate poolDay, String market,
                                  String benchmark, String feature, int window, String event, int radius,
                                  String universe, String ranking, Integer horizon, String earnings, LocalDate snapshotDay,
                                  String preprocess) {
}
