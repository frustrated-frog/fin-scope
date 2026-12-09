package com.finscope.domain.news;

import lombok.Builder;
import lombok.Data;

import java.time.LocalDate;
import java.time.LocalDateTime;

@Data
@Builder
public class NewsSearchHit {
    private String id;
    private String newsReportId;
    private String title;
    private String excerpt;
    private String sourceName;
    private String url;
    private LocalDateTime publishedAt;
    private LocalDate occurredDate;
    private Integer version;
    private Integer mergedReportCount;
}
