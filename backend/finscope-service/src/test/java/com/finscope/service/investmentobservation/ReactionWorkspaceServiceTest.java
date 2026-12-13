package com.finscope.service.investmentobservation;

import com.finscope.common.enums.investmentobservation.*;
import com.finscope.dao.investmentobservation.ReactionSampleRepository;
import com.finscope.domain.investmentobservation.*;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;
import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ReactionWorkspaceServiceTest {
    @Test
    void excludesSameRepurchasePlanFromIndependentHistoricalComparisons() {
        var repo = mock(ReactionSampleRepository.class);
        var registration = mock(ReactionRegistrationService.class);
        var service = new ReactionWorkspaceService();
        ReflectionTestUtils.setField(service, "repository", repo);
        ReflectionTestUtils.setField(service, "registration", registration);
        var target = sample(999);
        var samePlan = sample(1);
        var previousPlan = sample(2);
        for (var value : List.of(target, samePlan, previousPlan)) {
            value.setEventType(ReactionEventType.REPURCHASE);
            value.setEventSubtype(ReactionEventSubtype.REPURCHASE_PROGRESS);
            value.setHistoricalCase(new ReactionHistoricalCase(ReactionEventSubtype.REPURCHASE_PROGRESS,
                    "NOTICE:" + value.getId(), value == previousPlan ? "BOARD:PREVIOUS" : "BOARD:CURRENT"));
        }
        when(registration.require(999)).thenReturn(target);
        when(repo.comparableCandidates(ReactionEventSubtype.REPURCHASE_PROGRESS, 0)).thenReturn(List.of(samePlan, previousPlan));
        assertEquals(1, service.compare(999, 5).getSameCompany().getSampleCount());
        verify(repo).relatedStages(target.getHistoricalCase(), target.getId());
    }

    @Test
    void searchesBeyondFirstPageCountsAllOutcomesAndNeverSelectsByReturn() {
        var repo = mock(ReactionSampleRepository.class);
        var registration = mock(ReactionRegistrationService.class);
        var service = new ReactionWorkspaceService();
        ReflectionTestUtils.setField(service, "repository", repo);
        ReflectionTestUtils.setField(service, "registration", registration);
        ReactionSample target = sample(999);
        target.setPublishedAt(LocalDateTime.parse("2026-12-01T16:00:00"));
        when(registration.require(999)).thenReturn(target);
        List<ReactionSample> first = new ArrayList<>();
        for (int i = 1; i <= 100; i++) {
            first.add(sample(i));
        }
        ReactionSample missing = sample(101);
        missing.getCalculation().getWindows().get(0).setStatus(ReactionWindowStatus.MISSING_DATA);
        ReactionSample pending = sample(102);
        pending.getCalculation().getWindows().get(0).setStatus(ReactionWindowStatus.NOT_DUE);
        when(repo.comparableCandidates(ReactionEventSubtype.CONTRACT_SIGNED, 0)).thenReturn(first);
        when(repo.comparableCandidates(ReactionEventSubtype.CONTRACT_SIGNED, 100)).thenReturn(List.of(missing, pending));
        var result = service.compare(999, 5).getSameCompany();
        assertEquals(102, result.getSampleCount());
        assertEquals(102, result.getEventCount());
        assertEquals(100, result.getCompleteCount());
        assertEquals(1, result.getMissingCount());
        assertEquals(1, result.getNotDueCount());
        assertEquals(0, result.getMedian().compareTo(new BigDecimal("-50.5")));
        assertEquals(4, result.getCases().size());
        assertEquals(100L, result.getCases().get(0).getSampleId());
        assertFalse(result.isRelaxed());
    }

    @Test
    void includesMissingCalculationsWhenRelaxingAndSeparatesOtherCompanies() {
        var repo = mock(ReactionSampleRepository.class);
        var registration = mock(ReactionRegistrationService.class);
        var service = new ReactionWorkspaceService();
        ReflectionTestUtils.setField(service, "repository", repo);
        ReflectionTestUtils.setField(service, "registration", registration);
        var target = sample(999);
        when(registration.require(999)).thenReturn(target);
        var missing = sample(1);
        missing.setCalculation(null);
        var other = sample(2);
        other.setInstrumentCode("600519.SH");
        var wrongType = sample(3);
        wrongType.setEventSubtype(ReactionEventSubtype.CONTRACT_TERMINATED);
        when(repo.comparableCandidates(ReactionEventSubtype.CONTRACT_SIGNED, 0)).thenReturn(List.of(missing, other, wrongType));
        var result = service.compare(999, 5);
        assertTrue(result.getSameCompany().isRelaxed());
        assertEquals(1, result.getSameCompany().getSampleCount());
        assertEquals(1, result.getSameCompany().getMissingCount());
        assertEquals(1, result.getOtherCompanies().getCompleteCount());
        assertThrows(com.finscope.common.exception.BusinessException.class, () -> service.compare(999, 2));
    }

    @Test
    void strictComparisonReportsUnknownCandidatesAndExcludesInvalidSamples() {
        var repo = mock(ReactionSampleRepository.class);
        var registration = mock(ReactionRegistrationService.class);
        var service = new ReactionWorkspaceService();
        ReflectionTestUtils.setField(service, "repository", repo);
        ReflectionTestUtils.setField(service, "registration", registration);
        var target = sample(999);
        when(registration.require(999)).thenReturn(target);
        List<ReactionSample> candidates = new ArrayList<>();
        for (int i = 1; i <= 7; i++) {
            var candidate = sample(i);
            if (i > 3) {
                candidate.setCalculation(null);
            }
            candidates.add(candidate);
        }
        var invalid = sample(8);
        invalid.setExcluded(true);
        candidates.add(invalid);
        candidates.get(0).setState(ReactionSampleState.ARCHIVED);
        when(repo.comparableCandidates(ReactionEventSubtype.CONTRACT_SIGNED, 0)).thenReturn(candidates);
        var result = service.compare(999, 5).getSameCompany();
        assertEquals(7, result.getBaseCandidateCount());
        assertEquals(4, result.getUnknownComparabilityCount());
        assertEquals(3, result.getSampleCount());
        assertEquals(3, result.getCompleteCount());
    }

    @Test
    void comparisonCountsAnEarlierDisclosureOnceAndExcludesTheTargetsOtherReports() {
        var repo = mock(ReactionSampleRepository.class);
        var registration = mock(ReactionRegistrationService.class);
        var service = new ReactionWorkspaceService();
        ReflectionTestUtils.setField(service, "repository", repo);
        ReflectionTestUtils.setField(service, "registration", registration);
        var target = sample(999);
        var previous = sample(1);
        var duplicate = sample(2);
        var currentDuplicate = sample(3);
        var subtype = ReactionEventSubtype.CONTRACT_SIGNED;
        var previousCase = new ReactionHistoricalCase(subtype, "previous");
        var currentCase = new ReactionHistoricalCase(subtype, "current");
        target.setHistoricalCase(currentCase);
        currentDuplicate.setHistoricalCase(currentCase);
        previous.setHistoricalCase(previousCase);
        duplicate.setHistoricalCase(previousCase);
        when(registration.require(999)).thenReturn(target);
        when(repo.comparableCandidates(subtype, 0)).thenReturn(List.of(duplicate, previous, currentDuplicate));
        var result = service.compare(999, 5).getSameCompany();
        assertEquals(1, result.getCompleteCount());
        assertEquals(1L, result.getCases().get(0).getSampleId());
        assertNull(result.getMedian());
    }

    @Test
    void cutsOffUnfinishedReturnsLateCapturesAndChartPointsAtPublication() {
        var repo = mock(ReactionSampleRepository.class);
        var registration = mock(ReactionRegistrationService.class);
        var service = new ReactionWorkspaceService();
        ReflectionTestUtils.setField(service, "repository", repo);
        ReflectionTestUtils.setField(service, "registration", registration);
        var target = sample(999);
        var cutoff = target.getPublishedAt().withHour(15);
        target.setPublishedAt(cutoff);
        var future = sample(2);
        future.getCalculation().getWindows().get(0).setEndDate(cutoff.toLocalDate());
        var late = sample(3);
        late.setFirstCapturedAt(cutoff.plusMinutes(1));
        var valid = sample(1);
        var point = new ReactionPoint();
        point.setTradeDate(cutoff.toLocalDate().plusDays(1));
        point.setSession(5);
        valid.getCalculation().getPoints().add(point);
        when(registration.require(999)).thenReturn(target);
        when(repo.comparableCandidates(ReactionEventSubtype.CONTRACT_SIGNED, 0)).thenReturn(List.of(valid, future, late));
        var group = service.compare(999, 5).getSameCompany();
        assertEquals(2, group.getSampleCount());
        assertEquals(1, group.getCompleteCount());
        assertEquals(1, group.getNotDueCount());
        assertNull(group.getMedian());
        assertEquals(1, group.getCases().size());
        assertTrue(group.getCases().get(0).getCalculation().getPoints().isEmpty());
        assertNull(group.getCases().get(0).getCalculation().getProfile());
    }

    private ReactionSample sample(long id) {
        ReactionSample sample = new ReactionSample();
        sample.setId(id);
        sample.setSourceIdentity("EVENT:" + id);
        sample.setInstrumentCode("300476.SZ");
        sample.setEventType(ReactionEventType.CONTRACT);
        sample.setEventSubtype(ReactionEventSubtype.CONTRACT_SIGNED);
        sample.setPublishedAt(LocalDateTime.parse("2026-01-01T16:00:00").plusDays(id));
        sample.setState(ReactionSampleState.OBSERVING);
        ReactionCalculation calculation = new ReactionCalculation();
        ReactionProfile profile = new ReactionProfile();
        profile.setBeforeRelativePp(BigDecimal.ZERO);
        calculation.setProfile(profile);
        ReactionWindow window = new ReactionWindow();
        sample.setFirstCapturedAt(sample.getPublishedAt());
        window.setEndDate(sample.getPublishedAt().toLocalDate().plusDays(7));
        window.setSessions(5);
        window.setStatus(ReactionWindowStatus.READY);
        window.setRelativeReturnPp(BigDecimal.valueOf(-id));
        calculation.getWindows().add(window);
        sample.setCalculation(calculation);
        return sample;
    }
}
