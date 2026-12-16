package com.finscope.domain.marketlive;

import java.util.Arrays;

import static com.finscope.domain.marketlive.MinuteLine.*;

/** One instrument, trading slots only. Price 0 = absent, NaN = unknown turnover. */
public record MinuteSample(double previous, double[] prices, double[] amounts) {
    public static final int SLOTS = CLOSE - OPEN - (RESUME - BREAK) + 1;

    public static int slot(int minute) {
        return minute - OPEN - (minute > BREAK ? RESUME - BREAK : 0);
    }

    public static MinuteSample from(MinuteLine line) {
        var prices = new double[SLOTS];
        var amounts = new double[SLOTS];
        Arrays.fill(amounts, Double.NaN);
        line.bars().forEach((minute, bar) -> {
            int i = slot(minute);
            prices[i] = bar.price();
            if (bar.amount() != null) {
                amounts[i] = bar.amount();
            }
        });
        return new MinuteSample(line.previous(), prices, amounts);
    }
}
