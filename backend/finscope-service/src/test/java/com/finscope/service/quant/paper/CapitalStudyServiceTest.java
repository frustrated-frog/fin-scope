package com.finscope.service.quant.paper;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.common.enums.marketpulse.MarketStage;
import com.finscope.dao.marketpulse.MarketPulseRepository;
import com.finscope.rpc.quant.PythonPaperClient;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;
import java.time.LocalDate;
import java.util.Map;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class CapitalStudyServiceTest {
    @Test
    void keepsPublishedRegimeDistinctFromReconstructedTrend() throws Exception {
        var paper = mock(PythonPaperClient.class);
        var pulse = mock(MarketPulseRepository.class);
        var service = new CapitalStudyService();
        ReflectionTestUtils.setField(service, "paper", paper);
        ReflectionTestUtils.setField(service, "pulse", pulse);
        var data = new ObjectMapper().readTree("""
                {"market":[{"day":"2026-11-25","trend":"UP"},{"day":"2026-11-26","trend":"DOWN"}]}
                """);
        when(paper.capitalStudy(1)).thenReturn(data);
        var first = LocalDate.parse("2026-11-25");
        when(pulse.timelyStages(first, first.plusDays(1))).thenReturn(Map.of(first, MarketStage.RANGE_ROTATION));
        var report = service.read(1);
        assertEquals("UP", report.at("/market/0/trend").asText());
        assertEquals("RANGE_ROTATION", report.at("/market/0/publishedStage").asText());
        assertTrue(report.at("/market/1/publishedStage").isMissingNode());
    }
}
