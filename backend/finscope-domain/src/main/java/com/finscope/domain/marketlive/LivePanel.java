package com.finscope.domain.marketlive;

import java.util.List;

/** Percentage returns, percentage-point differences and amounts in yuan. */
public record LivePanel(String day, String target, String asOf, String sampledAt, String session,
                        int span, int ranked, List<Source> sources, List<Row> rows, List<Signal> signals,
                        List<String> warnings) {
    public record Source(String name, int expected, int ready, String oldest, String newest,
                         List<String> missing) {}

    public record Row(String code, String name, double price, double daily, List<Double> moves, Double amount,
                      Double multiple, Integer before, Integer rank, Double upBefore, Double upNow,
                      String phase, String counterpart, Double excess) {}

    public record Signal(String time, String code, String name, String phase, String counterpart, double move,
                         Double multiple, Integer before, Integer rank, Double upBefore, Double upNow, double strength,
                         List<String> related) {}

    public record Trace(String day, String code, double previous, List<String> times,
                        List<Double> prices, List<Double> amounts) {}

    public record Breadth(int up, int down, double daily, int second) {
        public double percent() {
            return 100.0 * up / (up + down);
        }
    }
}
