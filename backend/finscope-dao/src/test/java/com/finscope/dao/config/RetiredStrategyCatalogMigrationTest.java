package com.finscope.dao.config;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.support.TransactionTemplate;

import java.nio.file.Path;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;

class RetiredStrategyCatalogMigrationTest {
    @Test
    void removesOwnedDataAndKeepsAnIndependentVersionReusedByTheCatalog(@TempDir Path dir) throws Exception {
        var dataSource = new DriverManagerDataSource("jdbc:sqlite:" + dir.resolve("test.db") + "?foreign_keys=on");
        var db = new JdbcTemplate(dataSource);
        var initializer = new DatabaseInitializer();
        ReflectionTestUtils.setField(initializer, "jdbcTemplate", db);
        ReflectionTestUtils.setField(initializer, "dataRoot", dir.toString());
        initializer.afterPropertiesSet();
        db.update("""
                INSERT INTO quant_dataset(id,name,market,universe_type,source_type,data_kind,status,created_at,updated_at)
                VALUES(1,'研究样本','CN','FROZEN','TEST','REAL','READY','2026-11-29','2026-11-29')
                """);
        db.execute("CREATE TABLE quant_catalog_source(code TEXT PRIMARY KEY)");
        db.execute("CREATE TABLE quant_strategy_candidate(id INTEGER PRIMARY KEY, source TEXT REFERENCES quant_catalog_source)");
        db.execute("CREATE TABLE quant_strategy_candidate_origin(candidate_id INTEGER REFERENCES quant_strategy_candidate, draft_id INTEGER,version_id INTEGER)");
        db.update("INSERT INTO quant_catalog_source VALUES('old')");
        db.update("INSERT INTO quant_strategy_candidate VALUES(1,'old')");
        for (int id : List.of(1, 2)) {
            db.update("INSERT INTO quant_strategy_draft(id,dataset_id,prompt,status,created_at) VALUES(?,1,'假设','VALIDATED','2026-11-29')", id);
            db.update("""
                    INSERT INTO quant_strategy_version(id,name,dataset_id,version,spec_json,strategy_fingerprint,
                    dataset_fingerprint,engine_version,source,created_at) VALUES(?,'策略',1,?,'{}',?,'ds','1',?,'2026-11-29')
                    """, id, id, "v" + id, id == 1 ? "AGENT" : "CATALOG_AGENT");
            db.update("INSERT INTO quant_experiment(id,strategy_version_id,status,engine_version,request_fingerprint,dataset_fingerprint,created_at) "
                    + "VALUES(?,?,'SUCCEEDED','1',?,'ds','2026-11-29')", id, id, "v" + id);
            db.update("INSERT INTO quant_experiment_metric(experiment_id,metric_code,metric_value) VALUES(?,'net',1)", id);
        }
        db.update("INSERT INTO quant_strategy_candidate_origin VALUES(1,2,1)");
        var migration = new RetiredStrategyCatalogMigration();
        ReflectionTestUtils.setField(migration, "jdbcTemplate", db);
        var tx = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
        tx.executeWithoutResult(status -> migration.migrate());
        tx.executeWithoutResult(status -> migration.migrate());
        for (String table : List.of("quant_strategy_draft","quant_strategy_version","quant_experiment")) {
            assertEquals(List.of(1), db.queryForList("SELECT id FROM " + table, Integer.class));
        }
        assertEquals(List.of(1), db.queryForList("SELECT experiment_id FROM quant_experiment_metric", Integer.class));
        assertEquals(0, db.queryForObject("SELECT count(*) FROM sqlite_master WHERE name IN "
                + "('quant_strategy_candidate_origin','quant_strategy_candidate','quant_catalog_source')", Integer.class));
    }
}
