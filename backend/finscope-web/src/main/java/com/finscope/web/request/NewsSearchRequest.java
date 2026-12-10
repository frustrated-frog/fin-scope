package com.finscope.web.request;

import com.finscope.domain.news.NewsSearchQuery;
import lombok.Data;
import org.springframework.format.annotation.DateTimeFormat;

import java.time.LocalDate;

@Data
public class NewsSearchRequest {
    @DateTimeFormat(iso = DateTimeFormat.ISO.DATE)
    private LocalDate from;
    @DateTimeFormat(iso = DateTimeFormat.ISO.DATE)
    private LocalDate to;
    private String terms;
    private String source;
    private int page;
    private int size = 20;
    private Long asOfSequence;
    private Integer lookbackDays;

    public NewsSearchQuery toQuery() {
        return new NewsSearchQuery(from, to, terms, source, page, size, asOfSequence, lookbackDays);
    }
}
