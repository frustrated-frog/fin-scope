package com.finscope.dao.discoveries;

import com.finscope.common.enums.discoveries.IndustryIndicator;
import com.finscope.domain.discoveries.DiscoveryStudy.Event;
import com.finscope.domain.discoveries.DiscoveryStudy.Outcome;
import com.finscope.domain.discoveries.DiscoveryTopic;
import com.finscope.domain.discoveries.DiscoveryTopic.Reading;
import com.finscope.domain.discoveries.DiscoveryTopic.Story;
import com.finscope.domain.discoveries.IndustryHistory.Series;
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
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.BitSet;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.NavigableMap;
import java.util.TreeMap;

import static com.finscope.dao.discoveries.DiscoveryRepository.number;

@Repository
public class IndustryArchive implements InitializingBean {
    @Value("${finscope.data-root:../data}")
    private String dataRoot;
    private JdbcTemplate archive;
    private TransactionTemplate write;

    @Override
    public void afterPropertiesSet() throws Exception {
        Path file = Files.createDirectories(Path.of(dataRoot)).resolve("industry.db");
        var source = new DriverManagerDataSource("jdbc:sqlite:" + file + "?busy_timeout=5000");
        archive = new JdbcTemplate(source);
        write = new TransactionTemplate(new DataSourceTransactionManager(source));
        archive.execute("""
                CREATE TABLE IF NOT EXISTS observation(
                    series INTEGER NOT NULL, day INTEGER NOT NULL, value REAL NOT NULL,
                    PRIMARY KEY(series,day)) WITHOUT ROWID
                """);
        archive.execute("""
                CREATE TABLE IF NOT EXISTS anomaly(
                    id INTEGER PRIMARY KEY, day INTEGER NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL,
                    sector TEXT, value REAL NOT NULL, prior INTEGER NOT NULL, matches INTEGER NOT NULL,
                    seen INTEGER NOT NULL, UNIQUE(day,kind,name))
                """);
        archive.execute("""
                CREATE TABLE IF NOT EXISTS screened(
                    series TEXT PRIMARY KEY, first_day INTEGER NOT NULL, days BLOB NOT NULL) WITHOUT ROWID
                """);
        archive.execute("""
                CREATE TABLE IF NOT EXISTS follow_up(
                    event INTEGER NOT NULL, span INTEGER NOT NULL, day INTEGER NOT NULL, a REAL NOT NULL,
                    b REAL, benchmark REAL, flow_a REAL, flow_b REAL, material REAL, stock REAL,
                    PRIMARY KEY(event,span)) WITHOUT ROWID
                """);
        archive.execute("""
                CREATE TABLE IF NOT EXISTS sector_close(
                    code INTEGER NOT NULL, day INTEGER NOT NULL, price REAL NOT NULL,
                    PRIMARY KEY(code,day)) WITHOUT ROWID
                """);
        archive.execute("""
                CREATE TABLE IF NOT EXISTS bulletin(
                    topic TEXT NOT NULL, day INTEGER NOT NULL, value REAL NOT NULL, published TEXT NOT NULL,
                    title TEXT, excerpt TEXT, source TEXT, url TEXT, PRIMARY KEY(topic,day)) WITHOUT ROWID
                """);
    }

    // In memory the bit number is the epoch day. On disk omit all days before this series started.
    public Map<String, BitSet> screened() {
        Map<String, BitSet> series = new HashMap<>();
        archive.query("SELECT series,first_day,days FROM screened", rs -> {
            var days = new BitSet();
            int first = rs.getInt(2);
            BitSet.valueOf(rs.getBytes(3)).stream().forEach(offset -> days.set(first + offset));
            series.put(rs.getString(1), days);
        });
        return series;
    }

    public int capture(List<Event> events, Map<String, BitSet> changes, LocalDateTime seen) {
        if (events.isEmpty() && changes.isEmpty()) {
            return 0;
        }
        return write.execute(status -> {
            if (!changes.isEmpty()) {
                archive.batchUpdate("INSERT INTO screened VALUES(?,?,?) ON CONFLICT(series) DO UPDATE SET " +
                        "first_day=excluded.first_day,days=excluded.days", changes.entrySet(), 500, (ps, entry) -> {
                    var days = entry.getValue();
                    int first = days.nextSetBit(0);
                    ps.setString(1, entry.getKey());
                    ps.setInt(2, first);
                    ps.setBytes(3, days.get(first, days.length()).toByteArray());
                });
            }
            return insertEvents(events, seen);
        });
    }

    private int insertEvents(List<Event> events, LocalDateTime seen) {
        if (events.isEmpty()) {
            return 0;
        }
        long minutes = seen.toEpochSecond(ZoneOffset.ofHours(8)) / 60;
        var inserted = archive.batchUpdate("""
                INSERT INTO anomaly(day,kind,name,sector,value,prior,matches,seen) VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(day,kind,name) DO NOTHING
                """, events, 500, (ps, event) -> {
            ps.setLong(1, LocalDate.parse(event.day()).toEpochDay());
            ps.setString(2, event.kind());
            ps.setString(3, event.name());
            ps.setString(4, event.sector());
            ps.setDouble(5, event.value());
            ps.setInt(6, event.prior());
            ps.setInt(7, event.matches());
            ps.setLong(8, minutes);
        });
        return Arrays.stream(inserted).flatMapToInt(Arrays::stream).sum();
    }

    public List<Event> events() {
        return archive.query("""
                SELECT id,day,kind,name,sector,value,prior,matches,seen FROM anomaly
                ORDER BY day DESC,kind DESC,name DESC LIMIT 5000
                """, (rs, n) -> new Event(rs.getLong(1), LocalDate.ofEpochDay(rs.getLong(2)).toString(),
                rs.getString(3), rs.getString(4), rs.getString(5), rs.getDouble(6), rs.getInt(7), rs.getInt(8),
                LocalDateTime.ofEpochSecond(rs.getLong(9) * 60, 0, ZoneOffset.ofHours(8)).toString()));
    }

    public List<Outcome> outcomes() {
        return archive.query("""
                SELECT event,span,day,a,b,benchmark,flow_a,flow_b,material,stock
                FROM follow_up WHERE event IN (SELECT id FROM anomaly ORDER BY day DESC,kind DESC,name DESC LIMIT 5000)
                """, (rs, n) -> new Outcome(rs.getLong(1), rs.getInt(2), LocalDate.ofEpochDay(rs.getLong(3)).toString(),
                rs.getDouble(4), number(rs.getObject(5)), number(rs.getObject(6)),
                number(rs.getObject(7)), number(rs.getObject(8)), number(rs.getObject(9)),
                number(rs.getObject(10))));
    }

    public void settle(List<Outcome> rows) {
        if (!rows.isEmpty()) {
            write.executeWithoutResult(status -> archive.batchUpdate("""
                    INSERT INTO follow_up VALUES(?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(event,span) DO UPDATE SET
                    flow_a=coalesce(flow_a,excluded.flow_a),flow_b=coalesce(flow_b,excluded.flow_b),
                    material=coalesce(material,excluded.material),stock=coalesce(stock,excluded.stock),
                    benchmark=coalesce(benchmark,excluded.benchmark) WHERE day=excluded.day
                    """, rows.stream().map(r -> new Object[]{r.eventId(), r.span(), LocalDate.parse(r.end()).toEpochDay(),
                    r.left(), r.right(), r.benchmark(), r.leftFlow(), r.rightFlow(), r.material(), r.stock()}).toList()));
        }
    }

    public void saveCloses(int code, Map<LocalDate, Double> rows) {
        write.executeWithoutResult(status -> archive.batchUpdate("""
                INSERT INTO sector_close VALUES(?,?,?) ON CONFLICT(code,day)
                DO UPDATE SET price=excluded.price WHERE price<>excluded.price
                """, rows.entrySet(), 500, (ps, entry) -> {
            ps.setInt(1, code);
            ps.setLong(2, entry.getKey().toEpochDay());
            ps.setDouble(3, entry.getValue());
        }));
    }

    public Map<Integer, NavigableMap<String, Double>> closes() {
        Map<Integer, NavigableMap<String, Double>> values = new HashMap<>();
        archive.query("SELECT code,day,price FROM sector_close ORDER BY code,day", rs -> {
            values.computeIfAbsent(rs.getInt(1), key -> new TreeMap<>())
                    .put(LocalDate.ofEpochDay(rs.getLong(2)).toString(), rs.getDouble(3));
        });
        return values;
    }

    public void save(IndustryIndicator item, NavigableMap<LocalDate, Double> rows) {
        write.executeWithoutResult(status -> archive.batchUpdate("""
                INSERT INTO observation VALUES(?,?,?) ON CONFLICT(series,day)
                DO UPDATE SET value=excluded.value WHERE value<>excluded.value
                """, rows.entrySet(), 500, (ps, entry) -> {
            ps.setInt(1, item.id);
            ps.setLong(2, entry.getKey().toEpochDay());
            ps.setDouble(3, entry.getValue());
        }));
    }

    public List<Series> history() {
        Map<Integer, Map<String, Double>> values = new HashMap<>();
        archive.query("""
                SELECT series,day,value FROM (
                    SELECT series,day,value,row_number() OVER(PARTITION BY series ORDER BY day DESC) AS pos
                    FROM observation
                ) WHERE pos<=500 ORDER BY series,day
                """, rs -> {
            values.computeIfAbsent(rs.getInt(1), key -> new LinkedHashMap<>())
                    .put(LocalDate.ofEpochDay(rs.getLong(2)).toString(), rs.getDouble(3));
        });
        List<Series> result = new ArrayList<>();
        for (var item : IndustryIndicator.values()) {
            if (values.containsKey(item.id)) {
                result.add(new Series(item.symbol, item.label, item.unit, item.sector, item.feed, values.get(item.id)));
            }
        }
        return result;
    }

    public void saveReadings(List<DiscoveryTopic> topics) {
        List<Object[]> batch = new ArrayList<>();
        for (var topic : topics) {
            for (var reading : topic.readings()) {
                var story = reading.story();
                long day = LocalDate.parse(story.published().substring(0, 10)).toEpochDay();
                batch.add(new Object[]{topic.name(), day, reading.value(), story.published(), story.title(),
                        story.excerpt(), story.source(), story.url()});
            }
        }
        if (!batch.isEmpty()) {
            write.executeWithoutResult(status -> archive.batchUpdate("""
                    INSERT INTO bulletin VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(topic,day) DO UPDATE SET
                    value=excluded.value,published=excluded.published,title=excluded.title,excerpt=excluded.excerpt,
                    source=excluded.source,url=excluded.url
                    WHERE excluded.published>published OR (excluded.published=published AND excluded.value<>value)
                    """, batch));
        }
    }

    public Map<String, List<Reading>> readings() {
        Map<String, List<Reading>> result = new HashMap<>();
        archive.query("""
                SELECT topic,value,published,title,excerpt,source,url
                FROM (SELECT topic,day,value,published,title,excerpt,source,url,
                      row_number() OVER(PARTITION BY topic ORDER BY day DESC) AS pos FROM bulletin)
                WHERE pos<=500 ORDER BY topic DESC,day DESC
                """, rs -> {
            Story story = new Story(rs.getString("published"), rs.getString("title"), rs.getString("excerpt"),
                    rs.getString("source"), rs.getString("url"));
            result.computeIfAbsent(rs.getString("topic"), key -> new ArrayList<>())
                    .add(new Reading(rs.getDouble("value"), story));
        });
        return result;
    }
}
