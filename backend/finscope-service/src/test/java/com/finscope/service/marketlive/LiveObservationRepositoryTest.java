package com.finscope.service.marketlive;

import com.finscope.dao.marketlive.LiveObservationRepository;
import com.finscope.domain.marketlive.LivePanel.Breadth;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.junit.jupiter.SpringJUnitConfig;

import javax.annotation.Resource;
import java.nio.file.Path;
import java.time.LocalDate;
import java.util.Map;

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
