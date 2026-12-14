package com.finscope.domain.investmentobservation;

import com.finscope.common.enums.investmentobservation.ReactionEventSubtype;
import org.junit.jupiter.api.Test;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class OpportunityStudyCalculatorTest {
    private final LocalDateTime cutoff = LocalDateTime.parse("2026-12-14T15:00");
    private final ReactionEventSubtype kind = ReactionEventSubtype.CONTRACT_SIGNED;
    private final OpportunityStudyCalculator calculator = new OpportunityStudyCalculator(90, kind, cutoff, 5, 20, false, false);

    private OpportunityObservation observation(int id, String code, int day, int hour, Double end, boolean mixed) {
        var start = LocalDate.of(2026,12,day);
        var time = start.atTime(hour,30);
        return new OpportunityObservation(id, "source" + id, "公司", code, time, time, time, false,
                mixed, false, start, start.plusDays(4), 10d, 5d, end, 7.1d);
    }

    @Test
    void rebasesEachSeriesBeforeSubtractingCostAndWeightsEntryDatesEqually() {
        var study = calculator.calculate(List.of(
                observation(1, "A", 1, 8, 21d, false),
                observation(2, "B", 1, 8, 21d, false),
                observation(3, "A", 2, 8, 10d, false),
                observation(4, "A", 3, 8, -1d, false)));
        assertEquals(3, study.dates());
        assertEquals(4, study.included());
        assertEquals(1, study.positiveDates());
        assertEquals(-0.2, study.meanNetPct(), 1e-8);
        assertEquals(2, study.meanIndexPct(), 1e-8);
        assertEquals(-2.2, study.meanNetPp(), 1e-8);
        assertEquals(-2.2, study.medianNetPp(), 1e-8);
        assertEquals(2.9, study.meanFullPp(), 1e-8);
        assertEquals(7.8, study.daily().getLast().netPp(), 1e-8);
        assertEquals(2, study.daily().getLast().examples().size());
    }

    @Test
    void strictlyEnforcesCaptureDeadlineAndCompletionBeforeTarget() {
        var inputs = List.of(observation(1, "A", 1, 9, 20d, false), observation(2, "A", 2, 15, 20d, false),
                observation(3, "A", 10, 8, 20d, false), observation(4, "A", 15, 8, 20d, false),
                observation(5, "B", 1, 8, null, false), observation(6, "C", 1, 8, 12d, true),
                observation(90, "D", 2, 8, 12d, false));
        var result = calculator.calculate(inputs);
        assertEquals(5, result.total());
        assertEquals(2, result.late());
        assertEquals(1, result.missing());
        assertEquals(1, result.pending());
        assertEquals(1, result.included());
        assertNull(result.meanNetPp());
        assertNull(result.positiveDates());
        assertTrue(result.daily().isEmpty());
        var filtered = new OpportunityStudyCalculator(90, kind, cutoff, 5, 0, true, true).calculate(inputs);
        assertEquals(1, filtered.late());
        assertEquals(1, filtered.mixed());
        assertEquals(1, filtered.included());
    }

    @Test
    void deduplicatesBeforeLookingAtReturnsAndRejectsLateCaptureOrBackfill() {
        var time = LocalDateTime.parse("2026-12-01T08:30");
        var date = time.toLocalDate();
        var a = new OpportunityObservation(3, "C", "C", "C", time, time.plusHours(2), time, false,
                false, false, date, date.plusDays(4), 0d, 0d, 1d, 0d);
        var b = new OpportunityObservation(4, "D", "D", "D", time, time, time, true,
                false, false, date, date.plusDays(4), 0d, 0d, 1d, 0d);
        var result = calculator.calculate(List.of(observation(2, "A", 1, 8, 25d, false),
                observation(1, "A", 1, 8, null, false), observation(1, "A", 2, 8, 25d, false), a, b));
        assertEquals(2, result.repeats());
        assertEquals(1, result.missing());
        assertEquals(2, result.late());
        assertEquals(0, result.included());
    }

    @Test
    void validatesBoundariesAndRejectsMixedSubjectTypes() {
        assertThrows(IllegalArgumentException.class, () -> new OpportunityStudyCalculator(4, kind, cutoff, 1, 20, false, false));
        assertThrows(IllegalArgumentException.class, () -> new OpportunityStudyCalculator(4, kind, cutoff, 3, -1, false, false));
        assertThrows(IllegalArgumentException.class, () -> new OpportunityStudyCalculator(4, kind, cutoff, 3, 201, false, false));
        assertThrows(IllegalArgumentException.class, () -> new OpportunityStudyCalculator(4,
                ReactionEventSubtype.DIRECT_COMPANY_ACTION, cutoff, 3, 20, false, false));
    }
}
