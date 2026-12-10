package com.finscope.domain.news;

import lombok.Builder;
import lombok.Data;

import java.util.List;

@Data
@Builder
public class NewsEvidence {
    private NewsSearchHit report;
    private String content;
    private boolean contentTruncated;
    private List<NewsSearchHit> relatedReports;
    private boolean moreRelatedReports;
    private List<NewsReportVersion> versions;
    private boolean moreVersions;
}
