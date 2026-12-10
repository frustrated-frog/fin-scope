package com.finscope.dao.config;

import org.springframework.beans.factory.InitializingBean;
import org.springframework.context.annotation.DependsOn;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import javax.annotation.Resource;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;

@Component
@DependsOn("databaseInitializer")
public class TopicLearningSchemaMigrator implements InitializingBean {
    // Existing databases have already applied these shared columns under version 1.
    private static final int VERSION_1 = 1;
    private static final String VERSION_1_DESCRIPTION =
            "topic and learning task legacy schema migration";

    @Resource
    private JdbcTemplate jdbcTemplate;

    @Resource
    private PlatformTransactionManager transactionManager;

    @Override
    public void afterPropertiesSet() {
        migrate();
    }

    public void migrate() {
        createMigrationLedger();
        new TransactionTemplate(transactionManager).executeWithoutResult(status -> {
            if (isApplied(VERSION_1)) {
                return;
            }
            applyVersion1();
            jdbcTemplate.update(
                    "INSERT INTO schema_migration(version,description,applied_at) VALUES(?,?,?)",
                    VERSION_1,
                    VERSION_1_DESCRIPTION,
                    LocalDateTime.now().toString()
            );
        });
    }

    private void createMigrationLedger() {
        jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS schema_migration (" +
                "version INTEGER PRIMARY KEY," +
                "description TEXT NOT NULL," +
                "applied_at TEXT NOT NULL)");
    }

    private boolean isApplied(int version) {
        Integer count = jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM schema_migration WHERE version=?",
                Integer.class,
                version
        );
        return count != null && count > 0;
    }

    private void applyVersion1() {
        addTopicColumns();
        addLearningTaskColumns();
        migrateLegacyValues();
    }

    private void addTopicColumns() {
        addColumnIfMissing("topic", "lifecycle_status",
                "TEXT NOT NULL DEFAULT 'ACTIVE'");
        addColumnIfMissing("topic", "mastery_status",
                "TEXT NOT NULL DEFAULT 'EXPLORING'");
        addColumnIfMissing("topic", "revision",
                "INTEGER NOT NULL DEFAULT 0");
    }

    private void addLearningTaskColumns() {
        addColumnIfMissing("learning_task", "topic_id",
                "INTEGER REFERENCES topic(id) ON DELETE SET NULL");
        addColumnIfMissing("learning_task", "origin",
                "TEXT NOT NULL DEFAULT 'AGENT'");
        addColumnIfMissing("learning_task", "task_key", "TEXT");
        addColumnIfMissing("learning_task", "priority",
                "INTEGER NOT NULL DEFAULT 50");
        addColumnIfMissing("learning_task", "accepted_at", "TEXT");
        addColumnIfMissing("learning_task", "dismissed_reason", "TEXT");
        addColumnIfMissing("learning_task", "completion_mode", "TEXT");
        addColumnIfMissing("learning_task", "revision",
                "INTEGER NOT NULL DEFAULT 0");

        jdbcTemplate.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_learning_task_event_key " +
                "ON learning_task(event_id,task_key) WHERE task_key IS NOT NULL");
    }

    private void migrateLegacyValues() {
        jdbcTemplate.update("UPDATE topic SET " +
                "lifecycle_status='ACTIVE'," +
                "mastery_status=CASE status " +
                "WHEN 'LEARNING' THEN 'BUILDING' " +
                "WHEN 'REVIEWING' THEN 'REVIEWING' " +
                "WHEN 'MATURE' THEN 'MATURE' " +
                "ELSE 'EXPLORING' END");

        jdbcTemplate.update("UPDATE learning_task SET status=CASE status " +
                "WHEN 'TODO' THEN 'SUGGESTED' " +
                "WHEN 'LEARNING' THEN 'IN_PROGRESS' " +
                "WHEN 'REVIEWING' THEN 'IN_PROGRESS' " +
                "ELSE status END");
        jdbcTemplate.update("UPDATE learning_task SET completion_mode='LEGACY' " +
                "WHERE status='DONE' AND completion_mode IS NULL");
    }

    private void addColumnIfMissing(String table, String column, String definition) {
        if (!hasColumn(table, column)) {
            jdbcTemplate.execute("ALTER TABLE " + table + " ADD COLUMN " + column + " " + definition);
        }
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
