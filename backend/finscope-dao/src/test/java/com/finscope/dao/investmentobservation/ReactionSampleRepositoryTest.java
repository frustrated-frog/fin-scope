package com.finscope.dao.investmentobservation;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;
import com.finscope.common.enums.investmentobservation.ReactionSampleState;
import com.finscope.common.enums.investmentobservation.ReactionEventSubtype;
import com.finscope.common.enums.investmentobservation.ReactionWorkspaceView;
import com.finscope.domain.investmentobservation.ReactionCalculation;
import com.finscope.domain.investmentobservation.ReactionEventQuery;
import com.finscope.domain.investmentobservation.ReactionStockQuery;
import com.finscope.domain.investmentobservation.ReactionSample;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.sqlite.SQLiteDataSource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.test.util.ReflectionTestUtils;

import java.nio.file.Path;
import java.time.LocalDateTime;

import static org.junit.jupiter.api.Assertions.*;

class ReactionSampleRepositoryTest {
    @TempDir
    Path temp;
    private ReactionSampleRepository repository;
    private JdbcTemplate jdbc;
    private final LocalDateTime now = LocalDateTime.parse("2026-09-20T09:00:00");

    @BeforeEach
    void setup() {
        SQLiteDataSource source = new SQLiteDataSource();
        source.setUrl("jdbc:sqlite:" + temp.resolve("test.db"));
        jdbc = new JdbcTemplate(source);
        ReactionSchemaMigrator migrator = new ReactionSchemaMigrator();
        ReflectionTestUtils.setField(migrator, "jdbcTemplate", jdbc);
        ReflectionTestUtils.setField(migrator, "transactionManager", new DataSourceTransactionManager(source));
        migrator.afterPropertiesSet();
        migrator.afterPropertiesSet();
        repository = new ReactionSampleRepository();
        ReflectionTestUtils.setField(repository, "jdbcTemplate", jdbc);
        ReflectionTestUtils.setField(repository, "objectMapper", new ObjectMapper().registerModule(new JavaTimeModule()).disable(com.fasterxml.jackson.databind.SerializationFeature.WRITE_DATES_AS_TIMESTAMPS));
    }

    @Test
    void capturesSourceWhenAnotherConnectionCommitsBeforeItsFirstWrite() {
        jdbc.execute("PRAGMA journal_mode=WAL");
        jdbc.execute("CREATE TABLE concurrent_write(value INTEGER)");
        SQLiteDataSource otherSource = new SQLiteDataSource();
        otherSource.setUrl("jdbc:sqlite:" + temp.resolve("test.db"));
        JdbcTemplate other = new JdbcTemplate(otherSource);
        java.util.concurrent.atomic.AtomicBoolean committed = new java.util.concurrent.atomic.AtomicBoolean();
        Runnable concurrentWrite = () -> {
            if (committed.compareAndSet(false, true)) {
                other.update("INSERT INTO concurrent_write VALUES(1)");
            }
        };
        // 确定性重现：另一连接在旧实现读完身份后、首次写入前提交。
        JdbcTemplate interleaved = new JdbcTemplate(jdbc.getDataSource()) {
            @Override
            public <T> java.util.List<T> queryForList(String sql, Class<T> type, Object... args) {
                java.util.List<T> rows = super.queryForList(sql, type, args);
                if (sql.startsWith("SELECT source_identity")) {
                    concurrentWrite.run();
                }
                return rows;
            }

            @Override
            public int update(String sql, Object... args) {
                if (sql.startsWith("INSERT INTO investment_reaction_source(")) {
                    concurrentWrite.run();
                }
                return super.update(sql, args);
            }
        };
        ReflectionTestUtils.setField(repository, "jdbcTemplate", interleaved);
        ReactionSample proposed = sample();
        proposed.setPublishedAt(now);
        proposed.setSourceIdentity("EVENT:concurrent");
        proposed.setSourceOriginType("NEWS_ITEM");
        proposed.setSourceOriginKey("concurrent-news");
        var transaction = new org.springframework.transaction.support.TransactionTemplate(
                new DataSourceTransactionManager(jdbc.getDataSource()));

        assertEquals(Boolean.TRUE, transaction.execute(status -> repository.captureSource(proposed)));
        assertTrue(committed.get());
        assertEquals(1, other.queryForObject("SELECT COUNT(*) FROM concurrent_write", Integer.class));
        assertEquals(1, repository.findByIdentity("EVENT:concurrent").size());
        assertEquals(1, repository.sourceVersions("EVENT:concurrent").size());
        assertEquals(Boolean.FALSE, transaction.execute(status -> repository.captureSource(proposed)));
        assertEquals(1, repository.sourceVersions("EVENT:concurrent").size());
    }

    @Test
    void migrationAndRegistrationAreIdempotentAndKeepOriginalSource() {
        ReactionSample first = repository.create(sample());
        ReactionSample duplicate = sample();
        duplicate.setTitle("later source edit");
        assertEquals(first.getId(), repository.create(duplicate).getId());
        assertEquals("contract", repository.findById(first.getId()).orElseThrow().getTitle());
        assertEquals(1, repository.list(null, 0, 100).size());
        assertEquals(1, jdbc.queryForObject("SELECT count(*) FROM schema_migration WHERE version=410", Integer.class));
        assertTrue(repository.list(null, first.getId(), 100).isEmpty());
    }

    @Test
    void confirmationAndRefreshUseRevisionAndFailedRefreshKeepsLastSuccess() {
        ReactionSample saved = repository.create(sample());
        saved.setInstrumentCode("600519.SH");
        assertTrue(repository.confirm(saved, 0));
        assertFalse(repository.confirm(saved, 0));
        ReactionCalculation calculation = new ReactionCalculation();
        calculation.setCalculatedAt(now);
        assertTrue(repository.saveCalculation(saved.getId(), 1, calculation, now));
        assertTrue(repository.saveFailure(saved.getId(), 2, "market unavailable", now.plusHours(1)));
        ReactionSample failed = repository.findById(saved.getId()).orElseThrow();
        assertEquals(now, failed.getCalculation().getCalculatedAt());
        assertEquals("market unavailable", failed.getRefreshError());
        assertTrue(repository.changeState(saved.getId(), 3, ReactionSampleState.ARCHIVED));
        assertFalse(repository.saveCalculation(saved.getId(), 4, calculation, now));
        assertTrue(repository.changeState(saved.getId(), 4, ReactionSampleState.OBSERVING));
        assertEquals(1, repository.list(ReactionSampleState.OBSERVING, 0, 10).size());
    }

    @Test
    void endedWindowWithPermanentGapUsesDailyRetryThenStops() {
        ReactionSample sample = sample();
        sample.setState(ReactionSampleState.OBSERVING);
        sample = repository.create(sample);
        ReactionCalculation calculation = new ReactionCalculation();
        var window = new com.finscope.domain.investmentobservation.ReactionWindow();
        window.setSessions(5);
        window.setEndDate(now.toLocalDate().minusDays(1));
        window.setStatus(com.finscope.common.enums.investmentobservation.ReactionWindowStatus.MISSING_DATA);
        calculation.setWindows(java.util.List.of(window));
        assertTrue(repository.saveCalculation(sample.getId(), 0, calculation, now));
        assertTrue(repository.findDue(now.plusHours(2), 20).isEmpty());
        assertEquals(1, repository.findDue(now.plusDays(2), 20).size());
        assertTrue(repository.saveCalculation(sample.getId(), 1, calculation, now.plusDays(7)));
        assertTrue(repository.findDue(now.plusDays(30), 20).isEmpty());
    }

    @Test
    void changesAreIdempotentAndSameDayPriceRevisionIsACorrection() {
        ReactionSample sample = sample();
        sample.setState(ReactionSampleState.OBSERVING);
        sample = repository.create(sample);
        ReactionCalculation calculation = new ReactionCalculation();
        var point = new com.finscope.domain.investmentobservation.ReactionPoint();
        point.setSession(1);
        point.setTradeDate(now.toLocalDate());
        point.setStockReturnPct(java.math.BigDecimal.ONE);
        point.setStatus(com.finscope.common.enums.investmentobservation.ReactionWindowStatus.READY);
        calculation.setPoints(java.util.List.of(point));
        assertTrue(repository.saveCalculation(sample.getId(), 0, calculation, now));
        assertTrue(repository.saveCalculation(sample.getId(), 1, calculation, now.plusMinutes(20)));
        assertEquals(1, repository.changes(now.toLocalDate(), Long.MAX_VALUE, 100).size());
        point.setStockReturnPct(java.math.BigDecimal.TEN);
        assertTrue(repository.saveCalculation(sample.getId(), 2, calculation, now.plusMinutes(40)));
        var changes = repository.changes(now.toLocalDate(), Long.MAX_VALUE, 100);
        assertEquals(2, changes.size());
        assertEquals(com.finscope.common.enums.investmentobservation.ReactionChangeType.DATA_CORRECTION, changes.get(0).getChangeType());
        assertFalse(repository.saveCalculation(sample.getId(), 2, calculation, now));
        assertEquals(2, repository.changes(now.toLocalDate(), Long.MAX_VALUE, 100).size());
        assertTrue(repository.followEvent(sample.getSourceIdentity(), true));
        assertEquals(1, repository.followed(Long.MAX_VALUE, 100).size());
    }

    @Test
    void permanentProviderFailureStopsAutomaticAttemptsButKeepsManualRefreshPossible() {
        var sample = sample();
        sample.setState(ReactionSampleState.OBSERVING);
        sample.setPublishedAt(now.minusDays(30));
        var saved = repository.create(sample);
        assertTrue(repository.saveFailure(saved.getId(), 0, "provider unavailable", now));
        assertTrue(repository.findDue(now.plusDays(1), 20).isEmpty());
        assertTrue(repository.saveCalculation(saved.getId(), 1, new ReactionCalculation(), now.plusDays(1)));
    }

    @Test
    void newChannelReusesLegacyEventIdentityAndDoesNotCreateAnotherSample() {
        var original = sample();
        original.setPublishedAt(now);
        original.setSourceIdentity("NEWS:legacy");
        original.setState(ReactionSampleState.OBSERVING);
        original.setInstrumentCode("600519.SH");
        var saved = repository.create(original);
        var incoming = sample();
        incoming.setPublishedAt(now.plusMinutes(10));
        incoming.setSourceIdentity("EVENT:new-rule-hash");
        incoming.setSourceOriginType("RADAR_SIGNAL");
        incoming.setSourceOriginKey("another-provider:5");
        assertFalse(repository.captureSource(incoming));
        assertEquals(1, repository.list(null, 0, 100).size());
        assertEquals(saved.getId(), repository.findByIdentity("NEWS:legacy").get(0).getId());
        assertEquals(1, repository.sources("NEWS:legacy").size());
    }

    private ReactionSample sample() {
        ReactionSample sample = new ReactionSample();
        sample.setMajorEventId(5L);
        sample.setTitle("contract");
        sample.setSourceOriginType("NEWS_ITEM");
        sample.setSourceOriginKey("news:5");
        sample.setRegisteredAt(now);
        sample.setFirstCapturedAt(now.minusDays(2));
        return sample;
    }
    @Test
    void eventPaginationSearchAndCountsCoverBeyondOneHundredSamples() {
        for (int i = 0; i < 125; i++) {
            ReactionSample item = sample();
            item.setSourceIdentity("EVENT:" + i);
            item.setInstrumentCode("600519.SH");
            item.setState(i == 0 ? ReactionSampleState.ARCHIVED : ReactionSampleState.OBSERVING);
            item.setTitle(i == 0 ? "最早的归档合同" : "合同" + i);
            repository.create(item);
        }
        var queries = new ReactionEventQueryRepository();
        ReflectionTestUtils.setField(queries, "jdbcTemplate", jdbc);
        ReflectionTestUtils.setField(queries, "samples", repository);
        var query = new com.finscope.domain.investmentobservation.ReactionEventQuery();
        var first = queries.query(query);
        assertEquals(124, first.getTotal());
        assertEquals(20, first.getItems().size());
        assertEquals(1L, first.getCounts().get("HISTORY"));
        query.setPage(7);
        assertEquals(4, queries.query(query).getItems().size());
        query.setPage(1);
        query.setView(com.finscope.common.enums.investmentobservation.ReactionWorkspaceView.HISTORY);
        query.setQuery("最早的");
        assertEquals("最早的归档合同", queries.query(query).getItems().get(0).getTitle());
        ReactionSample peer = sample();
        peer.setSourceIdentity("EVENT:0");
        peer.setInstrumentCode("000001.SZ");
        peer.setState(ReactionSampleState.ARCHIVED);
        peer.setTitle("最早的归档合同");
        repository.create(peer);
        query.setAnchor(Long.MAX_VALUE);
        var grouped = queries.query(query);
        assertEquals(1, grouped.getTotal());
        assertEquals(2, grouped.getStockCounts().get("EVENT:0"));
    }

    @Test
    void promotionKeepsOriginalLinkAndVersionsDoNotOverwriteObservedFacts() {
        ReactionSample proposed = sample();
        proposed.setSourceIdentity("EVENT:stable");
        proposed.setSourceOriginType("NEWS_ITEM");
        proposed.setSourceOriginKey("news-1");
        proposed.setAutomatic(true);
        proposed.setTitle("初始合同");
        proposed.setSummary("初始材料");
        repository.captureSource(proposed);
        ReactionSample draft = repository.findByIdentity("EVENT:stable").get(0);
        long originalId = draft.getId();
        proposed.setTitle("贵州茅台签订合同");
        proposed.setSummary("补全后的公司材料");
        repository.captureSource(proposed);
        draft = repository.findById(originalId).orElseThrow();
        assertEquals(proposed.getTitle(), draft.getTitle());
        assertEquals(2, repository.sourceVersions("EVENT:stable").size());
        repository.captureSource(proposed);
        assertEquals(2, repository.sourceVersions("EVENT:stable").size());
        ReactionSample resolved = sample();
        resolved.setSourceIdentity("EVENT:stable");
        resolved.setTitle(draft.getTitle());
        resolved.setInstrumentCode("600519.SH");
        resolved.setState(ReactionSampleState.OBSERVING);
        assertTrue(repository.promoteDraft(draft, java.util.List.of(resolved)));
        assertEquals("600519.SH", repository.findById(originalId).orElseThrow().getInstrumentCode());
        proposed.setTitle("贵州茅台终止合同");
        repository.captureSource(proposed);
        assertEquals("贵州茅台签订合同", repository.findById(originalId).orElseThrow().getTitle());
        assertEquals(3, repository.sourceVersions("EVENT:stable").size());
        ReactionSample observed = repository.findById(originalId).orElseThrow();
        assertTrue(repository.exclude(originalId, observed.getRevision(), true));
        assertTrue(repository.findDue(now.plusDays(1), 20).isEmpty());
    }

    @Test
    void historicalSearchGroupsSameDisclosureBeforeFilteringAndKeepsSourceVersions() {
        var earlier = historicalReport("a", "行云科技：前三季度净利润为2.69亿元 同比扭亏为盈", now);
        var later = historicalReport("b", "行云科技：2026年第三季度净利润2.57亿元，同比增长446.52%", now.plusMinutes(7));
        var forecast = historicalReport("c", "行云科技：预计前三季度净利润为2.69亿元", now.plusMinutes(8));
        historicalReport("d", "行云科技：前三季度净利润为2.69亿元 同比扭亏为盈", now.plusDays(1));
        var repo = new ReactionEventQueryRepository();
        ReflectionTestUtils.setField(repo, "jdbcTemplate", jdbc);
        ReflectionTestUtils.setField(repo, "samples", repository);
        var query = new ReactionEventQuery();
        query.setView(ReactionWorkspaceView.HISTORY);
        assertEquals(3, repo.query(query).getTotal());
        query.setEventSubtype(ReactionEventSubtype.EARNINGS_REPORT);
        assertEquals(2, repo.query(query).getTotal());
        query.setQuery("446.52%");
        var search = repo.query(query);
        assertEquals(1, search.getTotal());
        var representative = search.getItems().get(0);
        assertEquals(earlier.getSourceIdentity(), representative.getSourceIdentity());
        assertEquals(ReactionEventSubtype.OPERATING_UPDATE, representative.getEventSubtype());
        assertEquals(2, search.getCaseReportCounts().get(earlier.getSourceIdentity()));
        assertEquals(later.getSourceIdentity(), repository.findByIdentity(later.getSourceIdentity()).get(0).getSourceIdentity());
        assertEquals(2, repository.sources(earlier.getSourceIdentity(), representative.getHistoricalCase().key()).size());
        assertEquals(2, repository.sourceVersions(earlier.getSourceIdentity(), representative.getHistoricalCase().key()).size());
        assertEquals(java.util.List.of(forecast.getTitle()),
                repository.relatedStages(representative.getHistoricalCase()).stream().map(stage -> stage.title()).toList());
        query.setCompanyOnly(true);
        assertEquals(0, repo.query(query).getTotal());
        query.setQuery("300209");
        assertEquals(2, repo.query(query).getTotal());
    }

    @Test
    void stockDirectoryCountsCasesAndKeepsTheSelectedStockInSharedEvents() {
        historicalReport("a", "行云科技：前三季度净利润为2.69亿元", now);
        historicalReport("b", "行云科技：2026年第三季度净利润2.57亿元", now.plusMinutes(7));
        var peer = sample();
        peer.setSourceIdentity("EVENT:a");
        peer.setInstrumentCode("600519.SH");
        peer.setInstrumentName("贵州茅台");
        peer.setState(ReactionSampleState.OBSERVING);
        peer.setTitle("同一事件的另一只股票");
        peer.setPublishedAt(now);
        repository.create(peer);
        var current = sample();
        current.setSourceIdentity("EVENT:current");
        current.setInstrumentCode("300209.SZ");
        current.setInstrumentName("行云科技");
        current.setState(ReactionSampleState.OBSERVING);
        current.setPublishedAt(now.plusDays(1));
        current.setTitle("新合同");
        repository.create(current);

        var queries = new ReactionEventQueryRepository();
        ReflectionTestUtils.setField(queries, "jdbcTemplate", jdbc);
        ReflectionTestUtils.setField(queries, "samples", repository);
        var stocks = new ReactionStockQuery();
        stocks.setSize(1);
        var directory = queries.queryStocks(stocks);
        assertEquals(2, directory.getTotal());
        var first = directory.getItems().get(0);
        assertEquals("300209.SZ", first.code());
        assertEquals(1, first.trackingCount());
        assertEquals(1, first.historyCount());
        assertEquals("新合同", first.latestTitle());
        stocks.setPage(2);
        stocks.setAnchor(directory.getAnchor());
        assertEquals("600519.SH", queries.queryStocks(stocks).getItems().get(0).code());
        stocks.setPage(1);
        stocks.setQuery("300209");
        assertEquals(1, queries.queryStocks(stocks).getTotal());
        stocks.setQuery("同一事件");
        assertEquals(0, queries.queryStocks(stocks).getTotal());

        var events = new ReactionEventQuery();
        events.setStock("300209.SZ");
        events.setView(ReactionWorkspaceView.HISTORY);
        var history = queries.query(events);
        assertEquals(1, history.getTotal());
        assertEquals("300209.SZ", history.getItems().get(0).getInstrumentCode());
        assertEquals(2, history.getCaseReportCounts().get("EVENT:a"));
        events.setStock("600519.SH");
        assertEquals(0, queries.query(events).getTotal());
        events.setView(ReactionWorkspaceView.TRACKING);
        assertEquals("600519.SH", queries.query(events).getItems().get(0).getInstrumentCode());
    }

    @Test
    void overlapsUseTheWholeWindowAndIgnoreOtherStocksDuplicatesAndExcludedCases() {
        var target = historicalReport("own", "行云科技公告", now);
        historicalReport("first", "行云科技收到问询", now.minusDays(1));
        historicalReport("last", "行云科技发布回购进展", now.plusDays(5));
        historicalReport("outside", "行云科技公布股东大会结果", now.plusDays(6));
        historicalReport("excluded", "已排除", now);
        historicalReport("other", "其他股票", now);
        jdbc.update("UPDATE investment_reaction_sample SET excluded=1 WHERE source_identity='EVENT:excluded'");
        jdbc.update("UPDATE investment_reaction_sample SET instrument_code='000001.SZ' WHERE source_identity='EVENT:other'");
        var rows = repository.overlaps(target, now.toLocalDate().minusDays(1), now.toLocalDate().plusDays(5));
        assertEquals(java.util.List.of("行云科技收到问询", "行云科技发布回购进展"),
                rows.stream().map(item -> item.title()).toList());
    }

    @Test
    void compactIndexTracksWritesAndRollbacksWithTheSourceRecord() {
        var queries = new ReactionEventQueryRepository();
        ReflectionTestUtils.setField(queries, "jdbcTemplate", jdbc);
        long initial = queries.currentRevision();
        historicalReport("stock", "本次公告", now);
        long afterInsert = queries.currentRevision();
        assertTrue(afterInsert > initial);
        assertEquals(1, queries.queryStocks(new ReactionStockQuery()).getTotal());
        var tx = new org.springframework.transaction.support.TransactionTemplate(new DataSourceTransactionManager(jdbc.getDataSource()));
        tx.executeWithoutResult(status -> {
            jdbc.update("UPDATE investment_reaction_sample SET excluded=1");
            assertEquals(0, queries.queryStocks(new ReactionStockQuery()).getTotal());
            assertTrue(queries.currentRevision() > afterInsert);
            status.setRollbackOnly();
        });
        assertEquals(afterInsert, queries.currentRevision());
        assertEquals(1, queries.queryStocks(new ReactionStockQuery()).getTotal());
        jdbc.update("DELETE FROM investment_reaction_sample");
        assertEquals(0, queries.queryStocks(new ReactionStockQuery()).getTotal());
    }

    @Test
    void boardUsesDisclosureDateAndShowsOnlyClosedReturns() {
        var board = new ReactionBoardRepository();
        var queries = new ReactionEventQueryRepository();
        ReflectionTestUtils.setField(queries, "jdbcTemplate", jdbc);
        ReflectionTestUtils.setField(board, "jdbcTemplate", jdbc);
        ReflectionTestUtils.setField(board, "eventQueries", queries);
        historicalReport("current", "行云科技:重大订单", now);
        historicalReport("previous", "旧公告", now.minusDays(1));
        var result = board.read(new com.finscope.domain.investmentobservation.ReactionBoardQuery(
                com.finscope.common.enums.investmentobservation.ReactionBoardView.DAY, now.toLocalDate(),
                null, null, "", true, 5, false, 1, 10));
        assertEquals(1, result.total());
        assertEquals(1, result.totals().dayEvents());
        assertEquals(2, result.days().size());
        assertNull(result.rows().get(0).pp5());
        assertTrue(result.movers().isEmpty());
        var history = board.read(new com.finscope.domain.investmentobservation.ReactionBoardQuery(
                com.finscope.common.enums.investmentobservation.ReactionBoardView.HISTORY, now.toLocalDate(),
                null, null, "", false, 5, false, 1, 10));
        assertTrue(history.distributions().isEmpty());
    }

    private ReactionSample historicalReport(String key, String title, LocalDateTime publishedAt) {
        var report = sample();
        report.setSourceIdentity("EVENT:" + key);
        report.setSourceOriginKey(key);
        report.setTitle(title);
        report.setInstrumentCode("300209.SZ");
        report.setInstrumentName("行云科技");
        report.setPublishedAt(publishedAt);
        report.setEventSubtype(ReactionEventSubtype.OPERATING_UPDATE);
        report.setState(ReactionSampleState.ARCHIVED);
        report.setAutomatic(true);
        assertTrue(repository.captureSource(report));
        return report;
    }

}
