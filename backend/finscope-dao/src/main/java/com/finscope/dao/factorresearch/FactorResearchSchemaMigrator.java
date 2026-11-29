package com.finscope.dao.factorresearch;

import org.springframework.beans.factory.InitializingBean;
import org.springframework.context.annotation.DependsOn;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;

/**
 * Restart-safe schema evolution for the quant factor-research persistence layer.
 */
@Component
@DependsOn("databaseInitializer")
public class FactorResearchSchemaMigrator implements InitializingBean {
    private static final int CAPITAL_FLOW_VERSION = 200;
    private static final int DATASET_PARTITION_VERSION = 201;
    private static final int DATASET_METADATA_VERSION = 202;
    private static final int RESEARCH_DRAFT_VERSION = 203;
    private static final int RESEARCH_AGENT_RUN_VERSION = 204;
    private static final int FACTOR_DIAGNOSTIC_VERSION = 205;

    private final JdbcTemplate jdbcTemplate;
    private final TransactionTemplate transactionTemplate;

    public FactorResearchSchemaMigrator(JdbcTemplate jdbcTemplate,
                                        PlatformTransactionManager transactionManager) {
        this.jdbcTemplate = jdbcTemplate;
        this.transactionTemplate = new TransactionTemplate(transactionManager);
    }

    @Override
    public void afterPropertiesSet() {
        migrate();
    }

    public void migrate() {
        createMigrationLedger();
        migrateVersion(CAPITAL_FLOW_VERSION, "quant capital-flow frozen facts", this::createCapitalFlowSchema);
        migrateVersion(DATASET_PARTITION_VERSION, "quant dataset partition manifest", this::createPartitionSchema);
        migrateVersion(DATASET_METADATA_VERSION, "quant dataset research metadata", this::upgradeDatasetSchema);
        migrateVersion(RESEARCH_DRAFT_VERSION, "capital behavior research drafts", this::createResearchDraftSchema);
        migrateVersion(RESEARCH_AGENT_RUN_VERSION, "controlled factor research agent runs", this::createResearchAgentRunSchema);
        migrateVersion(FACTOR_DIAGNOSTIC_VERSION, "factor diagnostic evidence by frozen dataset", this::createDiagnosticArchive);
    }

    private void createDiagnosticArchive() {
        jdbcTemplate.execute("""
                CREATE TABLE IF NOT EXISTS factor_diagnostic_report (
                    dataset_id INTEGER NOT NULL REFERENCES quant_dataset(id) ON DELETE CASCADE,
                    fingerprint TEXT NOT NULL, namespace TEXT NOT NULL, code TEXT NOT NULL, version TEXT NOT NULL,
                    recorded_at TEXT NOT NULL, report TEXT NOT NULL,
                    PRIMARY KEY(dataset_id, fingerprint, namespace, code, version))
                """);
    }

    private void createResearchAgentRunSchema() {
        jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS factor_research_agent_run ("
                + "id INTEGER PRIMARY KEY AUTOINCREMENT,dataset_id INTEGER NOT NULL,dataset_fingerprint TEXT NOT NULL,"
                + "factor_namespace TEXT NOT NULL,factor_code TEXT NOT NULL,factor_version TEXT NOT NULL,"
                + "research_draft_id INTEGER,question TEXT NOT NULL,status TEXT NOT NULL,plan_json TEXT NOT NULL,"
                + "allowed_tools_json TEXT NOT NULL,max_tool_calls INTEGER NOT NULL,tool_calls_used INTEGER NOT NULL DEFAULT 0,"
                + "max_llm_calls INTEGER NOT NULL,llm_calls_used INTEGER NOT NULL DEFAULT 0,max_run_seconds INTEGER NOT NULL,"
                + "evidence_json TEXT NOT NULL DEFAULT '{}',evidence_hash TEXT NOT NULL DEFAULT '',finding_json TEXT NOT NULL DEFAULT '{}',"
                + "stop_reason TEXT NOT NULL DEFAULT '',created_at TEXT NOT NULL,approved_at TEXT,completed_at TEXT,"
                + "FOREIGN KEY(dataset_id) REFERENCES quant_dataset(id),"
                + "FOREIGN KEY(research_draft_id) REFERENCES factor_research_draft(id))");
        jdbcTemplate.execute("CREATE INDEX IF NOT EXISTS idx_factor_research_agent_run_created "
                + "ON factor_research_agent_run(created_at DESC,id DESC)");
    }

    private void migrateVersion(int version, String description, Runnable migration) {
        transactionTemplate.executeWithoutResult(status -> {
            configureBusyTimeout();
            int claimed = jdbcTemplate.update(
                    "INSERT OR IGNORE INTO schema_migration(version,description,applied_at) VALUES(?,?,?)",
                    version, description, LocalDateTime.now().toString());
            if (claimed == 0) {
                return;
            }
            migration.run();
        });
    }

    private void createMigrationLedger() {
        transactionTemplate.executeWithoutResult(status -> {
            configureBusyTimeout();
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS schema_migration ("
                    + "version INTEGER PRIMARY KEY,description TEXT NOT NULL,applied_at TEXT NOT NULL)");
        });
    }

    private void configureBusyTimeout() {
        jdbcTemplate.execute("PRAGMA busy_timeout=30000");
    }

    private void createCapitalFlowSchema() {
        jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS quant_capital_flow_daily ("
                + "dataset_id INTEGER NOT NULL,"
                + "trade_date TEXT NOT NULL,"
                + "instrument_code TEXT NOT NULL,"
                + "available_at TEXT NOT NULL,"
                + "source_flow_id INTEGER NOT NULL,"
                + "provider_code TEXT NOT NULL,"
                + "main_net_inflow TEXT,"
                + "main_flow_share TEXT,"
                + "super_large_net_inflow TEXT,"
                + "large_net_inflow TEXT,"
                + "medium_net_inflow TEXT,"
                + "small_net_inflow TEXT,"
                + "turnover_rate TEXT,"
                + "amount TEXT,"
                + "quality_status TEXT NOT NULL,"
                + "source_fingerprint TEXT NOT NULL,"
                + "calculation_version TEXT NOT NULL,"
                + "PRIMARY KEY(dataset_id,trade_date,instrument_code),"
                + "FOREIGN KEY(dataset_id) REFERENCES quant_dataset(id) ON DELETE CASCADE)");
        jdbcTemplate.execute("CREATE INDEX IF NOT EXISTS idx_quant_capital_flow_code_date "
                + "ON quant_capital_flow_daily(dataset_id,instrument_code,trade_date)");
        jdbcTemplate.execute("CREATE INDEX IF NOT EXISTS idx_quant_capital_flow_date "
                + "ON quant_capital_flow_daily(dataset_id,trade_date)");
    }

    private void createPartitionSchema() {
        jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS quant_dataset_partition ("
                + "dataset_id INTEGER NOT NULL,"
                + "partition_type TEXT NOT NULL,"
                + "row_count INTEGER NOT NULL CHECK(row_count >= 0),"
                + "min_date TEXT,"
                + "max_date TEXT,"
                + "partition_fingerprint TEXT NOT NULL,"
                + "quality_status TEXT NOT NULL,"
                + "created_at TEXT NOT NULL,"
                + "CHECK((min_date IS NULL AND max_date IS NULL) OR "
                + "(min_date IS NOT NULL AND max_date IS NOT NULL AND min_date <= max_date)),"
                + "PRIMARY KEY(dataset_id,partition_type),"
                + "FOREIGN KEY(dataset_id) REFERENCES quant_dataset(id) ON DELETE CASCADE)");
    }

    private void upgradeDatasetSchema() {
        boolean datasetLevelAdded = addColumnIfMissing(
                "quant_dataset", "dataset_level", "TEXT NOT NULL DEFAULT 'LEARNING'");
        addColumnIfMissing("quant_dataset", "as_of_time", "TEXT");
        addColumnIfMissing("quant_dataset", "fingerprint_version",
                "TEXT NOT NULL DEFAULT 'quant-dataset-v1'");
        addColumnIfMissing("quant_dataset", "partition_manifest", "TEXT NOT NULL DEFAULT '[]'");

        if (datasetLevelAdded) {
            jdbcTemplate.update("UPDATE quant_dataset SET dataset_level=CASE data_kind "
                    + "WHEN 'REAL' THEN 'RESEARCH' WHEN 'LEARNING_SAMPLE' THEN 'LEARNING' "
                    + "ELSE dataset_level END");
        } else {
            jdbcTemplate.update("UPDATE quant_dataset SET dataset_level=CASE data_kind "
                    + "WHEN 'REAL' THEN 'RESEARCH' WHEN 'LEARNING_SAMPLE' THEN 'LEARNING' "
                    + "ELSE 'LEARNING' END WHERE dataset_level IS NULL OR trim(dataset_level)='' ");
        }
        jdbcTemplate.update("UPDATE quant_dataset SET fingerprint_version='quant-dataset-v1' "
                + "WHERE fingerprint_version IS NULL OR trim(fingerprint_version)=''");
        jdbcTemplate.update("UPDATE quant_dataset SET partition_manifest='[]' "
                + "WHERE partition_manifest IS NULL OR trim(partition_manifest)=''");
    }

    private void createResearchDraftSchema() {
        jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS factor_research_draft ("
                + "id INTEGER PRIMARY KEY AUTOINCREMENT,"
                + "source_type TEXT NOT NULL,"
                + "instrument_code TEXT NOT NULL,"
                + "instrument_name TEXT NOT NULL,"
                + "observed_at TEXT NOT NULL,"
                + "signal_code TEXT NOT NULL,"
                + "factor_namespace TEXT NOT NULL,"
                + "factor_code TEXT NOT NULL,"
                + "factor_version TEXT NOT NULL,"
                + "snapshot_id INTEGER NOT NULL,"
                + "snapshot_fingerprint TEXT NOT NULL,"
                + "evidence_refs_json TEXT NOT NULL,"
                + "objective_tags_json TEXT NOT NULL,"
                + "evaluation_mode TEXT NOT NULL,"
                + "status TEXT NOT NULL CHECK(status='DRAFT'),"
                + "required_next_steps_json TEXT NOT NULL,"
                + "created_at TEXT NOT NULL)");
        jdbcTemplate.execute("CREATE INDEX IF NOT EXISTS idx_factor_research_draft_created "
                + "ON factor_research_draft(created_at DESC,id DESC)");
    }

    private boolean addColumnIfMissing(String table, String column, String definition) {
        if (hasColumn(table, column)) {
            return false;
        }
        jdbcTemplate.execute("ALTER TABLE " + table + " ADD COLUMN " + column + " " + definition);
        return true;
    }

    private boolean hasColumn(String table, String column) {
        List<Map<String, Object>> columns = jdbcTemplate.queryForList("PRAGMA table_info(" + table + ")");
        for (Map<String, Object> metadata : columns) {
            if (column.equals(metadata.get("name"))) {
                return true;
            }
        }
        return false;
    }
}
