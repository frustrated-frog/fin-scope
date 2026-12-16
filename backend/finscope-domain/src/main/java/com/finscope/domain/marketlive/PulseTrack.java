package com.finscope.domain.marketlive;

import com.finscope.common.enums.marketlive.FollowState;

import java.util.List;
import java.util.Map;

/** First trigger in a continuous run. Each return starts at the trigger price. */
public record PulseTrack(int minute, String code, String name, String phase, double move, FollowState state,
                         Outcome five, Outcome fifteen, Outcome close) {
    public record Page(int page, int pages, int total, List<PulseTrack> rows,
                       Map<FollowState, Integer> counts, List<String> phases) {}

    public record Outcome(double move, Double excess) {}
}
