package com.finscope.domain.globalmarket;

/** 已结束交易日的开高低收。成交量按股或币计，港股指数成交额按港元计，缺失值为 null。 */
public record GlobalMarketCandle(double open, double high, double low, double close, Double volume, Double turnover) {
}
