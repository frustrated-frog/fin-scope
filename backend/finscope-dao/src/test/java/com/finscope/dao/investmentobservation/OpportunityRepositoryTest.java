package com.finscope.dao.investmentobservation;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.test.util.ReflectionTestUtils;
import org.sqlite.SQLiteDataSource;

import java.nio.file.Path;
import java.time.LocalDateTime;

import static org.junit.jupiter.api.Assertions.*;

class OpportunityRepositoryTest {
    @TempDir
    Path temp;
    JdbcTemplate jdbc;
    private final LocalDateTime now = LocalDateTime.parse("2026-12-14T16:00");
    private final OpportunityRepository repository = new OpportunityRepository();

    @BeforeEach
    void setup() {
        SQLiteDataSource db = new SQLiteDataSource();
        db.setUrl("jdbc:sqlite:" + temp.resolve("research.db"));
        jdbc = new JdbcTemplate(db);
        var migration = new ReactionSchemaMigrator();
        ReflectionTestUtils.setField(migration, "jdbcTemplate", jdbc);
        ReflectionTestUtils.setField(migration, "transactionManager", new DataSourceTransactionManager(db));
        migration.afterPropertiesSet();
        var queries = new ReactionEventQueryRepository();
        ReflectionTestUtils.setField(queries, "jdbcTemplate", jdbc);
        ReflectionTestUtils.setField(repository, "eventQueries", queries);
        ReflectionTestUtils.setField(repository, "jdbcTemplate", jdbc);
        jdbc.execute("CREATE TABLE instrument(id,market,code,type)");
        jdbc.execute("CREATE TABLE watchlist_item(id,instrument_id)");
        jdbc.execute("CREATE TABLE stock_discovery_run(id,business_date,as_of_date,completed_at,status)");
        jdbc.execute("CREATE TABLE stock_discovery_candidate(id,run_id,instrument_code,lightweight_rank,admitted,sector_codes_json)");
        jdbc.execute("CREATE TABLE sector_rotation_snapshot(id,business_date,calculated_at,quality_status)");
        jdbc.execute("CREATE TABLE sector_rotation_item(id,snapshot_id,sector_code,sector_name,item_json)");
        jdbc.execute("CREATE TABLE financial_report(id,instrument_id,scope,quality_status,period_end,published_at)");
        jdbc.execute("CREATE TABLE financial_metric(report_id,metric_code,unit,value,quality_status)");
        jdbc.execute("CREATE TABLE market_capital_flow_snapshot(id,instrument_id,data_date,observed_at,retrieved_at,main_net_inflow,granularity,quality_status)");
    }

    @Test
    void limitsHistoryToKnownSubjectsAndFlagsOnlyAlreadyRegisteredCompanions() {
        event("signal", "600001.SH", "CONTRACT_SIGNED", "2026-12-14T08:00");
        event("follow", "600001.SH", "DIRECT_COMPANY_ACTION", "2026-12-14T10:00");
        event("target", "600002.SH", "CONTRACT_SIGNED", "2026-12-14T15:50");
        event("future", "600003.SH", "CONTRACT_SIGNED", "2026-12-14T17:00");
        jdbc.execute("""
                UPDATE investment_reaction_sample SET calculation_json='{"firstSession":"2026-12-14",
                "benchmarkCode":"000300.SH","adjustment":"QFQ","windows":[
                {"sessions":1,"status":"READY","endDate":"2026-12-14","stockReturnPct":8,"benchmarkReturnPct":2},
                {"sessions":3,"status":"READY","endDate":"2026-12-16","stockReturnPct":7,"benchmarkReturnPct":3}]}'
                """);
        var kind = com.finscope.common.enums.investmentobservation.ReactionEventSubtype.CONTRACT_SIGNED;
        var calc = new com.finscope.domain.investmentobservation.OpportunityStudyCalculator(3, kind, now, 3, 20, false, true);
        var rows = repository.earlier(calc, "target", null);
        assertEquals(1, rows.size());
        assertFalse(rows.getFirst().mixed());
        assertFalse(rows.getFirst().failed());
        assertEquals(7d, rows.getFirst().exitStock());
        assertEquals(1, calc.calculate(rows).pending());
        var afternoon = new com.finscope.domain.investmentobservation.OpportunityStudyCalculator(3, kind, now, 3, 20, true, true);
        assertTrue(repository.earlier(afternoon, "target", null).getFirst().mixed());
        jdbc.update("UPDATE investment_reaction_sample SET case_key='same' WHERE source_identity='signal'");
        assertTrue(repository.earlier(calc, "target", "same").isEmpty());
    }

    private void event(String key, String code, String subtype, String time) {
        jdbc.update("""
                INSERT INTO investment_reaction_sample(source_identity,instrument_code,state,case_subtype,
                    registered_at,snapshot_json,calculation_json)
                VALUES(?,?,'OBSERVING',?, ?,json_object('title','甲公司：签订合同','instrumentName','甲公司',
                    'publishedAt',?,'firstCapturedAt',?), '{"firstSession":"2026-12-14"}')
                """, key, code, subtype, time, time, time);
    }

    @Test
    void matchesDatedEvidenceOnceAndIgnoresFutureUnavailableOrUnrelatedRecords() {
        event("a", "600001.SH", "CONTRACT_SIGNED", "2026-12-14T08:00");
        event("b", "600001.SH", "DIRECT_COMPANY_ACTION", "2026-12-14T10:00");
        event("c", "600001.SH", "CONTRACT_SIGNED", "2026-12-14T17:00");
        event("d", "600001.SZ", "DIRECT_COMPANY_ACTION", "2026-12-14T10:00");
        jdbc.execute("INSERT INTO instrument VALUES(1,'SH','600001','STOCK')");
        jdbc.execute("INSERT INTO watchlist_item VALUES(1,1)");
        jdbc.execute("INSERT INTO stock_discovery_run VALUES(1,'2026-12-11','2026-12-11','2026-12-11T15:50','SUCCEEDED'),"
                + "(2,'2026-12-14','2026-12-14','2026-12-14T16:20','SUCCEEDED')");
        jdbc.execute("""
                INSERT INTO stock_discovery_candidate VALUES(1,1,'600001.SH',7,1,'["OTHER","A","B"]'),
                  (2,2,'600001.SH',2,1,'["B"]')
                """);
        jdbc.execute("INSERT INTO sector_rotation_snapshot VALUES(1,'2026-12-14','2026-12-14T15:00','READY')");
        jdbc.execute("""
                INSERT INTO sector_rotation_item VALUES(1,1,'B','乙','{}'),(2,1,'A','甲','{"return5d":2.5}')
                """);
        jdbc.execute("INSERT INTO financial_report VALUES(1,1,'CONSOLIDATED','FRESH','2026-09-30','2026-10-30T17:00')");
        jdbc.execute("INSERT INTO financial_metric VALUES(1,'REVENUE_YOY','%','-5.2','FRESH'),"
                + "(1,'NET_PROFIT_PARENT_YOY','%','20.6','PARTIAL')");
        jdbc.execute("INSERT INTO market_capital_flow_snapshot VALUES(1,1,'2026-12-11','2026-12-11','2026-12-11',0,'DAY_1','COMPLETE'),"
                + "(2,1,'2026-12-14','2026-12-14','2026-12-14T17:30',225,'DAY_1','COMPLETE')");
        var result = repository.discover(now.toLocalDate(), now);
        assertEquals(2, result.leads().size());
        var lead = result.leads().getFirst();
        assertEquals(2L, lead.id());
        assertEquals(2, lead.sameWindow());
        assertTrue(lead.watched());
        assertEquals("甲", lead.sector().name());
        assertEquals(2.5, lead.sector().return5d());
        assertEquals(7, lead.scan().rank());
        assertEquals(-5.2, lead.accounts().revenueGrowth());
        assertNull(lead.accounts().profitGrowth());
        assertEquals(0, lead.flow().netInflow());
        assertFalse(result.truncated());
    }

    @Test
    void keepsUnpricedSubjectsWithoutInventingMarketOrFinancialEvidence() {
        event("a", "600001.SH", "CONTRACT_SIGNED", "2026-12-14T08:00");
        event("b", "600002.SH", "CONTRACT_SIGNED", "2026-12-14T09:00");
        event("c", "600003.SH", "POLICY_BUSINESS_SCOPE", "2026-12-14T10:00");
        jdbc.execute("UPDATE investment_reaction_sample SET excluded=1 WHERE source_identity='b'");
        var result = repository.discover(now.toLocalDate(), now);
        assertEquals(1, result.leads().size());
        var lead = result.leads().getFirst();
        assertNull(lead.sector());
        assertNull(lead.relativePp());
        assertNull(lead.flow());
        assertNull(lead.accounts());
        assertFalse(lead.watched());
        assertEquals(result, repository.discover(now.toLocalDate(), now));
    }
}
