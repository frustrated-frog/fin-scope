package com.finscope.service.discoveries;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.common.exception.ExternalServiceException;
import com.finscope.dao.discoveries.IndustryArchive;
import com.finscope.domain.discoveries.DiscoveryStudy.Event;
import com.finscope.domain.discoveries.DiscoveryStudy.Outcome;
import com.finscope.domain.discoveries.DiscoveryTape;
import com.finscope.domain.discoveries.IndustryHistory;
import com.finscope.rpc.discoveries.SectorCloseClient;
import com.finscope.rpc.marketintel.FinanceHttpClient;
import com.finscope.rpc.marketintel.FinanceHttpResponse;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.junit.jupiter.SpringJUnitConfig;

import javax.annotation.Resource;
import java.nio.file.Path;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.BitSet;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.when;

@SpringJUnitConfig({IndustryArchive.class, SectorCloseClient.class, ObjectMapper.class})
class StudyArchiveTest {
    @TempDir
    static Path root;
    @Resource
    private IndustryArchive archive;
    @Resource
    private SectorCloseClient client;
    @MockBean
    private FinanceHttpClient http;

    @DynamicPropertySource
    static void config(DynamicPropertyRegistry properties) {
        properties.add("finscope.data-root", () -> root.toString());
        properties.add("finscope.discoveries.sector-url", () -> "https://example.org/bk_");
    }

    @Test
    void ranksThePrefixAndFreezesFirstObservationAcrossReplays() {
        var now = LocalDateTime.parse("2026-12-15T17:00");
        var days = new ArrayList<DiscoveryTape.IndustryDay>();
        for (int i = 25; i >= 0; i--) {
            days.add(new DiscoveryTape.IndustryDay(now.minusDays(i).toLocalDate().toString(), "881281", "电池",
                    null, null, null, null, i < 5 ? .99 : i == 5 ? .85 : .51));
        }
        var result = MarketAnomalies.analyze(new DiscoveryTape(List.of(), days, List.of(), List.of()),
                new IndustryHistory(List.of(), List.of()), now);
        var first = result.events().getFirst();
        assertEquals("2026-12-10", first.day());
        assertEquals(20, first.prior());
        assertEquals(0, first.matches());
        assertEquals(6, result.tracks().get(first.seriesKey()).cardinality());
        assertEquals(2, archive.capture(result.events(), result.changes(Map.of()), now));
        assertEquals(0, archive.capture(List.of(new Event(0, first.day(), first.kind(), first.name(), first.sector(),
                42, 22, 1, null)), Map.of(), now.plusDays(1)));
        assertEquals(2, archive.events().size());
        assertEquals(85, archive.events().getLast().value());
        var saved = archive.events().getLast();
        assertEquals("2026-12-15T17:00", saved.seen());
        var window = new Outcome(saved.id(), 1, "2026-12-11", 1, null, 2d, null, null, null, null);
        archive.settle(List.of(window));
        assertEquals(List.of(window), archive.outcomes());
        archive.settle(List.of(new Outcome(saved.id(), 1, window.end(), 15, null, 3d, 10d, null, null, null)));
        assertEquals(1, archive.outcomes().getFirst().left());
        assertEquals(10, archive.outcomes().getFirst().leftFlow());

        var previous = archive.screened();
        assertEquals(result.tracks(), previous);
        assertTrue(result.changes(previous).isEmpty());
        assertTrue(result.fresh(previous).isEmpty());
        var late = new Event(0, "2026-12-09", first.kind(), first.name(), first.sector(), 80, 21, 0, null);
        var revised = new Event(0, "2026-12-14", first.kind(), first.name(), first.sector(), 100, 20, 0, null);
        var next = new Event(0, "2026-12-16", first.kind(), first.name(), first.sector(), 100, 26, 0, null);
        var incoming = List.of(late, revised, next);
        var dates = new BitSet();
        incoming.forEach(event -> dates.set(MarketAnomalies.epochDay(event.day())));
        var scan = new MarketAnomalies.Analysis(null, Map.of(first.seriesKey(), dates), incoming, Map.of());
        assertEquals(List.of(late, next), scan.fresh(previous));
        assertEquals(2, archive.capture(scan.fresh(previous), scan.changes(previous), now.plusDays(1)));
        assertEquals(8, archive.screened().get(first.seriesKey()).cardinality());
        assertTrue(result.fresh(archive.screened()).isEmpty());
    }

    @Test
    void validatesProviderIdentityAndRejectsInvalidOrUnclosedPrices() throws Exception {
        String body = "quotebridge_v4_line_bk_881281_01_last({\"data\":\"20261214,1,2,3,17;20261215,2,3,4,22\"})";
        when(http.get(eq("TONGHUASHUN_SECTOR_HISTORY"), any(), anyMap(), anyInt(), anyInt()))
                .thenReturn(new FinanceHttpResponse(200, body, null, null),
                        new FinanceHttpResponse(200, body.replace(",17;", ",0;"), null, null),
                        new FinanceHttpResponse(200, body, null, null));
        var through = LocalDate.parse("2026-12-14");
        var rows = client.load(881281, through, null);
        assertEquals(Map.of(through, 17d), rows);
        archive.saveCloses(881281, rows);
        archive.saveCloses(881281, Map.of(through, 19d));
        assertEquals(Map.of("2026-12-14", 19d), archive.closes().get(881281));
        assertThrows(ExternalServiceException.class, () -> client.load(881281, through, null));
        assertThrows(ExternalServiceException.class, () -> client.load(881267, through, null));
    }
}
