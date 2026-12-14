package com.finscope.web.controller;

import com.finscope.dao.investmentobservation.OpportunityRepository;
import com.finscope.domain.investmentobservation.OpportunityBoard;
import com.finscope.service.investmentobservation.OpportunityService;
import com.finscope.web.handler.ApiExceptionHandler;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.util.List;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

class OpportunityControllerTest {
    private final OpportunityRepository repository = mock(OpportunityRepository.class);
    private final com.finscope.service.investmentobservation.ReactionRegistrationService registration =
            mock(com.finscope.service.investmentobservation.ReactionRegistrationService.class);
    private MockMvc mvc;
    private static final String PATH = "/api/investment-reactions/opportunities";

    @BeforeEach
    void setup() {
        var service = new OpportunityService();
        ReflectionTestUtils.setField(service, "repository", repository);
        ReflectionTestUtils.setField(service, "registration", registration);
        var controller = new OpportunityController();
        ReflectionTestUtils.setField(controller, "service", service);
        mvc = MockMvcBuilders.standaloneSetup(controller).setControllerAdvice(new ApiExceptionHandler()).build();
    }

    @Test
    void validatesStudyRequestAndReturnsSampleCountsWithoutInventingReturns() throws Exception {
        var sample = new com.finscope.domain.investmentobservation.ReactionSample();
        sample.setPublishedAt(java.time.LocalDateTime.parse("2025-04-10T15:12"));
        sample.setEventSubtype(com.finscope.common.enums.investmentobservation.ReactionEventSubtype.CONTRACT_SIGNED);
        sample.setState(com.finscope.common.enums.investmentobservation.ReactionSampleState.OBSERVING);
        sample.setSourceIdentity("abc");
        when(registration.require(42)).thenReturn(sample);
        mvc.perform(get(PATH + "/42/study?exit=2")).andExpect(status().isBadRequest());
        mvc.perform(get(PATH + "/42/study?costBp=301")).andExpect(status().isBadRequest());
        verifyNoInteractions(repository);
        mvc.perform(get(PATH + "/42/study?afternoon=true&isolated=true")).andExpect(status().isOk())
                .andExpect(jsonPath("$.data.exit").value(5)).andExpect(jsonPath("$.data.costBp").value(20))
                .andExpect(jsonPath("$.data.afternoon").value(true)).andExpect(jsonPath("$.data.isolated").value(true))
                .andExpect(jsonPath("$.data.dates").value(0)).andExpect(jsonPath("$.data.meanNetPp").doesNotExist());
        sample.setExcluded(true);
        mvc.perform(get(PATH + "/42/study")).andExpect(status().isBadRequest());
    }

    @Test
    void defaultsToSevenCalendarDaysAndValidatesBeforeReading() throws Exception {
        mvc.perform(get(PATH + "?days=-1")).andExpect(status().isBadRequest());
        mvc.perform(get(PATH + "?days=50")).andExpect(status().isBadRequest());
        verifyNoInteractions(repository);
        when(repository.discover(any(), any())).thenAnswer(call -> {
            java.time.LocalDateTime now = call.getArgument(1);
            org.junit.jupiter.api.Assertions.assertEquals(now.toLocalDate().minusDays(6), call.getArgument(0));
            return new OpportunityBoard(8, call.getArgument(0), now, false, List.of());
        });
        mvc.perform(get(PATH)).andExpect(status().isOk()).andExpect(jsonPath("$.data.revision").value(8))
                .andExpect(jsonPath("$.data.leads").isEmpty());
    }
}
