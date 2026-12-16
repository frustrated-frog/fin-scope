package com.finscope.service.marketlive;

import com.finscope.dao.marketlive.LiveObservationRepository;
import com.finscope.domain.marketlive.LivePanel.Breadth;
import com.finscope.domain.marketlive.MinuteLine;
import com.finscope.domain.marketlive.PulseHeadline.Mark;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.junit.jupiter.SpringJUnitConfig;

import javax.annotation.Resource;
import java.nio.file.Path;
import java.time.LocalDate;
import java.util.Map;
import java.util.TreeMap;

import static org.junit.jupiter.api.Assertions.*;

@SpringJUnitConfig(LiveObservationRepository.class)
class LiveObservationRepositoryTest {
    @TempDir
    static Path root;
    @Resource
    private LiveObservationRepository archive;

    @DynamicPropertySource
    static void config(DynamicPropertyRegistry properties) {
        properties.add("finscope.data-root", () -> root.toString());
    }

    @Test
    void restoresExactPricesAndMissingAmountsWithoutLeakingOtherSessions() {
        var date = LocalDate.of(2026, 12, 16);
        assertNull(archive.cachedDay());
        var bars = new TreeMap<Integer, MinuteLine.Bar>();
        bars.put(571, new MinuteLine.Bar(12.5, null));
        bars.put(572, new MinuteLine.Bar(12.7, 0d));
        var lines = Map.of("bk_881121", new MinuteLine("bk_881121", "半导体", date, 12, bars));
        archive.save(date, lines, Map.of());
        var old = archive.restore(date);
        assertEquals(lines, old);
        bars.put(572, new MinuteLine.Bar(12.6, 1234.56));
        archive.save(date, lines, old);
        assertEquals(lines, archive.restore(date));
        assertTrue(archive.restore(date.plusDays(1)).isEmpty());
        var firstMark = new Mark(date, "bk_881121", "存储芯片", 620);
        var later = new Mark(date, "bk_881121", "存储芯片", 651);
        archive.saveMarks(java.util.List.of(new Mark(date, "bk_881121", "旧分类", 600)), false);
        archive.saveMarks(java.util.List.of(later, firstMark, firstMark), true);
        archive.saveMarks(java.util.List.of(later), false);
        archive.save(date.plusDays(1), Map.of("bk_881121", new MinuteLine("bk_881121", "半导体",
                date.plusDays(1), 12.6, bars)), old);
        assertEquals(date.plusDays(1), archive.cachedDay());
        assertTrue(archive.restore(date).isEmpty());
        assertTrue(archive.baselines(date).isEmpty());
        assertTrue(archive.priorMarks(date).isEmpty());
        assertEquals(java.util.List.of(firstMark), archive.priorMarks(date.plusDays(1)));
        var history = archive.baselines(date.plusDays(1));
        assertEquals(1, history.size());
        var sample = history.get(date).get("bk_881121");
        assertEquals(12.6, sample.prices()[2]);
        assertTrue(Double.isNaN(sample.amounts()[1]));
        assertEquals(1234.56, sample.amounts()[2]);
        assertEquals(0d, sample.prices()[3]);
        assertThrows(IllegalStateException.class, () -> archive.save(date, lines, Map.of()));
        var next = date.plusDays(1);
        var revised = new TreeMap<>(bars);
        revised.remove(571);
        archive.save(next, Map.of("bk_881121", new MinuteLine("bk_881121", "半导体", next, 12.7, revised)),
                archive.restore(next));
        assertEquals(revised, archive.restore(next).get("bk_881121").bars());
        for (int i = 2; i <= 32; i++) {
            var d = date.plusDays(i);
            archive.save(d, Map.of("bk_881121", new MinuteLine("bk_881121", "半导体", d, 12, bars)), Map.of());
        }
        var retained = archive.baselines(date.plusDays(33));
        assertEquals(30, retained.size());
        assertTrue(archive.priorMarks(date.plusDays(33)).isEmpty());
        assertEquals(date.plusDays(2), retained.firstKey());
    }

    @Test
    void keepsTheFirstSampleAndOnlyOneTradingDay() {
        var date = LocalDate.of(2026, 12, 16);
        var first = Map.of("bk_881121", new Breadth(8, 9, 1.3, 10));
        archive.capture(date, 610, first);
        archive.capture(date, 610, Map.of("bk_881121", new Breadth(5, 12, 1.5, 45)));
        assertEquals(first, archive.history(date).get(610));
        archive.capture(date.plusDays(1), 610, first);
        assertTrue(archive.history(date).isEmpty());
        assertEquals(first, archive.history(date.plusDays(1)).get(610));
    }
}
