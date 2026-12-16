package com.finscope.dao.discoveries;

import com.finscope.common.enums.discoveries.IndustryIndicator;
import com.finscope.domain.discoveries.DiscoveryStudy.Event;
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
import java.util.TreeMap;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.NavigableMap;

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

    public void capture(List<Event> events, LocalDateTime seen) {
        if (events.isEmpty()) {
            return;
        }
        long minutes = seen.toEpochSecond(ZoneOffset.ofHours(8)) / 60;
        write.executeWithoutResult(status -> archive.batchUpdate("""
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
        }));
    }

    public List<Event> events() {
        return archive.query("""
                SELECT id,day,kind,name,sector,value,prior,matches,seen FROM anomaly
                ORDER BY day DESC,kind DESC,name DESC LIMIT 5000
                """, (rs, n) -> new Event(rs.getLong(1), LocalDate.ofEpochDay(rs.getLong(2)).toString(),
                rs.getString(3), rs.getString(4), rs.getString(5), rs.getDouble(6), rs.getInt(7), rs.getInt(8),
                LocalDateTime.ofEpochSecond(rs.getLong(9) * 60, 0, ZoneOffset.ofHours(8)).toString()));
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
