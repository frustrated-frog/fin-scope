package com.finscope.service.news;

import com.finscope.common.exception.BusinessException;
import com.finscope.common.exception.ErrorCode;
import com.finscope.common.exception.ResourceNotFoundException;
import com.finscope.dao.majorevent.MajorEventRepository;
import com.finscope.dao.news.NewsReportRepository;
import com.finscope.domain.news.NewsEvidence;
import com.finscope.domain.news.NewsReport;
import com.finscope.domain.news.NewsReportVersion;
import com.finscope.domain.news.NewsSearchHit;
import com.finscope.domain.news.NewsSearchPage;
import com.finscope.domain.news.NewsSearchQuery;
import com.finscope.domain.news.NewsWindowQuery;
import org.springframework.stereotype.Service;

import javax.annotation.Resource;
import java.time.Clock;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.LocalTime;
import java.time.ZoneId;
import java.time.temporal.ChronoUnit;
import java.util.Arrays;
import java.util.List;

/** Search local evidence without polling providers, generating interpretations or marking news as read. */
@Service
public class NewsSearchService {
    private static final int MAX_DETAIL_CHARS = 12000;
    private static final int RELATED_LIMIT = 8;
    private static final int VERSION_LIMIT = 4;
    @Resource
    private NewsReportRepository reports;
    @Resource
    private MajorEventRepository majorEvents;
    private Clock clock = Clock.system(ZoneId.of("Asia/Shanghai"));

    public NewsSearchPage searchReports(NewsSearchQuery query) {
        LocalDateTime now = LocalDateTime.now(clock);
        SearchFilters filters = filters(query, now.toLocalDate());
        long sequence = query.getAsOfSequence() == null ? reports.latestSequence() : query.getAsOfSequence();
        NewsWindowQuery criteria = new NewsWindowQuery();
        criteria.setAsOfSequence(sequence);
        criteria.setPage(query.getPage());
        criteria.setSize(query.getSize());
        if (!filters.source().isEmpty()) {
            criteria.setSource(filters.source());
        }
        LocalDateTime end = filters.to().atTime(LocalTime.MAX);
        NewsSearchPage page = reports.search(criteria, filters.from().atStartOfDay(),
                end.isAfter(now) ? now : end, filters.terms());
        return describe(page, query, filters, sequence,
                "已入库且仍保留的 FinScope 报道。普通报道通常保留 7 天，已引用的报道可长期保留。"
                        + "同一事件按已有聚合关系展示。无匹配不代表外部没有报道。");
    }

    public NewsSearchPage searchMajorEvents(NewsSearchQuery query) {
        SearchFilters filters = filters(query, LocalDate.now(clock));
        long sequence = query.getAsOfSequence() == null ? majorEvents.latestId() : query.getAsOfSequence();
        NewsSearchPage page = majorEvents.search(filters.from(), filters.to(), filters.terms(), filters.source(),
                sequence, query.getPage(), query.getSize());
        return describe(page, query, filters, sequence, "FinScope 大事记已归档记录，按事件发生日期检索，覆盖取决于归档内容。");
    }

    public NewsEvidence readEvidence(String id) {
        if (id.isBlank() || id.length() > 96) {
            throw invalid("新闻标识无效");
        }
        var report = reports.find(id)
                .orElseThrow(() -> new ResourceNotFoundException("新闻不存在或已超过保留期限"));
        var related = reports.related(id, RELATED_LIMIT + 1);
        var versions = reports.versions(id, VERSION_LIMIT + 1);
        String content = report.getContent();
        return NewsEvidence.builder().report(hit(report)).content(excerpt(content, MAX_DETAIL_CHARS))
                .contentTruncated(content != null && content.length() > MAX_DETAIL_CHARS)
                .relatedReports(related.stream().limit(RELATED_LIMIT).map(this::hit).toList())
                .moreRelatedReports(related.size() > RELATED_LIMIT)
                .versions(versions.stream().limit(VERSION_LIMIT).map(version -> {
                    var snapshot = new NewsReportVersion();
                    snapshot.setReportId(version.getReportId());
                    snapshot.setVersion(version.getVersion());
                    snapshot.setTitle(version.getTitle());
                    snapshot.setContent(excerpt(version.getContent(), 500));
                    snapshot.setDetectedAt(version.getDetectedAt());
                    return snapshot;
                }).toList()).moreVersions(versions.size() > VERSION_LIMIT).build();
    }

    private NewsSearchHit hit(NewsReport report) {
        return NewsSearchHit.builder().id(report.getId()).newsReportId(report.getId()).title(report.getTitle())
                .url(report.getUrl()).sourceName(report.getSourceName()).publishedAt(report.getPublishedAt())
                .version(report.getContentVersion()).excerpt(excerpt(report.getContent(), 500)).build();
    }

    private String excerpt(String text, int limit) {
        if (text == null || text.length() <= limit) {
            return text;
        }
        int end = Character.isHighSurrogate(text.charAt(limit - 1)) ? limit - 1 : limit;
        return text.substring(0, end);
    }

    private SearchFilters filters(NewsSearchQuery query, LocalDate today) {
        LocalDate to = query.getTo() == null ? today : query.getTo();
        if (to.getYear() < 1 || to.isAfter(today)) {
            throw invalid("结束日期必须在今天及以前");
        }
        Integer lookbackDays = query.getLookbackDays();
        if (lookbackDays != null && (lookbackDays < 1 || lookbackDays > 366 || query.getFrom() != null)) {
            throw invalid("回看天数须在 1 至 366 天内，且不能和起始日期同时指定");
        }
        int days = lookbackDays == null ? 7 : lookbackDays;
        LocalDate from = query.getFrom() == null ? to.minusDays(days - 1L) : query.getFrom();
        if (from.getYear() < 1 || from.isAfter(to) || ChronoUnit.DAYS.between(from, to) >= 366) {
            throw invalid("查询区间必须在今天及以前，且最多 366 天");
        }
        if (query.getPage() < 0 || query.getPage() > 1000 || query.getSize() < 1 || query.getSize() > 30
                || (query.getAsOfSequence() != null && query.getAsOfSequence() < 0)
                || (query.getPage() > 0 && (query.getAsOfSequence() == null
                    || query.getFrom() == null || query.getTo() == null))) {
            throw invalid("每页最多 30 条，后续页须传入首屏的起止日期和 asOfSequence");
        }
        String rawTerms = query.getTerms() == null ? "" : query.getTerms().strip();
        String source = query.getSource() == null ? "" : query.getSource().strip();
        if (rawTerms.length() > 300 || source.length() > 60) {
            throw invalid("检索词或来源名称过长");
        }
        List<String> terms = Arrays.stream(rawTerms.split("[,，]"))
                .map(String::strip).filter(term -> !term.isEmpty()).distinct().toList();
        if (terms.size() > 8 || terms.stream().anyMatch(term -> term.length() > 36)) {
            throw invalid("最多 8 个检索词，每个词最多 36 个字符");
        }
        return new SearchFilters(from, to, terms, source);
    }

    private NewsSearchPage describe(NewsSearchPage page, NewsSearchQuery query, SearchFilters filters,
                                    long sequence, String coverage) {
        page.setFrom(filters.from());
        page.setTo(filters.to());
        page.setAsOfSequence(sequence);
        page.setPage(query.getPage());
        page.setSize(query.getSize());
        page.setCoverage(coverage);
        return page;
    }

    private BusinessException invalid(String message) {
        return new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID, message);
    }

    private record SearchFilters(LocalDate from, LocalDate to, List<String> terms, String source) {
    }
}
