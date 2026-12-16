package com.finscope.dao.marketlive;

import com.finscope.domain.marketlive.LivePanel.Breadth;
import org.springframework.beans.factory.InitializingBean;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.support.TransactionTemplate;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalDate;
import java.util.HashMap;
import java.util.Map;

@Repository
public class LiveObservationRepository implements InitializingBean {
    @Value("${finscope.data-root:../data}")
    private String dataRoot;
    private JdbcTemplate db;
    private TransactionTemplate write;

    @Override
    public void afterPropertiesSet() throws Exception {
        var path = Files.createDirectories(Path.of(dataRoot)).resolve("pulse.db");
        var source = new DriverManagerDataSource("jdbc:sqlite:" + path + "?busy_timeout=3000");
        db = new JdbcTemplate(source);
        write = new TransactionTemplate(new DataSourceTransactionManager(source));
        db.execute("""
                CREATE TABLE IF NOT EXISTS breadth (
                day INTEGER, minute INTEGER, code INTEGER, up INTEGER, down INTEGER, daily REAL, second INTEGER,
                PRIMARY KEY(day,minute,code)) WITHOUT ROWID
                """);
    }

    public Map<Integer, Map<String, Breadth>> history(LocalDate day) {
        Map<Integer, Map<String, Breadth>> result = new HashMap<>();
        db.query("SELECT minute,code,up,down,daily,second FROM breadth WHERE day=? ORDER BY minute,code", rs -> {
            result.computeIfAbsent(rs.getInt(1), key -> new HashMap<>()).put("bk_" + rs.getInt(2),
                    new Breadth(rs.getInt(3), rs.getInt(4), rs.getDouble(5), rs.getInt(6)));
        }, day.toEpochDay());
        return result;
    }

    public void capture(LocalDate day, int minute, Map<String, Breadth> rows) {
        if (rows.isEmpty()) {
            return;
        }
        write.executeWithoutResult(status -> {
            db.update("DELETE FROM breadth WHERE day<?", day.toEpochDay());
            db.batchUpdate("INSERT INTO breadth VALUES(?,?,?,?,?,?,?) ON CONFLICT(day,minute,code) DO NOTHING",
                    rows.entrySet(), 128, (ps, entry) -> {
                        var row = entry.getValue();
                        ps.setLong(1, day.toEpochDay());
                        ps.setInt(2, minute);
                        ps.setInt(3, Integer.parseInt(entry.getKey().substring(3)));
                        ps.setInt(4, row.up());
                        ps.setInt(5, row.down());
                        ps.setDouble(6, row.daily());
                        ps.setInt(7, row.second());
                    });
        });
    }
}
