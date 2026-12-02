package com.finscope.web.config;

import com.finscope.rpc.llm.QuantResponsesClient;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class QuantAiConfiguration {
    // Only named @Resource consumers may use these clients; global model injection stays unchanged.
    @Bean(autowireCandidate = false)
    public QuantResponsesClient quantDecisionClient(@Value("${finscope.quant.ai.decision-model}") String model,
                                                    @Value("${finscope.quant.ai.reasoning-effort}") String effort) {
        return new QuantResponsesClient(model, effort);
    }

    @Bean(autowireCandidate = false)
    public QuantResponsesClient quantResearchClient(@Value("${finscope.quant.ai.research-model}") String model,
                                                    @Value("${finscope.quant.ai.reasoning-effort}") String effort) {
        return new QuantResponsesClient(model, effort);
    }
}
