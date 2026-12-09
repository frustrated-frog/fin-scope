package com.finscope.service.news;

import com.finscope.common.exception.BusinessException;
import com.finscope.dao.news.NewsReportRepository;
import com.finscope.domain.news.NewsReport;
import com.finscope.domain.news.NewsSearchPage;
import com.finscope.domain.news.NewsSearchQuery;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Clock;
import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.List;
import java.util.Optional;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class NewsSearchServiceTest {
    private final NewsReportRepository reports = mock(NewsReportRepository.class);
    private final NewsSearchService service = new NewsSearchService();

    NewsSearchServiceTest() {
        ReflectionTestUtils.setField(service, "reports", reports);
        ReflectionTestUtils.setField(service, "clock",
                Clock.fixed(Instant.parse("2026-12-09T16:10:00Z"), ZoneId.of("Asia/Shanghai")));
    }

    @Test
    void todayUsesShanghaiMidnightAndReturnsAnExplicitEmptyResult() {
        when(reports.latestSequence()).thenReturn(42L);
        when(reports.search(any(), any(), any(), any())).thenReturn(NewsSearchPage.builder().items(List.of()).build());
        var result = service.searchReports(new NewsSearchQuery(null, null, "楼市, 房企,楼市", null, 0, 12, null, 1));
        assertEquals(LocalDate.parse("2026-12-10"), result.getFrom());
        assertEquals(result.getFrom(), result.getTo());
        assertEquals(42, result.getAsOfSequence());
        assertEquals(0, result.getTotal());
        assertTrue(result.getCoverage().contains("无匹配不代表"));
        verify(reports).search(argThat(query -> query.getAsOfSequence() == 42),
                eq(LocalDateTime.parse("2026-12-10T00:00:00")), eq(LocalDateTime.parse("2026-12-10T00:10:00")),
                eq(List.of("楼市", "房企")));
    }

    @Test
    void rejectsUnanchoredPagesAndFutureDatesBeforeReadingStorage() {
        assertThrows(BusinessException.class,
                () -> service.searchReports(new NewsSearchQuery(null, null, null, null, 1, 12, null, null)));
        assertThrows(BusinessException.class, () -> service.searchReports(new NewsSearchQuery(
                null, LocalDate.parse("2026-12-11"), null, null, 0, 12, null, null)));
        verifyNoInteractions(reports);
    }

    @Test
    void detailKeepsSourceLinksAndMarksBoundedContent() {
        var report = new NewsReport();
        report.setId("CLS:1");
        report.setContent("正文".repeat(6001));
        report.setUrl("https://example.test/original");
        report.setSourceName("财联社");
        when(reports.find("CLS:1")).thenReturn(Optional.of(report));
        when(reports.related("CLS:1", 9)).thenReturn(List.of());
        when(reports.versions("CLS:1", 5)).thenReturn(List.of());
        var evidence = service.readEvidence("CLS:1");
        assertEquals("https://example.test/original", evidence.getReport().getUrl());
        assertEquals(12000, evidence.getContent().length());
        assertTrue(evidence.isContentTruncated());
        verify(reports, never()).markRead(anyString(), anyInt());
    }
}
