package com.finscope.domain.investmentobservation;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.List;
import com.finscope.common.enums.investmentobservation.ReactionEventSubtype;

/** 当前研究线索。外部证据各自带日期，禁止作为历史窗口的输入。 */
public record OpportunityBoard(long revision, LocalDate from, LocalDateTime asOf, boolean truncated,
                               List<Lead> leads) {
    public record Lead(long id, String code, String name, String title, ReactionEventSubtype subtype,
                       LocalDateTime publishedAt, LocalDateTime capturedAt, LocalDateTime registeredAt,
                       boolean backfill, String relation, boolean watched, boolean followed, int sameWindow,
                       boolean failed, LocalDate firstSession, LocalDate lastSession, int sessions,
                       Double beforePp, Double relativePp, Double volumeRatio, Sector sector, Scan scan,
                       Accounts accounts, Flow flow) { }

    public record Sector(String name, LocalDate membershipDate, LocalDate date, Double return5d,
                         Double excess5d, Double netInflow) { }

    public record Scan(LocalDate date, Integer rank, boolean admitted) { }

    public record Accounts(LocalDate period, LocalDate published, Double revenueGrowth, Double profitGrowth,
                           Double cashConversion) { }

    public record Flow(LocalDate date, Double netInflow) { }
}
