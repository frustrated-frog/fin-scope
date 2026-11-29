package com.finscope.domain.factorresearch;

import com.finscope.domain.quant.factor.FactorAnalysis;

public record FactorDiagnosticReport(String namespace, String version, String recordedAt, FactorAnalysis analysis) {}
