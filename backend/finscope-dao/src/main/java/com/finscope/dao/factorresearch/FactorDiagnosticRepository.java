package com.finscope.dao.factorresearch;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.domain.factorresearch.FactorDiagnosticReport;
import com.finscope.domain.quant.factor.FactorAnalysis;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import javax.annotation.Resource;
import java.util.List;

@Repository
public class FactorDiagnosticRepository {
    @Resource
    private JdbcTemplate jdbcTemplate;
    private final ObjectMapper mapper = new ObjectMapper();

    public void save(FactorDiagnosticReport report) {
        FactorAnalysis analysis = report.analysis();
        try {
            jdbcTemplate.update("""
                    INSERT INTO factor_diagnostic_report(dataset_id,fingerprint,namespace,code,version,recorded_at,report)
                    VALUES(?,?,?,?,?,?,?) ON CONFLICT(dataset_id,fingerprint,namespace,code,version)
                    DO UPDATE SET recorded_at=excluded.recorded_at,report=excluded.report
                    """, analysis.getDatasetId(), analysis.getDatasetFingerprint(), report.namespace(),
                    analysis.getFactorCode(), report.version(), report.recordedAt(), mapper.writeValueAsString(analysis));
        } catch (JsonProcessingException error) {
            throw new IllegalStateException("因子检验结果无法序列化", error);
        }
    }

    public List<FactorDiagnosticReport> list(long datasetId, String fingerprint) {
        return jdbcTemplate.query("""
                SELECT namespace,version,recorded_at,report FROM factor_diagnostic_report
                WHERE dataset_id=? AND fingerprint=? ORDER BY recorded_at DESC,code LIMIT 300
                """, (rs, index) -> {
            try {
                return new FactorDiagnosticReport(rs.getString("namespace"), rs.getString("version"),
                        rs.getString("recorded_at"), mapper.readValue(rs.getString("report"), FactorAnalysis.class));
            } catch (JsonProcessingException error) {
                throw new IllegalStateException("无法读取已保存的因子检验", error);
            }
        }, datasetId, fingerprint);
    }
}
