package com.finscope.domain.globalmarket;

/** 一个已结束交易日的开盘、最高、最低和收盘价。 */
public record GlobalMarketCandle(double open, double high, double low, double close) {
}
