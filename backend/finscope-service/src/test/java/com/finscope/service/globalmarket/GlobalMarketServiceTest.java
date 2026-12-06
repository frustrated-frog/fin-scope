package com.finscope.service.globalmarket;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.common.exception.BusinessException;
import com.finscope.dao.marketdata.MarketDataSnapshotRepository;
import com.finscope.domain.marketdata.MarketDataSnapshot;
import com.finscope.rpc.globalmarket.GlobalMarketSource;
import com.finscope.service.marketdata.MarketDataSingleFlight;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;

import java.io.IOException;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.Optional;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static com.finscope.domain.marketdata.MarketDataCapability.GLOBAL_MARKET_SERIES;

class GlobalMarketServiceTest {
    @ParameterizedTest
    @ValueSource(strings = {"BTC", "HSI", "HSTECH", "HSCEI"})
    void failedRefreshKeepsLastSuccessfulTimestampAndRejectsUnknownIds(String id) throws IOException {
        GlobalMarketService service = new GlobalMarketService();
        GlobalMarketSource source = mock(GlobalMarketSource.class);
        MarketDataSnapshotRepository repo = mock(MarketDataSnapshotRepository.class);
        ReflectionTestUtils.setField(service, "flights", new MarketDataSingleFlight());
        ReflectionTestUtils.setField(service, "source", source);
        ReflectionTestUtils.setField(service, "snapshots", repo);
        ReflectionTestUtils.setField(service, "json", new ObjectMapper());
        LocalDateTime time = LocalDateTime.of(2024, 1, 3, 0, 0);
        String data = """
                {"symbol":"%s","source":"测试行情","asOf":"2024-01-03T00:00:00Z","price":100,
                "reference":90,"closes":{"2024-01-02":95}}
                """.formatted(id);
        when(repo.find(GLOBAL_MARKET_SERIES, id)).thenReturn(Optional.of(new MarketDataSnapshot(
                GLOBAL_MARKET_SERIES, id, "测试行情", "测试行情", time, time, data, "hash", 1, time)));
        when(source.fetch(id)).thenThrow(new IOException("unavailable"));
        GlobalMarketService.Result result = service.market(id);
        assertTrue(result.fallback());
        assertEquals(id, result.series().symbol());
        assertEquals(time.toInstant(ZoneOffset.UTC).toString(), result.retrievedAt());
        assertThrows(BusinessException.class, () -> service.market("US-../"));
        verify(repo, never()).upsert(any());
    }
}
