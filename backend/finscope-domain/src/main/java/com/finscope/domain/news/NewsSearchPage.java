package com.finscope.domain.news;

import lombok.Builder;
import lombok.Data;

import java.time.LocalDate;
import java.util.List;

@Data
@Builder
public class NewsSearchPage {
    private List<NewsSearchHit> items;
    private long total;
    private int page;
    private int size;
    private long asOfSequence;
    private LocalDate from;
    private LocalDate to;
    private String coverage;
}
