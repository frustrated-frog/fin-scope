package com.finscope.domain.investmentobservation;

import java.time.LocalDate;
import java.time.LocalDateTime;

/** 只传入同一次行情计算中的两个端点，不混用不同批次的前复权价格。 */
public record OpportunityObservation(long id, String event, String name, String code,
                                     LocalDateTime published, LocalDateTime captured, LocalDateTime registered,
                                     boolean backfill, boolean mixed, boolean failed,
                                     LocalDate entryDate, LocalDate exitDate, Double entryStock, Double entryIndex,
                                     Double exitStock, Double exitIndex) { }
