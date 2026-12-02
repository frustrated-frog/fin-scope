package com.finscope.rpc.llm;

/** Named quant-only model binding. Reuses the existing Responses transport and local credential. */
public class QuantResponsesClient extends LunaResponsesClient implements LlmChatClient {
    private final String model;
    private final String effort;

    public QuantResponsesClient(String model, String effort) {
        this.model = model;
        this.effort = effort;
    }

    @Override
    public String model() {
        return model;
    }

    @Override
    public String modelName() {
        return model;
    }

    @Override
    protected String providerLabel() {
        return model;
    }

    @Override
    protected String defaultEffort() {
        return effort;
    }

    @Override
    public String complete(String system, String input) throws Exception {
        return completeText(system, input, 4096);
    }

    @Override
    public String complete(String system, String input, int timeoutMs) throws Exception {
        return completeText(system, input, 4096, timeoutMs);
    }

    @Override
    public String complete(String system, String input, int timeoutMs, int maxOutputTokens) throws Exception {
        return completeText(system, input, maxOutputTokens, timeoutMs);
    }
}
