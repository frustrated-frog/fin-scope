package com.finscope.domain.marketlive;

import java.time.LocalDate;
import java.time.LocalTime;
import java.util.NavigableMap;

/** Wall-clock minutes since midnight in Shanghai. No padding across gaps. */
public record MinuteLine(String code, String name, LocalDate day, double previous, NavigableMap<Integer, Bar> bars) {
    public static final int OPEN = 570;
    public static final int BREAK = 690;
    public static final int RESUME = 780;
    public static final int CLOSE = 900;

    public record Bar(double price, Double amount) {}

    public static boolean tradingMinute(int minute) {
        return minute >= OPEN && minute <= BREAK || minute > RESUME && minute <= CLOSE;
    }

    public static String time(int minute) {
        return LocalTime.of(minute / 60, minute % 60).toString();
    }

    public boolean industry() {
        return code.startsWith("bk_");
    }

    public boolean index() {
        return !industry() && !code.startsWith("hs_");
    }
}
