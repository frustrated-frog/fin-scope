package com.finscope.domain.news;

import com.finscope.common.enums.news.NewsWindowChannel;
import lombok.Data;

/** 单用户工作台共享筛选契约；关键词按字面子串匹配。 */
@Data
public class NewsWindowQuery {
    private String query = "";
    private String exclude = "";
    private String source = "ALL";
    private String category = "ALL";
    private String kind = "ALL";
    private NewsWindowChannel channel = NewsWindowChannel.ALL;
    private boolean includeHighlights;
    private boolean unreadOnly;
    private boolean priorityOrder;
    private boolean groupEvents = true;
    private int hours = 36;
    private int page = 0;
    private int size = 50;
    private long asOfSequence;
    private String asOfTime;
}
