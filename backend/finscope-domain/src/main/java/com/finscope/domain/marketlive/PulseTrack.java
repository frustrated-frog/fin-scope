package com.finscope.domain.marketlive;

import com.finscope.common.enums.marketlive.FollowState;

/** First trigger in a continuous run. Each return starts at the trigger price. */
public record PulseTrack(int minute, String code, String name, String phase, double move, FollowState state,
                         Outcome five, Outcome fifteen, Outcome close) {
    public record Outcome(double move, Double excess) {}
}
