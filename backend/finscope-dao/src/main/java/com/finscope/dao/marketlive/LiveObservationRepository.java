package com.finscope.dao.marketlive;

import com.finscope.domain.marketlive.LivePanel.Breadth;
import com.finscope.domain.marketlive.MinuteLine;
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
import java.util.ArrayList;
import java.util.HashMap;
import java.util.TreeMap;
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
                CREATE TABLE IF NOT EXISTS symbol (
                code TEXT PRIMARY KEY, day INTEGER NOT NULL, name TEXT NOT NULL, previous REAL NOT NULL) WITHOUT ROWID
                """);
        db.execute("""
                CREATE TABLE IF NOT EXISTS bar (
                code TEXT, minute INTEGER, price REAL NOT NULL, amount REAL,
                PRIMARY KEY(code,minute)) WITHOUT ROWID
                """);
        db.execute("""
                CREATE TABLE IF NOT EXISTS breadth (
                day INTEGER, minute INTEGER, code INTEGER, up INTEGER, down INTEGER, daily REAL, second INTEGER,
                PRIMARY KEY(day,minute,code)) WITHOUT ROWID
                """);
    }

    public Map<String, MinuteLine> restore(LocalDate day) {
        Map<String, MinuteLine> lines = new HashMap<>();
        db.query("""
                SELECT s.code,s.name,s.previous,b.minute,b.price,b.amount FROM symbol s
                JOIN bar b ON s.code=b.code WHERE s.day=? ORDER BY s.code,b.minute
                """, rs -> {
            String code = rs.getString(1);
            var line = lines.get(code);
            if (line == null) {
                line = new MinuteLine(code, rs.getString(2), day, rs.getDouble(3), new TreeMap<>());
                lines.put(code, line);
            }
            double amount = rs.getDouble(6);
            Double known = rs.wasNull() ? null : amount;
            line.bars().put(rs.getInt(4), new MinuteLine.Bar(rs.getDouble(5), known));
        }, day.toEpochDay());
        return lines;
    }

    /** Keep only one session, and write only new or revised observations. */
    public void save(LocalDate day, Map<String, MinuteLine> lines, Map<String, MinuteLine> prior) {
        var headers = new ArrayList<Object[]>();
        var changes = new ArrayList<Object[]>();
        for (var line : lines.values()) {
            var old = prior.get(line.code());
            if (old == null || !day.equals(old.day()) || old.previous() != line.previous() || !old.name().equals(line.name())) {
                headers.add(new Object[]{line.code(), day.toEpochDay(), line.name(), line.previous()});
            }
            line.bars().forEach((time, bar) -> {
                if (old == null || !day.equals(old.day()) || !bar.equals(old.bars().get(time))) {
                    changes.add(new Object[]{line.code(), time, bar.price(), bar.amount()});
                }
            });
        }
        if (changes.isEmpty() && headers.isEmpty()) {
            return;
        }
        write.executeWithoutResult(status -> {
            if (!headers.isEmpty()) {
                db.update("DELETE FROM bar WHERE code IN (SELECT code FROM symbol WHERE day<>?)", day.toEpochDay());
                db.update("DELETE FROM symbol WHERE day<>?", day.toEpochDay());
                db.batchUpdate("INSERT OR REPLACE INTO symbol VALUES(?,?,?,?)", headers);
            }
            for (int i = 0; i < changes.size(); i += 500) {
                db.batchUpdate("INSERT OR REPLACE INTO bar VALUES(?,?,?,?)",
                        changes.subList(i, Math.min(i + 500, changes.size())));
            }
        });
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
