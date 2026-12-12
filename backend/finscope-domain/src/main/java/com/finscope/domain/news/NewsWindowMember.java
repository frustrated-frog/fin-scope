package com.finscope.domain.news;

import com.finscope.common.enums.news.NewsAiRelation;
import java.time.LocalDateTime;

/** 合并项的原始报道入口，按当前查询范围返回。 */
public record NewsWindowMember(String id, String title, String sourceName, LocalDateTime publishedAt,
                               LocalDateTime firstSeenAt, NewsAiRelation relation, int contentVersion) {
    static NewsWindowMember from(NewsWindowCandidate item) {
        return new NewsWindowMember(item.id(), item.title(), item.source(), item.publishedAt(),
                item.firstSeenAt(), item.relation(), item.version());
    }
}
