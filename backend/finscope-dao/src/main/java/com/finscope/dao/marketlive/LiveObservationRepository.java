package com.finscope.dao.marketlive;

import com.finscope.domain.marketlive.LivePanel.Breadth;
import com.finscope.domain.marketlive.MinuteLine;
import com.finscope.domain.marketlive.PulseHeadline.Mark;
import com.finscope.domain.marketlive.MinuteSample;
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
import java.util.List;
import java.util.HashMap;
import java.util.TreeMap;
import java.util.NavigableMap;
import java.util.Map;

@Repository
public class LiveObservationRepository implements InitializingBean {
    private static final int HISTORY_LIMIT = 30;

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
                CREATE TABLE IF NOT EXISTS pulse_day (
                day INTEGER PRIMARY KEY, payload BLOB NOT NULL)
                """);
        db.execute("""
                CREATE TABLE IF NOT EXISTS pulse_news (
                day INTEGER, code TEXT, subject TEXT, minute INTEGER NOT NULL,
                PRIMARY KEY(day,code,subject)) WITHOUT ROWID
                """);
        db.execute("""
                CREATE TABLE IF NOT EXISTS breadth (
                day INTEGER, minute INTEGER, code INTEGER, up INTEGER, down INTEGER, daily REAL, second INTEGER,
                PRIMARY KEY(day,minute,code)) WITHOUT ROWID
                """);
    }

    public void saveMarks(List<Mark> marks, boolean complete) {
        if (marks.isEmpty()) {
            return;
        }
        write.executeWithoutResult(status -> {
            // Reconcile corrected classifications only for a complete, still current closing snapshot.
            if (complete) {
                db.update("DELETE FROM pulse_news WHERE day=? AND day=(SELECT MAX(day) FROM symbol)",
                        marks.getFirst().day().toEpochDay());
            }
            db.batchUpdate("""
                    INSERT INTO pulse_news VALUES(?,?,?,?)
                    ON CONFLICT(day,code,subject) DO UPDATE SET minute=excluded.minute WHERE minute>excluded.minute
                    """, marks, 200, (ps, mark) -> {
                ps.setLong(1, mark.day().toEpochDay());
                ps.setString(2, mark.code());
                ps.setString(3, mark.subject());
                ps.setInt(4, mark.anchor());
            });
        });
    }

    public List<Mark> priorMarks(LocalDate day) {
        return db.query("""
                SELECT n.day,n.code,n.subject,n.minute FROM pulse_news n JOIN pulse_day p ON n.day=p.day
                WHERE n.day<? ORDER BY n.day DESC,n.code,n.subject LIMIT 30000
                """, (rs, i) -> new Mark(LocalDate.ofEpochDay(rs.getLong(1)),
                rs.getString(2), rs.getString(3), rs.getInt(4)), day.toEpochDay());
    }

    public LocalDate cachedDay() {
        Long day = db.queryForObject("SELECT MAX(day) FROM symbol", Long.class);
        return day == null ? null : LocalDate.ofEpochDay(day);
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

    public NavigableMap<LocalDate, Map<String, MinuteSample>> baselines(LocalDate day) {
        var result = new TreeMap<LocalDate, Map<String, MinuteSample>>();
        db.query("SELECT day,payload FROM pulse_day WHERE day<? ORDER BY day DESC LIMIT ?", rs -> {
            result.put(LocalDate.ofEpochDay(rs.getLong(1)), MinuteCodec.decode(rs.getBytes(2)));
        }, day.toEpochDay(), HISTORY_LIMIT);
        return result;
    }

    /** One serialized feed writer. Prepare compression before locking the database. */
    public void save(LocalDate day, Map<String, MinuteLine> lines, Map<String, MinuteLine> prior) {
        var headers = new ArrayList<Object[]>();
        var changes = new ArrayList<Object[]>();
        for (var line : lines.values()) {
            var old = prior.get(line.code());
            if (old == null || !day.equals(old.day()) || old.previous() != line.previous() || !old.name().equals(line.name())) {
                headers.add(new Object[]{line.code(), day.toEpochDay(), line.name(), line.previous()});
            }
            line.bars().forEach((time, bar) -> {
                if (old == null || !day.equals(old.day()) || old.previous() != line.previous()
                        || !bar.equals(old.bars().get(time))) {
                    changes.add(new Object[]{line.code(), time, bar.price(), bar.amount()});
                }
            });
        }
        if (changes.isEmpty() && headers.isEmpty()) {
            return;
        }
        Long previous = headers.isEmpty() ? null : db.queryForObject("SELECT MAX(day) FROM symbol", Long.class);
        if (previous != null && previous > day.toEpochDay()) {
            throw new IllegalStateException("分时缓存拒绝交易日回退");
        }
        byte[] block = previous != null && previous < day.toEpochDay()
                ? MinuteCodec.encode(restore(LocalDate.ofEpochDay(previous))) : null;
        write.executeWithoutResult(status -> {
            if (block != null) {
                if (db.update("INSERT INTO pulse_day VALUES(?,?)", previous, block) != 1) {
                    throw new IllegalStateException("分时历史归档未完成");
                }
                db.update("DELETE FROM pulse_day WHERE day NOT IN (SELECT day FROM pulse_day ORDER BY day DESC LIMIT ?)",
                        HISTORY_LIMIT);
                db.update("DELETE FROM pulse_news WHERE day<? AND day NOT IN (SELECT day FROM pulse_day)", day.toEpochDay());
            }
            if (!headers.isEmpty()) {
                db.update("DELETE FROM bar WHERE code IN (SELECT code FROM symbol WHERE day<>?)", day.toEpochDay());
                db.update("DELETE FROM symbol WHERE day<>?", day.toEpochDay());
                // A corrected previous close invalidates old, no longer returned minutes for this code.
                db.batchUpdate("DELETE FROM bar WHERE code IN (SELECT code FROM symbol WHERE code=? AND previous<>?)",
                        headers.stream().map(h -> new Object[]{h[0], h[3]}).toList());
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
