package com.finscope.domain.globalmarket;

import java.util.Collections;
import java.util.SortedMap;

/** 带来源时间的报价和按交易日记录的收盘价、日 K 线。 */
public record GlobalMarketSeries(String symbol, String source, String marketStatus, String asOf, double price,
                                double reference, SortedMap<String, Double> closes,
                                SortedMap<String, GlobalMarketCandle> candles) {
    public GlobalMarketSeries {
        if (candles == null) {
            candles = Collections.emptySortedMap();
        }
    }
}
