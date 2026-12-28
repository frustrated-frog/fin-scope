package com.finscope.domain.quant.discovery;

import com.finscope.common.enums.quant.StockDiscoveryArchiveStatus;
import lombok.Data;

/** First archived observation for a date. It cannot establish completion of any particular attempt. */
@Data
public class StockDiscoveryArchiveSummary {
    private StockDiscoveryArchiveStatus status;
    private String asOfDate;
    private String retrievedAt;
    private String policyVersion;
    private Double budget;
    private Integer quantifiedCount;
    private Integer deepReviewCount;
    private Integer finalCount;
}
