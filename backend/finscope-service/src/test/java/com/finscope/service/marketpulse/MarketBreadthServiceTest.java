package com.finscope.service.marketpulse;

import com.finscope.domain.marketpulse.MarketBreadthSnapshot;
import com.finscope.domain.marketpulse.MarketInternalHistoryPoint;
import com.finscope.domain.marketpulse.MarketTrendBreadth;
import com.finscope.domain.marketpulse.MarketVolumePressure;
import com.finscope.domain.marketpulse.MarketNewHighLow;
import com.finscope.domain.marketpulse.MarketIndexPerformance;
import com.finscope.domain.quant.data.QuantDailyBar;
import com.finscope.rpc.marketpulse.MarketBreadthSource;
import com.finscope.rpc.quant.QuantDailyBarBatch;
import com.finscope.rpc.quant.QuantDailyBarSource;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class MarketBreadthServiceTest {

    @Test
    void enrichesBreadthWithFivePointInTimeIndexPerformances() {
        LocalDate date = LocalDate.of(2026, 8, 21);
        MarketBreadthSource breadthSource = mock(MarketBreadthSource.class);
        QuantDailyBarSource bars = mock(QuantDailyBarSource.class);
        when(breadthSource.fetch(date)).thenReturn(breadth(date, 0.63D));
        when(bars.fetch(anyString(), anyInt())).thenReturn(batch(date));
        MarketBreadthService service = new MarketBreadthService();
        ReflectionTestUtils.setField(service, "breadthSource", breadthSource);
        ReflectionTestUtils.setField(service, "dailyBarSource", bars);

        MarketBreadthSnapshot result = service.calculate(date);

        assertEquals(5, result.getIndices().size());
        for (MarketIndexPerformance index : result.getIndices()) {
            assertEquals(date, index.getBusinessDate());
            assertTrue(index.getReturn1d() > 0D);
            assertTrue(index.getReturn5d() > 0D);
            assertTrue(index.getReturn20d() > 0D);
        }
        assertTrue(result.getInterpretation().contains("共振"));
    }

    @Test
    void rejectsIndexBarsFromAnotherBusinessDateWithoutMixingSnapshots() {
        LocalDate date = LocalDate.of(2026, 8, 21);
        MarketBreadthSource breadthSource = mock(MarketBreadthSource.class);
        QuantDailyBarSource bars = mock(QuantDailyBarSource.class);
        when(breadthSource.fetch(date)).thenReturn(breadth(date, 0.35D));
        when(bars.fetch(anyString(), anyInt())).thenReturn(batch(date.minusDays(1)));
        MarketBreadthService service = new MarketBreadthService();
        ReflectionTestUtils.setField(service, "breadthSource", breadthSource);
        ReflectionTestUtils.setField(service, "dailyBarSource", bars);

        MarketBreadthSnapshot result = service.calculate(date);

        assertEquals(0, result.getIndices().size());
        assertTrue(result.getWarnings().stream().anyMatch(value -> value.contains("业务日期不一致")));
    }

    @Test
    void calculatesHistoricalIndexFromBarsBoundedByTheRequestedDate() {
        LocalDate latest = LocalDate.of(2026, 8, 21);
        LocalDate requested = LocalDate.of(2026, 8, 20);
        MarketBreadthSource breadthSource = mock(MarketBreadthSource.class);
        QuantDailyBarSource bars = mock(QuantDailyBarSource.class);
        when(breadthSource.fetch(requested)).thenReturn(breadth(requested, 0.55D));
        when(bars.fetch(anyString(), anyInt())).thenReturn(batch(latest));
        MarketBreadthService service = new MarketBreadthService();
        ReflectionTestUtils.setField(service, "breadthSource", breadthSource);
        ReflectionTestUtils.setField(service, "dailyBarSource", bars);

        MarketBreadthSnapshot result = service.calculate(requested);

        assertEquals(5, result.getIndices().size());
        assertEquals(requested, result.getIndices().get(0).getBusinessDate());
        assertTrue(result.getIndices().get(0).getHistory().size() >= 21);
        assertTrue(result.getIndices().get(0).getHistory().stream()
                .noneMatch(point -> point.getBusinessDate().isAfter(requested)));
    }

    @Test
    void comparesOnlyMatchingFrozenMarketSnapshotsAndChecksTrendSamples() {
        LocalDate date = LocalDate.of(2026, 8, 21);
        var service = new MarketBreadthService();
        var current = breadth(date, 0.63D);
        var previous = breadth(date.minusDays(1), 0.45D);
        previous.setTotalAmount(2e12);
        var internal = new MarketInternalHistoryPoint();
        internal.setTotalAmount(4.42e12);
        current.getHistory().add(internal);
        current.setTrendBreadth(new MarketTrendBreadth());
        previous.setTrendBreadth(new MarketTrendBreadth());
        current.getTrendBreadth().setMa20Ratio(0.61D);
        previous.getTrendBreadth().setMa20Ratio(0.48D);
        current.getTrendBreadth().setMa20ValidCount(4705);
        previous.getTrendBreadth().setMa20ValidCount(281);
        current.setVolumePressure(new MarketVolumePressure());
        previous.setVolumePressure(new MarketVolumePressure());
        current.getVolumePressure().setAdvanceAmountRatio(0.67D);
        previous.getVolumePressure().setAdvanceAmountRatio(0.42D);
        current.setNewHighLow(new MarketNewHighLow());
        previous.setNewHighLow(new MarketNewHighLow());
        current.getNewHighLow().setValid20Count(4705);
        previous.getNewHighLow().setValid20Count(4705);
        current.getNewHighLow().setHigh20Count(88);
        current.getNewHighLow().setLow20Count(23);
        previous.getNewHighLow().setHigh20Count(30);
        previous.getNewHighLow().setLow20Count(40);

        var result = service.compare(current, previous);
        assertEquals(date.minusDays(1), result.getPreviousBusinessDate());
        assertEquals(0.18D, result.getAdvanceRatioChange(), 0.000001D);
        assertEquals(0.15D, result.getTotalAmountChangeRatio(), 0.000001D);
        assertEquals(75, result.getNewHighLowBalanceChange());
        assertEquals(1800, result.getNetAdvancesChange());
        assertEquals(0.25D, result.getAdvanceAmountRatioChange(), 0.000001D);
        assertTrue(result.getHeadline().contains("扩散"));
        assertTrue(result.getChanges().stream().anyMatch(value -> value.contains("上涨成交额占比")));
        assertNull(result.getMa20RatioChange());
        previous.getTrendBreadth().setMa20ValidCount(4705);
        assertEquals(0.13D, service.compare(current, previous).getMa20RatioChange(), 0.000001D);
        previous.setValidCount(200);
        assertNull(service.compare(current, previous));
        previous.setValidCount(5000);
        previous.setSourceCode("OTHER");
        assertTrue(service.compare(current, previous).getChanges().stream().anyMatch(text -> text.contains("来源切换")));
        previous.setSourceCode("TEST");
        previous.setQualityStatus("STALE");
        assertNull(service.compare(current, previous));
        assertNull(service.compare(current, null));
    }

    private MarketBreadthSnapshot breadth(LocalDate date, double ratio) {
        MarketBreadthSnapshot value = new MarketBreadthSnapshot();
        value.setBusinessDate(date);
        value.setSourceCode("TEST");
        value.setSourceFamily("TEST");
        value.setQualityStatus("FRESH_PRIMARY");
        value.setAdvanceCount((int) Math.round(5000 * ratio));
        value.setDeclineCount(5000 - value.getAdvanceCount());
        value.setFlatCount(0);
        value.setValidCount(5000);
        value.setAdvanceRatio(ratio);
        value.setTotalAmount(2_300_000_000_000D);
        value.setLimitUpCount(68);
        value.setLimitDownCount(4);
        value.setMedianChangePct(0.7D);
        return value;
    }

    private QuantDailyBarBatch batch(LocalDate date) {
        List<QuantDailyBar> values = new ArrayList<>();
        for (int index = 24; index >= 0; index--) {
            QuantDailyBar bar = new QuantDailyBar();
            bar.setTradeDate(date.minusDays(index));
            bar.setClose(BigDecimal.valueOf(100D + 24 - index));
            bar.setOpen(bar.getClose());
            bar.setHigh(bar.getClose());
            bar.setLow(bar.getClose());
            bar.setVolume(BigDecimal.TEN);
            bar.setAmount(BigDecimal.valueOf(1_000_000));
            values.add(bar);
        }
        return new QuantDailyBarBatch(values, "TEST", "TEST", "FRESH_PRIMARY", date,
                Collections.emptyList());
    }
}
