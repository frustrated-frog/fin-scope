package com.finscope.service.marketlive;

import com.finscope.domain.marketlive.MinuteLine;
import com.finscope.domain.marketlive.PulseHeadline;
import org.junit.jupiter.api.Test;

import java.time.LocalDate;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

import static org.junit.jupiter.api.Assertions.*;

class HeadlineMatcherTest {
    private final LocalDate day = LocalDate.of(2026, 12, 16);
    private final HeadlineMatcher matcher = new HeadlineMatcher(Map.of(
            "bk_chip", line("bk_chip", "半导体"), "bk_light", line("bk_light", "通信设备"),
            "bk_parts", line("bk_parts", "元件"),
            "bk_bank", line("bk_bank", "银行"), "hs_600001", line("hs_600001", "示例科技")));

    private MinuteLine line(String code, String name) {
        return new MinuteLine(code, name, day, 100, new TreeMap<>());
    }

    private PulseHeadline headline(String title, int minute, boolean announcement) {
        var seen = day.atStartOfDay().plusMinutes(minute);
        return new PulseHeadline(title, "来源", title, null, announcement, seen.minusMinutes(8), seen, seen);
    }

    @Test
    void deduplicatesByFirstVisibleTitleAndSeparatesExplicitTopicsFromPriceReports() {
        var news = List.of(headline("半导体板块走强", 640, false), headline("半导体 板块走强", 620, false),
                headline("光芯片新订单", 610, false), headline("银行账户被冻结", 600, false));
        assertEquals(1, matcher.match(news, day, 619).size());
        var result = matcher.match(news, day, 650);
        assertEquals(2, result.size());
        assertEquals(620, result.getFirst().anchor());
        assertEquals("行情报道", result.getFirst().kind());
        assertEquals(2, result.getLast().mentions().size());
    }

    @Test
    void distinguishesProjectedProductPricesFromReportedTradesAndChecksSectorContext() {
        var news = List.of(headline("通用DRAM内存价格将在2028年转跌12%", 580, false),
                headline("芯片涨价预期升温，芯片ETF盘中涨超2%", 600, false),
                headline("电子元件生产线投产", 605, false), headline("元件板块短线拉升", 610, false));
        var matches = matcher.match(news, day, 650);
        assertEquals(3, matches.size());
        assertEquals("bk_parts", matches.getFirst().mentions().getFirst().code());
        assertEquals("行情报道", matches.get(1).kind());
        assertEquals("产业及公司", matches.getLast().kind());
    }

    @Test
    void clipsTheCachedBookAtReplaysAndDoesNotReuseTheClosingMinuteForLateArrivals() {
        var close = day.atTime(15, 0, 55);
        var noon = day.atTime(11, 30, 5);
        var book = matcher.index(List.of(headline("光模块", 600, false),
                new PulseHeadline("1", "甲", "芯片项目", null, false, null, noon, noon),
                new PulseHeadline("2", "乙", "芯片涨价", null, false, null, close, close)), day, 900, false);
        assertEquals(1, book.through(690).size());
        assertEquals(1, book.counts()[690]);
        assertEquals(781, book.through(781).getFirst().anchor());
        assertEquals(2, book.counts()[900]);
        assertEquals(2, book.matches().size());
    }

    @Test
    void anchorsBreaksAtResumptionAndDoesNotAttachGenericIndustryAnnouncements() {
        var news = List.of(headline("银行板块回落", 720, false), headline("芯片公司股东会决议", 560, true),
                headline("示例科技：半导体项目公告", 550, true));
        var early = matcher.match(news, day, 690);
        assertEquals(1, early.size());
        assertEquals(570, early.getFirst().anchor());
        assertEquals(1, early.getFirst().mentions().size());
        assertEquals(781, matcher.match(news, day, 781).getFirst().anchor());
    }
}
