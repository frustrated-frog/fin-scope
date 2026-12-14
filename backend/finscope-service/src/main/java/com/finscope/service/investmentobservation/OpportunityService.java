package com.finscope.service.investmentobservation;

import com.finscope.common.exception.BusinessException;
import com.finscope.common.exception.ErrorCode;
import com.finscope.dao.investmentobservation.OpportunityRepository;
import com.finscope.domain.investmentobservation.OpportunityBoard;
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

    public OpportunityBoard discover(int days) {
        if (!PERIODS.contains(days)) {
            throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID);
        }
        var now = LocalDateTime.now(ZoneId.of("Asia/Shanghai"));
        return repository.discover(now.toLocalDate().minusDays(days - 1L), now);
    }
}
