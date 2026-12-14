package com.finscope.domain.investmentobservation;

import com.finscope.common.enums.investmentobservation.ReactionEventSubtype;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.List;

/** 仅使用历史日线复算，不产生委托。所有收益为百分数，收益差为百分点。 */
public record OpportunityStudy(long id, ReactionEventSubtype subtype, LocalDateTime asOf, LocalDate from,
                               int exit, int costBp, boolean afternoon, boolean isolated, int total, int repeats,
                               int late, int mixed, int pending, int missing, int included, int dates,
                               Integer positiveDates, Double meanFullPp, Double meanNetPct, Double meanIndexPct,
                               Double meanNetPp, Double medianNetPp, List<Day> daily) {
    public record Day(LocalDate entryDate, LocalDate exitDate, int samples, double fullPp, double netPct,
                      double indexPct, double netPp, List<Example> examples) { }

    public record Example(long id, String name, String code, double netPct, double netPp) { }
}
