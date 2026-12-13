package com.finscope.domain.investmentobservation;

import java.time.LocalDate;
import java.util.List;

public record ReactionBoard(long revision, LocalDate date, Totals totals, List<Day> days,
                            List<Row> movers, List<Row> rows, long total, List<Distribution> distributions) {
    public record Totals(long stocks, long tracking, long waiting, long failed, long followed,
                         long dayEvents, long dayStocks, String latestClose) { }

    public record Day(String date, long events) { }

    public record Row(long id, String code, String name, String title, String publishedAt, String subtype,
                      String role, String relation, int linked, boolean followed, boolean failed,
                      boolean ended, int sessions, String firstSession, String lastSession,
                      Double relativePp, Double pp1, Double pp3, Double pp5, Double drawdownPct) { }

    public record Distribution(String subtype, long samples, long events, long positive, Double median,
                               Double lower, Double upper, Double medianDrawdown) { }
}
