package com.finscope.domain.investmentobservation;

import com.finscope.common.enums.investmentobservation.ReactionBoardView;
import com.finscope.common.enums.investmentobservation.ReactionEventType;
import com.finscope.common.enums.investmentobservation.ReactionEventSubtype;

import java.time.LocalDate;

public record ReactionBoardQuery(ReactionBoardView view, LocalDate date, ReactionEventType type,
                                 ReactionEventSubtype subtype, String search, boolean primaryOnly,
                                 int sessions, boolean ascending, int page, int size) { }
