package com.finscope.dao.config;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

import javax.annotation.Resource;
import java.util.List;

@Component
public class RetiredStrategyCatalogMigration {
    @Resource
    private JdbcTemplate jdbcTemplate;

    @Transactional(rollbackFor = Exception.class)
    public void migrate() {
        List<String> tables = jdbcTemplate.queryForList("""
                SELECT name FROM sqlite_master WHERE type='table' AND name IN
                ('quant_catalog_source','quant_strategy_candidate','quant_strategy_candidate_origin')
                """, String.class);
        if (tables.isEmpty()) {
            return;
        }
        if (tables.contains("quant_strategy_candidate_origin")) {
            jdbcTemplate.update("DELETE FROM quant_strategy_draft WHERE id IN "
                    + "(SELECT draft_id FROM quant_strategy_candidate_origin)");
        }
        // A reused version can belong to an independent experiment. Only retire versions created by the catalog.
        String ownedVersions = "SELECT id FROM quant_strategy_version WHERE source='CATALOG_AGENT'";
        String ownedExperiments = "SELECT id FROM quant_experiment WHERE strategy_version_id IN (" + ownedVersions + ")";
        for (String table : List.of("quant_experiment_metric", "quant_equity_point", "quant_trade",
                "quant_experiment_warning", "quant_experiment_year", "quant_position_snapshot",
                "quant_experiment_interpretation")) {
            jdbcTemplate.update("DELETE FROM " + table + " WHERE experiment_id IN (" + ownedExperiments + ")");
        }
        jdbcTemplate.update("DELETE FROM quant_experiment WHERE strategy_version_id IN (" + ownedVersions + ")");
        jdbcTemplate.update("DELETE FROM quant_strategy_version WHERE source='CATALOG_AGENT'");
        jdbcTemplate.execute("DROP TABLE IF EXISTS quant_strategy_candidate_origin");
        jdbcTemplate.execute("DROP TABLE IF EXISTS quant_strategy_candidate");
        jdbcTemplate.execute("DROP TABLE IF EXISTS quant_catalog_source");
    }
}
