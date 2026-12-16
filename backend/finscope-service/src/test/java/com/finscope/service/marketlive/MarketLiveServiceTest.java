package com.finscope.service.marketlive;

import com.finscope.common.exception.ResourceNotFoundException;
import com.finscope.dao.discoveries.DiscoveryRepository;
import com.finscope.dao.instrument.WatchlistRepository;
import com.finscope.dao.marketlive.LiveObservationRepository;
import com.finscope.dao.marketlive.PulseNewsRepository;
import com.finscope.domain.discoveries.DiscoveryTape.IndustryDay;
import com.finscope.domain.instrument.SectorCategory;
import com.finscope.domain.instrument.SectorMarketEntry;
import com.finscope.domain.instrument.SectorMarketSnapshot;
import com.finscope.domain.marketdata.MarketDataQualityStatus;
import com.finscope.domain.marketlive.MinuteLine;
import com.finscope.rpc.marketintel.ProviderContractException;
import com.finscope.rpc.marketlive.MarketMinuteClient;
import com.finscope.rpc.quote.PythonTradingCalendarClient;
import com.finscope.service.cache.ViewRevisionService;
import com.finscope.service.marketdata.MarketDataGateway;
import com.finscope.service.marketdata.SectorCatalogGatewayResult;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.context.annotation.Bean;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.junit.jupiter.SpringJUnitConfig;

import javax.annotation.Resource;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;
import java.util.stream.IntStream;
import java.util.TreeMap;
import java.util.concurrent.Executor;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_EACH_TEST_METHOD)
@SpringJUnitConfig({MarketLiveService.class, LiveFeed.class, MarketLiveServiceTest.Workers.class})
class MarketLiveServiceTest {
    static class Workers {
        @Bean({"marketLiveExecutor", "quoteTaskExecutor"})
        Executor direct() {
            return Runnable::run;
        }
    }

    @Resource
    private MarketLiveService service;
    @MockBean
    private MarketDataGateway gateway;
    @MockBean
    private MarketMinuteClient client;
    @MockBean
    private DiscoveryRepository catalog;
    @MockBean
    private WatchlistRepository watchlist;
    @MockBean
    private LiveObservationRepository archive;
    @MockBean
    private PulseNewsRepository headlines;
    @MockBean
    private PythonTradingCalendarClient calendar;
    @MockBean
    private ViewRevisionService revisions;

    @Test
    void replaysOnlyVerifiedPastMinutesWhileCalendarIsDownAndRecoversWithoutArchiving() {
        var day = LocalDate.of(2026, 12, 16);
        var now = day.atTime(10, 0);
        var bars = new TreeMap<Integer, MinuteLine.Bar>();
        bars.put(600, new MinuteLine.Bar(1234, 0d));
        var line = new MinuteLine("sh000300", "沪深300", day, 1230, bars);
        when(calendar.previousSession(day.plusDays(1)))
                .thenThrow(new ProviderContractException("UPSTREAM_UNAVAILABLE", "offline", true))
                .thenThrow(new ProviderContractException("UPSTREAM_UNAVAILABLE", "offline", true))
                .thenReturn(day);
        when(archive.cachedDay()).thenReturn(day);
        when(archive.restore(day)).thenReturn(Map.of(line.code(), line));
        service.refresh(now.minusMinutes(1));
        assertNull(service.panel(5, null).day());
        service.refresh(now);
        var panel = service.panel(5, null);
        assertEquals("本地回放", panel.session());
        assertEquals("10:00", panel.asOf());
        assertEquals(day.toString(), panel.day());
        assertTrue(panel.sources().isEmpty());
        assertTrue(panel.warnings().stream().anyMatch(w -> w.contains("交易日历")));
        assertEquals(panel.sampledAt(), service.news(5, 600).sampledAt());
        verifyNoInteractions(client, gateway);
        verify(archive, never()).saveMarks(anyList(), anyBoolean());
        verify(archive, never()).save(any(), anyMap(), anyMap());
        when(catalog.sectors()).thenReturn(List.of(new IndustryDay("2026-12-15", "881129", "通信设备",
                null, null, null, null, null)));
        when(client.fetch(List.of(line.code()))).thenReturn(List.of(line));
        service.refresh(now.plusMinutes(1));
        assertEquals("交易中", service.panel(5, null).session());
        verify(revisions).invalidate(eq("market-live"), any());
    }

    @Test
    void ignoresOldDaysFutureBarsAndStaleBreadthAndSkipsClosedRepeats() {
        var day = LocalDate.of(2026, 12, 16);
        var now = day.atTime(10, 0, 8);
        when(archive.baselines(day)).thenReturn(new TreeMap<>());
        when(calendar.previousSession(day.plusDays(1))).thenReturn(day);
        when(catalog.sectors()).thenReturn(List.of(new IndustryDay("2026-12-15", "881129", "通信设备",
                null, null, null, null, null)));
        var bars = new TreeMap<Integer, MinuteLine.Bar>();
        for (int t : List.of(599, 600, 601, 900)) {
            bars.put(t, new MinuteLine.Bar(t, 0d));
        }
        when(client.fetch(List.of("bk_881129"))).thenReturn(List.of(new MinuteLine("bk_881129", "通信设备", day, 599, bars)));
        when(client.fetch(List.of("sh000300"))).thenReturn(List.of(new MinuteLine("sh000300", "沪深300", day.minusDays(1), 599, bars)));
        when(client.fetch(List.of("sz399001"))).thenThrow(new IllegalStateException("timeout"));
        var row = new SectorMarketEntry();
        row.setCode("881129");
        row.setAdvanceCount(35);
        row.setDeclineCount(10);
        row.setChangePct(.16);
        var snapshot = new SectorMarketSnapshot(SectorCategory.INDUSTRY, "ths", now, "", List.of(row), List.of());
        when(gateway.fetchSectorCatalog(any(), anyBoolean())).thenReturn(new SectorCatalogGatewayResult(snapshot,
                MarketDataQualityStatus.STALE_FALLBACK, "", now, now, 120L, "", ""));
        assertNull(service.panel(5, null).day());
        service.refresh(now);
        var view = service.panel(1, null);
        assertEquals("10:00", view.asOf());
        assertEquals("09:59", service.panel(1, 599).asOf());
        assertNull(service.panel(1, 599).rows().getFirst().moves().getFirst());
        assertThrows(IllegalArgumentException.class, () -> service.panel(1, 601));
        assertThrows(IllegalArgumentException.class, () -> service.panel(1, 750));
        assertEquals(1, view.rows().size());
        assertNull(view.rows().getFirst().upNow());
        assertThrows(IllegalArgumentException.class, () -> service.tracking(1, 601, "", "", null, 1));
        assertThrows(IllegalArgumentException.class, () -> service.structure(4, 600));
        assertSame(service.structure(1, 600).value(), service.structure(1, 600).value());
        assertEquals(view.sampledAt(), service.tracking(1, 599, "", "", null, 1).sampledAt());
        assertThrows(IllegalArgumentException.class, () -> service.news(1, 601));
        assertEquals(0, service.news(1, 600).value().stories().size());
        assertEquals(0, service.history(1, 600, false).value().days());
        service.history(1, 600, true);
        verify(archive).baselines(day);
        assertEquals(0, view.sources().getFirst().ready());
        assertEquals(1, view.sources().get(1).ready());
        assertEquals(List.of("09:59", "10:00"), service.trace("bk_881129").times());
        bars.put(598, new MinuteLine.Bar(599, 10d));
        IntStream.range(0, 128).parallel().forEach(i -> {
            var trace = service.trace("bk_881129");
            assertEquals(List.of("09:59", "10:00"), trace.times());
            assertEquals(List.of(599d, 600d), trace.prices());
            assertEquals(List.of(0d, 0d), trace.amounts());
        });
        assertThrows(ResourceNotFoundException.class, () -> service.trace("sh000300"));
        assertThrows(IllegalArgumentException.class, () -> service.panel(4, null));
        verify(archive, never()).capture(any(), anyInt(), anyMap());
        service.refresh(day.atTime(15, 1));
        service.refresh(day.atTime(15, 2));
        service.refresh(day.atTime(15, 3));
        assertEquals("15:00", service.panel(30, null).asOf());
        verify(archive, times(2)).saveMarks(anyList(), eq(false));
        assertSame(service.news(5, 900).value(), service.news(5, 900).value());
        verify(calendar).previousSession(day.plusDays(1));
        verify(gateway).fetchSectorCatalog(any(), anyBoolean());
        verify(revisions, times(3)).invalidate(eq("market-live"), any());
        verify(client, times(3)).fetch(List.of("bk_881129"));
    }
}
