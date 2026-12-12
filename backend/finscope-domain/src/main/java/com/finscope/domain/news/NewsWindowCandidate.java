package com.finscope.domain.news;

import com.finscope.common.enums.news.NewsAiRelation;
import java.time.LocalDateTime;

import static com.finscope.common.constant.ContentConstants.PROVIDER_EASTMONEY_ANNOUNCEMENT;

/** 仅用于窗口归并和排序，不提前读取全窗口的正文。 */
public record NewsWindowCandidate(String id, String title, String source, String provider, String category,
                                  LocalDateTime publishedAt, LocalDateTime firstSeenAt, long sequence,
                                  String eventKey, NewsAiRelation relation, int version, int baseScore,
                                  int sources, int bonus, LocalDateTime meaningfulAt) {
    public boolean isAnnouncement() {
        return PROVIDER_EASTMONEY_ANNOUNCEMENT.equals(provider);
    }

    public LocalDateTime time() {
        return publishedAt == null ? firstSeenAt : publishedAt;
    }

    public String groupKey() {
        return eventKey == null ? "report:" + id : "event:" + eventKey;
    }
}
