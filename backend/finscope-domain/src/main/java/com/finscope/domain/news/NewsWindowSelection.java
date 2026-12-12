package com.finscope.domain.news;

import com.finscope.common.enums.news.NewsAiRelation;
import com.finscope.common.enums.news.NewsWindowChannel;

import java.time.Duration;
import java.time.LocalDateTime;
import java.util.*;
import java.util.stream.Collectors;

/** 在分页前完成当前正文版本的事件归并、保守的同标题归并和两个视角的排序。 */
public final class NewsWindowSelection {
    private static final int MIN_HEADLINE_LENGTH = 16;
    private static final Duration MAX_SPAN = Duration.ofHours(2);
    private static final int SIDE_LIMIT = 8;
    private static final Set<NewsAiRelation> DISTINCT = EnumSet.of(
            NewsAiRelation.CONFLICT, NewsAiRelation.PROGRESS, NewsAiRelation.RELATED);

    private NewsWindowSelection() {
    }

    public static boolean accepts(NewsWindowCandidate item, NewsWindowChannel channel) {
        return channel == NewsWindowChannel.ALL || item.isAnnouncement() == (channel == NewsWindowChannel.ANNOUNCEMENTS);
    }

    public static List<NewsWindowGroup> groups(List<NewsWindowCandidate> items, boolean merge) {
        if (!merge) {
            return items.stream().map(item -> new NewsWindowGroup(item, List.of(item), false)).toList();
        }
        var byEvent = items.stream().collect(Collectors.groupingBy(NewsWindowCandidate::groupKey));
        List<NewsWindowGroup> result = new ArrayList<>();
        Map<String, List<NewsWindowGroup>> headlines = new HashMap<>();
        for (var members : byEvent.values()) {
            var group = NewsWindowGroup.of(members);
            String title = group.lead().title().strip();
            if (title.length() >= MIN_HEADLINE_LENGTH && members.stream().allMatch(item ->
                    !item.isAnnouncement() && item.publishedAt() != null && !DISTINCT.contains(item.relation())
                            && title.equals(item.title().strip()))) {
                headlines.computeIfAbsent(title, key -> new ArrayList<>()).add(group);
            } else {
                result.add(group);
            }
        }
        for (var matches : headlines.values()) {
            if (matches.size() == 1) {
                result.add(matches.getFirst());
                continue;
            }
            var rows = matches.stream().flatMap(group -> group.members().stream()).sorted(NewsWindowGroup.BY_TIME).toList();
            var first = rows.getFirst();
            if (Duration.between(first.time(), rows.getLast().time()).compareTo(MAX_SPAN) <= 0
                    && rows.stream().anyMatch(row -> !row.source().equals(first.source()))) {
                result.add(new NewsWindowGroup(first, rows, true));
            } else {
                result.addAll(matches);
            }
        }
        return result;
    }

    public static List<NewsWindowGroup> select(List<NewsWindowGroup> groups, NewsWindowQuery query,
                                               LocalDateTime until, boolean sidebar) {
        boolean priority = sidebar != query.isPriorityOrder();
        Comparator<NewsWindowGroup> byTime = Comparator.comparing(NewsWindowGroup::lead, NewsWindowGroup.BY_TIME);
        Comparator<NewsWindowGroup> order = priority
                ? Comparator.<NewsWindowGroup>comparingInt(group -> group.priority(until))
                    .thenComparing(group -> group.lead().meaningfulAt()).thenComparing(byTime)
                : byTime;
        return groups.stream().sorted(order.reversed())
                .skip(sidebar ? 0 : (long) query.getPage() * query.getSize())
                .limit(sidebar ? SIDE_LIMIT : query.getSize()).toList();
    }
}
