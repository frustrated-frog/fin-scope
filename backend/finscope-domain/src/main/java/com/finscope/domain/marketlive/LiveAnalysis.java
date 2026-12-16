package com.finscope.domain.marketlive;

/** Identifies the exact snapshot used for an on-demand calculation. */
public record LiveAnalysis<T>(String day, String asOf, String sampledAt, T value) {}
