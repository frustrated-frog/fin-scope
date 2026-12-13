package com.finscope.dao.investmentobservation;

import com.finscope.common.enums.investmentobservation.ReactionEventSubtype;
import com.finscope.common.util.TimeUtil;
import com.finscope.domain.investmentobservation.ReactionHistoricalCase;
import org.springframework.beans.factory.InitializingBean;
import org.springframework.context.annotation.DependsOn;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import javax.annotation.Resource;
import java.time.LocalDateTime;

@Component
@DependsOn("databaseInitializer")
public class ReactionSchemaMigrator implements InitializingBean {
    private static final int VERSION = 410;
    @Resource
    private JdbcTemplate jdbcTemplate;
    @Resource
    private PlatformTransactionManager transactionManager;

    @Override
    public void afterPropertiesSet() {
        jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS schema_migration ("
                + "version INTEGER PRIMARY KEY,description TEXT NOT NULL,applied_at TEXT NOT NULL)");
        new TransactionTemplate(transactionManager).executeWithoutResult(status -> {
            Integer count = jdbcTemplate.queryForObject(
                    "SELECT COUNT(*) FROM schema_migration WHERE version=?", Integer.class, VERSION);
            if (count != null && count > 0) {
                return;
            }
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS investment_reaction_sample ("
                    + "id INTEGER PRIMARY KEY AUTOINCREMENT,major_event_id INTEGER NOT NULL,"
                    + "instrument_code TEXT NOT NULL DEFAULT '',state TEXT NOT NULL,"
                    + "snapshot_json TEXT NOT NULL,calculation_json TEXT,revision INTEGER NOT NULL DEFAULT 0,"
                    + "last_attempt_at TEXT,refresh_error TEXT,registered_at TEXT NOT NULL,completed INTEGER NOT NULL DEFAULT 0,"
                    + "UNIQUE(major_event_id,instrument_code))");
            jdbcTemplate.execute("CREATE INDEX IF NOT EXISTS idx_reaction_state_id "
                    + "ON investment_reaction_sample(state,id)");
            jdbcTemplate.update("INSERT INTO schema_migration(version,description,applied_at) VALUES(?,?,?)",
                    VERSION, "event reaction samples with immutable source snapshots", LocalDateTime.now().toString());
        });
        migrateAutomaticSources();
        migrateEventSources();
        migrateReactionChanges();
        migrateWorkspace();
        migrateHistoricalCases();
        migrateReadingIndex();
        new TransactionTemplate(transactionManager).executeWithoutResult(status -> {
            jdbcTemplate.execute("CREATE INDEX IF NOT EXISTS idx_reaction_stock_sample ON investment_reaction_sample(instrument_code,id)");
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS investment_news_checked(report_id TEXT PRIMARY KEY,signature TEXT NOT NULL)");
            if (jdbcTemplate.queryForList("PRAGMA table_info(investment_news_checked)").stream()
                    .noneMatch(row -> "context".equals(row.get("name")))) {
                jdbcTemplate.execute("ALTER TABLE investment_news_checked ADD COLUMN context TEXT");
            }
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS investment_news_profile(code TEXT PRIMARY KEY,profile_json TEXT,next_at TEXT NOT NULL)");
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS investment_news_verification(id TEXT PRIMARY KEY,call_id TEXT NOT NULL,created_at TEXT NOT NULL,verdict TEXT)");
            jdbcTemplate.execute("CREATE INDEX IF NOT EXISTS idx_news_verification_call ON investment_news_verification(call_id)");
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS investment_news_link(report_id TEXT NOT NULL,sample_id INTEGER NOT NULL,version INTEGER NOT NULL,note TEXT NOT NULL,evidence TEXT NOT NULL,PRIMARY KEY(report_id,sample_id))");
            jdbcTemplate.execute("CREATE INDEX IF NOT EXISTS idx_news_link_sample ON investment_news_link(sample_id)");
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS investment_news_withdrawn(sample_id INTEGER PRIMARY KEY)");
        });
    }

    private void migrateAutomaticSources() {
        new TransactionTemplate(transactionManager).executeWithoutResult(status -> {
            Integer count = jdbcTemplate.queryForObject(
                    "SELECT COUNT(*) FROM schema_migration WHERE version=411", Integer.class);
            if (count != null && count > 0) {
                return;
            }
            jdbcTemplate.execute("CREATE TABLE investment_reaction_sample_next ("
                    + "id INTEGER PRIMARY KEY AUTOINCREMENT,major_event_id INTEGER,source_identity TEXT NOT NULL,"
                    + "instrument_code TEXT NOT NULL DEFAULT '',state TEXT NOT NULL,"
                    + "snapshot_json TEXT NOT NULL,calculation_json TEXT,revision INTEGER NOT NULL DEFAULT 0,"
                    + "last_attempt_at TEXT,refresh_error TEXT,registered_at TEXT NOT NULL,completed INTEGER NOT NULL DEFAULT 0,"
                    + "enrichment_attempt_at TEXT,UNIQUE(source_identity,instrument_code))");
            jdbcTemplate.execute("INSERT INTO investment_reaction_sample_next SELECT id,major_event_id,"
                    + "'MAJOR_EVENT:' || major_event_id,instrument_code,state,snapshot_json,calculation_json,revision,"
                    + "last_attempt_at,refresh_error,registered_at,completed,NULL FROM investment_reaction_sample");
            jdbcTemplate.execute("DROP TABLE investment_reaction_sample");
            jdbcTemplate.execute("ALTER TABLE investment_reaction_sample_next RENAME TO investment_reaction_sample");
            jdbcTemplate.execute("CREATE INDEX idx_reaction_state_id ON investment_reaction_sample(state,id)");
            jdbcTemplate.update("INSERT INTO schema_migration(version,description,applied_at) VALUES(411,?,?)",
                    "automatic news identity independent of saved major events", LocalDateTime.now().toString());
        });
    }
    private void migrateEventSources() {
        new TransactionTemplate(transactionManager).executeWithoutResult(status -> {
            if (jdbcTemplate.queryForObject("SELECT COUNT(*) FROM schema_migration WHERE version=412", Integer.class) > 0) {
                return;
            }
            jdbcTemplate.execute("CREATE TABLE investment_reaction_source (origin_type TEXT NOT NULL,origin_key TEXT NOT NULL,"
                    + "event_key TEXT NOT NULL,title TEXT,url TEXT,published_at TEXT,captured_at TEXT,PRIMARY KEY(origin_type,origin_key))");
            jdbcTemplate.execute("CREATE INDEX idx_reaction_source_event ON investment_reaction_source(event_key)");
            jdbcTemplate.execute("INSERT OR IGNORE INTO investment_reaction_source SELECT "
                    + "json_extract(snapshot_json,'$.sourceOriginType'),json_extract(snapshot_json,'$.sourceOriginKey'),"
                    + "source_identity,json_extract(snapshot_json,'$.title'),json_extract(snapshot_json,'$.sourceUrl'),"
                    + "json_extract(snapshot_json,'$.publishedAt'),registered_at FROM investment_reaction_sample "
                    + "WHERE json_extract(snapshot_json,'$.sourceOriginType') IS NOT NULL "
                    + "AND json_extract(snapshot_json,'$.sourceOriginKey') IS NOT NULL ORDER BY id");
            jdbcTemplate.execute("ALTER TABLE investment_reaction_sample ADD COLUMN followed INTEGER NOT NULL DEFAULT 0");
            jdbcTemplate.execute("ALTER TABLE investment_reaction_sample ADD COLUMN next_attempt_at TEXT");
            jdbcTemplate.update("INSERT INTO schema_migration VALUES(412,?,?)", "stable sources and bounded observation retries", LocalDateTime.now().toString());
        });
    }

    private void migrateReactionChanges() {
        new TransactionTemplate(transactionManager).executeWithoutResult(status -> {
            if (jdbcTemplate.queryForObject("SELECT COUNT(*) FROM schema_migration WHERE version=413", Integer.class) > 0) {
                return;
            }
            jdbcTemplate.execute("CREATE TABLE investment_reaction_change (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                    + "sample_id INTEGER NOT NULL,revision INTEGER NOT NULL,event_key TEXT NOT NULL,change_type TEXT NOT NULL,"
                    + "trade_date TEXT NOT NULL,detected_at TEXT NOT NULL,summary TEXT NOT NULL,snapshot_json TEXT NOT NULL,"
                    + "UNIQUE(sample_id,revision))");
            jdbcTemplate.execute("CREATE INDEX idx_reaction_change_date ON investment_reaction_change(detected_at,id)");
            jdbcTemplate.update("INSERT INTO schema_migration VALUES(413,?,?)", "reaction history and daily changes", LocalDateTime.now().toString());
        });
    }

    private void migrateWorkspace() {
        new TransactionTemplate(transactionManager).executeWithoutResult(status -> {
            if (jdbcTemplate.queryForObject("SELECT COUNT(*) FROM schema_migration WHERE version=414", Integer.class) > 0) {
                return;
            }
            jdbcTemplate.execute("ALTER TABLE investment_reaction_sample ADD COLUMN excluded INTEGER NOT NULL DEFAULT 0");
            jdbcTemplate.execute("CREATE TABLE investment_reaction_source_version (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                    + "origin_type TEXT NOT NULL,origin_key TEXT NOT NULL,event_key TEXT NOT NULL,"
                    + "title TEXT,body TEXT,published_at TEXT,captured_at TEXT NOT NULL)");
            jdbcTemplate.execute("CREATE INDEX idx_reaction_version_source ON investment_reaction_source_version(origin_type,origin_key,id)");
            jdbcTemplate.execute("INSERT INTO investment_reaction_source_version(origin_type,origin_key,event_key,title,body,published_at,captured_at) "
                    + "SELECT o.origin_type,o.origin_key,o.event_key,o.title,"
                    + "(SELECT json_extract(s.snapshot_json,'$.summary') FROM investment_reaction_sample s WHERE s.source_identity=o.event_key ORDER BY s.id LIMIT 1),"
                    + "o.published_at,COALESCE(o.captured_at,datetime('now')) FROM investment_reaction_source o");
            // 旧线索只重排队一次，不改变身份、归档或原始快照。
            jdbcTemplate.execute("UPDATE investment_reaction_sample SET enrichment_attempt_at=NULL WHERE state='DRAFT'");
            jdbcTemplate.update("INSERT INTO schema_migration VALUES(414,?,?)", "event workspace and immutable source versions", LocalDateTime.now().toString());
        });
    }

    private void migrateHistoricalCases() {
        new TransactionTemplate(transactionManager).executeWithoutResult(status -> {
            if (jdbcTemplate.queryForObject("SELECT COUNT(*) FROM schema_migration WHERE version=415", Integer.class) > 0) {
                return;
            }
            jdbcTemplate.execute("ALTER TABLE investment_reaction_sample ADD COLUMN case_subtype TEXT");
            jdbcTemplate.execute("ALTER TABLE investment_reaction_sample ADD COLUMN case_key TEXT");
            jdbcTemplate.execute("ALTER TABLE investment_reaction_sample ADD COLUMN case_topic TEXT");
            long cursor = 0;
            while (true) {
                var rows = jdbcTemplate.query("SELECT id,instrument_code,json_extract(snapshot_json,'$.title') AS title,"
                                + "json_extract(snapshot_json,'$.summary') AS summary,json_extract(snapshot_json,'$.instrumentName') AS name,"
                                + "CASE WHEN json_type(snapshot_json,'$.publishedAt')='text' THEN json_extract(snapshot_json,'$.publishedAt') END AS published_at,"
                                + "json_extract(snapshot_json,'$.eventSubtype') AS subtype,json_extract(snapshot_json,'$.automatic') AS automatic,"
                                + "json_extract(snapshot_json,'$.ruleVersion') AS rule_version "
                                + "FROM investment_reaction_sample WHERE id>? ORDER BY id LIMIT 250", (rs, index) -> {
                    String subtype = rs.getString("subtype");
                    return new CaseMigrationRow(rs.getLong("id"), ReactionHistoricalCase.from(rs.getString("title"), rs.getString("summary"), rs.getString("name"),
                            rs.getString("instrument_code"), TimeUtil.localDateTime(rs, "published_at"),
                            subtype == null ? null : ReactionEventSubtype.valueOf(subtype), rs.getBoolean("automatic"), rs.getString("rule_version")));
                }, cursor);
                if (rows.isEmpty()) {
                    break;
                }
                jdbcTemplate.batchUpdate("UPDATE investment_reaction_sample SET case_subtype=?,case_key=?,case_topic=? WHERE id=?",
                        rows.stream().map(row -> new Object[]{row.value().subtype().name(), row.value().key(), row.value().topicKey(), row.id()}).toList());
                cursor = rows.get(rows.size() - 1).id();
            }
            jdbcTemplate.execute("CREATE INDEX idx_reaction_case_key ON investment_reaction_sample(case_key) WHERE case_key IS NOT NULL");
            jdbcTemplate.execute("CREATE INDEX idx_reaction_case_subtype ON investment_reaction_sample(case_subtype,id)");
            jdbcTemplate.execute("CREATE INDEX idx_reaction_case_topic ON investment_reaction_sample(case_topic) WHERE case_topic IS NOT NULL");
            jdbcTemplate.update("INSERT INTO schema_migration VALUES(415,?,?)", "derived historical event cases", LocalDateTime.now().toString());
        });
    }

    /** 原始快照是唯一事实源。查询索引随同一事务维护，无需在每次翻页时解析整份公告和行情。 */
    private void migrateReadingIndex() {
        new TransactionTemplate(transactionManager).executeWithoutResult(status -> {
            if (jdbcTemplate.queryForObject("SELECT COUNT(*) FROM schema_migration WHERE version=416", Integer.class) > 0) {
                return;
            }
            jdbcTemplate.execute("""
                    CREATE VIEW reaction_projection AS
                    SELECT id,source_identity,instrument_code,state,registered_at,followed,excluded,case_key,
                        COALESCE(case_subtype,json_extract(snapshot_json,'$.eventSubtype')) AS case_subtype,
                        json_extract(snapshot_json,'$.eventType') AS event_type,
                        json_extract(snapshot_json,'$.automatic') AS automatic,
                        json_extract(snapshot_json,'$.resolutionStatus') AS resolution_status,
                        json_extract(snapshot_json,'$.instrumentName') AS stock_name,
                        json_extract(snapshot_json,'$.title') AS title,
                        json_extract(snapshot_json,'$.publishedAt') AS published_at,
                        substr(json_extract(snapshot_json,'$.relationNote'),1,120) AS relation_note,
                        refresh_error IS NOT NULL AS failed,
                        completed OR COALESCE(json_extract(calculation_json,'$.profile.windowEnded'),0) AS ended,
                        json_extract(calculation_json,'$.profile.observedSessions') AS sessions,
                        json_extract(calculation_json,'$.profile.currentRelativePp') AS relative_pp,
                        json_extract(calculation_json,'$.profile.maxDrawdownPct') AS drawdown_pct,
                        json_extract(calculation_json,'$.firstSession') AS first_session,
                        json_extract(calculation_json,'$.baselineDate') AS baseline,
                        json_extract(calculation_json,'$.windows[2].endDate') AS fifth_session,
                        CASE WHEN json_extract(calculation_json,'$.windows[0].status')='READY'
                            THEN json_extract(calculation_json,'$.windows[0].relativeReturnPp') END AS pp1,
                        CASE WHEN json_extract(calculation_json,'$.windows[1].status')='READY'
                            THEN json_extract(calculation_json,'$.windows[1].relativeReturnPp') END AS pp3,
                        CASE WHEN json_extract(calculation_json,'$.windows[2].status')='READY'
                            THEN json_extract(calculation_json,'$.windows[2].relativeReturnPp') END AS pp5
                    FROM investment_reaction_sample
                    """);
            jdbcTemplate.execute("CREATE TABLE reaction_read AS SELECT * FROM reaction_projection");
            jdbcTemplate.execute("CREATE UNIQUE INDEX reaction_read_id ON reaction_read(id)");
            jdbcTemplate.execute("CREATE INDEX reaction_read_stock ON reaction_read(instrument_code,published_at,id)");
            jdbcTemplate.execute("CREATE INDEX reaction_read_event ON reaction_read(source_identity,id)");
            jdbcTemplate.execute("CREATE INDEX reaction_read_time ON reaction_read(published_at DESC,id DESC)");
            jdbcTemplate.execute("CREATE INDEX reaction_changed_event ON investment_reaction_change(event_key,detected_at)");
            jdbcTemplate.execute("CREATE TABLE reaction_revision (id INTEGER PRIMARY KEY, revision INTEGER NOT NULL)");
            jdbcTemplate.update("INSERT INTO reaction_revision VALUES(1,1)");
            for (String operation : java.util.List.of("INSERT", "UPDATE", "DELETE")) {
                String remove = operation.equals("INSERT") ? "" : "DELETE FROM reaction_read WHERE id=old.id;";
                String insert = operation.equals("DELETE") ? "" : "INSERT INTO reaction_read SELECT * FROM reaction_projection WHERE id=new.id;";
                jdbcTemplate.execute("CREATE TRIGGER reaction_read_" + operation + " AFTER " + operation
                        + " ON investment_reaction_sample BEGIN " + remove + insert
                        + " UPDATE reaction_revision SET revision=revision+1 WHERE id=1; END");
            }
            jdbcTemplate.update("INSERT INTO schema_migration VALUES(416,?,?)", "indexed event observations", LocalDateTime.now().toString());
        });
    }

    private record CaseMigrationRow(long id, ReactionHistoricalCase value) { }

}
