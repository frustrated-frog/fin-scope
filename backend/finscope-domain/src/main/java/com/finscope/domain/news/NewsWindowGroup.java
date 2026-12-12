package com.finscope.domain.news;

import com.finscope.common.enums.news.NewsAiRelation;
import java.time.Duration;
import java.time.LocalDateTime;
import java.util.Comparator;
import java.util.List;

/** 展示归并不改写事件绑定。同标题补充归并只用于去重，不额外奖励传播分。 */
public record NewsWindowGroup(NewsWindowCandidate lead, List<NewsWindowCandidate> members, boolean sameHeadline) {
    private static final int MAX_AGE_PENALTY = 80;
    public static final Comparator<NewsWindowCandidate> BY_TIME = Comparator.comparing(NewsWindowCandidate::time)
            .thenComparingLong(NewsWindowCandidate::sequence);

    static NewsWindowGroup of(List<NewsWindowCandidate> rows) {
        // 有独立内容时优先选最新的非转载稿，只有转载时保留最早一份。
        var lead = rows.stream().filter(item -> item.relation() != NewsAiRelation.DUPLICATE)
                .max(BY_TIME).orElseGet(() -> rows.stream().min(BY_TIME).orElseThrow());
        return new NewsWindowGroup(lead, rows, false);
    }

    public int agePenalty(LocalDateTime until) {
        long age = Math.max(0, Duration.between(lead.meaningfulAt(), until).toMinutes());
        return (int) Math.min(MAX_AGE_PENALTY, age / 30);
    }

    public int priority(LocalDateTime until) {
        return Math.max(0, Math.min(100, lead.baseScore() + lead.bonus()) - agePenalty(until));
    }

    public void describe(NewsReport report, LocalDateTime until) {
        report.setMergedReportCount(members.size());
        report.setEventPriority(priority(until));
        report.setPriorityBase(lead.baseScore());
        report.setAgePenalty(agePenalty(until));
        report.setMeaningfulAt(lead.meaningfulAt());
        report.setCoverageBonus(lead.bonus());
        report.setCoverageSources(lead.sources());
        report.setSameHeadline(sameHeadline);
        if (members.size() > 1) {
            report.setMembers(members.stream().sorted(BY_TIME).map(NewsWindowMember::from).toList());
        }
    }
}
