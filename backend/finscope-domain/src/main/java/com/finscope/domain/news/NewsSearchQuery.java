package com.finscope.domain.news;

import lombok.AllArgsConstructor;
import lombok.Data;

import java.time.LocalDate;

/** Filters for searching persisted news or journal records. Dates are inclusive Shanghai dates. */
@Data
@AllArgsConstructor
public class NewsSearchQuery {
    private LocalDate from;
    private LocalDate to;
    private String terms;
    private String source;
    private int page;
    private int size;
    private Long asOfSequence;
    private Integer lookbackDays;
}
