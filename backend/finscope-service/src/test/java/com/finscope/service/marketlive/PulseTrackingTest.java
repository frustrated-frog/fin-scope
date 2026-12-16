package com.finscope.service.marketlive;

import com.finscope.domain.marketlive.MinuteLine;
import com.finscope.domain.marketlive.PulseTrack;
import com.finscope.domain.marketlive.PulseTrack.Outcome;
import org.junit.jupiter.api.Test;

import java.time.LocalDate;
import java.util.Map;
import java.util.TreeMap;

import static com.finscope.common.enums.marketlive.FollowState.*;
import static org.junit.jupiter.api.Assertions.*;

class PulseTrackingTest {
    private MinuteLine series(String code, boolean index) {
        var line = new MinuteLine(code, code, LocalDate.parse("2026-12-16"), 100, new TreeMap<>());
        for (int t = 570; t <= 900; t++) {
            if (MinuteLine.tradingMinute(t)) {
                double price = index ? (t < 781 ? 100 : 100.1) : t < 688 ? 99 : t < 781 ? 100 : t < 790 ? 101 : 98;
                line.bars().put(t, new MinuteLine.Bar(price, 1d));
            }
        }
        return line;
    }

    private PulseTrack at(TrackingEngine engine, int end) {
        var matching = engine.read(end, 5).stream().filter(x -> x.minute() < 781).toList();
        assertEquals(1, matching.size());
        assertEquals(688, matching.getFirst().minute());
        return matching.getFirst();
    }

    @Test
    void anchorsFirstTriggerAcrossLunchWithoutFutureLeakageOrGapFilling() {
        var industry = series("bk_A", false);
        var index = series("sh000300", true);
        var lines = Map.of(industry.code(), industry, index.code(), index);
        var engine = new TrackingEngine(new PulseEngine(lines, Map.of(), 1));
        assertNull(at(engine, 782).five());
        var early = at(engine, 783);
        assertEquals(new Outcome(1, .9), early.five());
        assertNull(early.fifteen());
        assertNull(early.close());
        assertEquals(PENDING, early.state());
        assertEquals(REVERSED, at(engine, 793).state());
        assertEquals(new Outcome(-2, -2.1), at(engine, 900).close());
        industry.bars().remove(782);
        assertEquals(INCOMPLETE, at(new TrackingEngine(new PulseEngine(lines, Map.of(), 1)), 900).state());
    }

    @Test
    void handlesLastMinuteAndMissingBenchmark() {
        var line = series("bk_A", false);
        line.bars().put(900, new MinuteLine.Bar(100, 1d));
        var engine = new TrackingEngine(new PulseEngine(Map.of(line.code(), line), Map.of(), 1));
        var late = engine.read(900, 5).getFirst();
        assertEquals(LATE, late.state());
        assertNull(late.close());
        assertNull(at(engine, 900).five().excess());
    }

    @Test
    void countsBeforeStateFilterAndBoundsThePage() {
        var track = new PulseTrack(871, "bk_881162", "通信服务", "启动", .28, REVERSED, null, null, null);
        var tracks = java.util.Collections.nCopies(52, track);
        var last = TrackingEngine.filter(tracks, "881162", "启动", REVERSED, 3);
        assertEquals(2, last.page());
        assertEquals(2, last.rows().size());
        var empty = TrackingEngine.filter(tracks, "通信", "", PENDING, 1);
        assertEquals(52, empty.counts().get(REVERSED));
        assertTrue(empty.rows().isEmpty());
        assertTrue(TrackingEngine.filter(tracks, "", "扩散", null, 1).rows().isEmpty());
    }

    @Test
    void subtractsUnroundedPriceRatiosForExcess() {
        var stock = series("bk_A", false);
        var index = series("sh000300", true);
        stock.bars().put(871, new MinuteLine.Bar(2296.17, 1d));
        stock.bars().put(886, new MinuteLine.Bar(2290.337, 1d));
        index.bars().put(871, new MinuteLine.Bar(4005.27, 1d));
        index.bars().put(886, new MinuteLine.Bar(3998.53, 1d));
        var lines = Map.of(stock.code(), stock, index.code(), index);
        var engine = new TrackingEngine(new PulseEngine(lines, Map.of(), 1));
        var result = engine.read(886, 5).stream().filter(e -> e.minute() == 871 && e.code().equals("bk_A"))
                .findFirst().orElseThrow();
        assertEquals(-.0858, result.fifteen().excess());
    }

    @Test
    void appliesSymmetricRulesAndDoesNotConfuseFadingWithReversal() {
        var strong = new Outcome(.2, null);
        var weak = new Outcome(.02, null);
        assertEquals(EXTENDED, TrackingEngine.classify(.4, strong, strong));
        assertEquals(RESTARTED, TrackingEngine.classify(.4, weak, strong));
        assertEquals(FADED, TrackingEngine.classify(.4, strong, weak));
        assertEquals(REVERSED, TrackingEngine.classify(-.4, weak, strong));
        assertEquals(BRIEF, TrackingEngine.classify(-.4, weak, weak));
    }
}
