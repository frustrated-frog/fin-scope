package com.finscope.service.investmentobservation;

import com.finscope.common.exception.BusinessException;
import com.finscope.common.exception.ErrorCode;
import com.finscope.dao.investmentobservation.OpportunityRepository;
import com.finscope.domain.investmentobservation.OpportunityBoard;
import com.finscope.domain.investmentobservation.OpportunityStudy;
import com.finscope.domain.investmentobservation.OpportunityStudyCalculator;
import com.finscope.common.enums.investmentobservation.ReactionSampleState;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.stereotype.Service;

import javax.annotation.Resource;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.Set;

@Service
public class OpportunityService {
    private static final Set<Integer> PERIODS = Set.of(3, 7, 14);
    @Resource
    private OpportunityRepository repository;

    @Resource
    private ReactionRegistrationService registration;

    @Transactional(readOnly = true)
    public OpportunityStudy study(long id, int exit, int costBp, boolean afternoon, boolean isolated) {
        if (id <= 0) {
            throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID);
        }
        var sample = registration.require(id);
        if (sample.isExcluded() || sample.getState() != ReactionSampleState.OBSERVING || sample.getPublishedAt() == null
                || sample.getPublishedAt().isAfter(LocalDateTime.now(ZoneId.of("Asia/Shanghai")))) {
            throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID, "该事件无法建立历史对照");
        }
        var fact = sample.getHistoricalCase();
        var subtype = fact == null ? sample.getEventSubtype() : fact.subtype();
        var calculator = new OpportunityStudyCalculator(id, subtype, sample.getPublishedAt(), exit, costBp, afternoon, isolated);
        return calculator.calculate(repository.earlier(calculator, sample.getSourceIdentity(), fact == null ? null : fact.key()));
    }

    public OpportunityBoard discover(int days) {
        if (!PERIODS.contains(days)) {
            throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID);
        }
        var now = LocalDateTime.now(ZoneId.of("Asia/Shanghai"));
        return repository.discover(now.toLocalDate().minusDays(days - 1L), now);
    }
}
