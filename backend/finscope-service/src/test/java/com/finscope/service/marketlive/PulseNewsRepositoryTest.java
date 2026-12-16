package com.finscope.service.marketlive;

import com.finscope.dao.marketlive.PulseNewsRepository;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.context.annotation.Bean;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.test.context.junit.jupiter.SpringJUnitConfig;

import javax.annotation.Resource;
import java.nio.file.Path;
import java.time.LocalDate;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

@SpringJUnitConfig({PulseNewsRepository.class, PulseNewsRepositoryTest.Database.class})
class PulseNewsRepositoryTest {
    @TempDir
    static Path path;

    static class Database {
        @Bean
        JdbcTemplate jdbc() {
            return new JdbcTemplate(new DriverManagerDataSource("jdbc:sqlite:" + path.resolve("headlines.db")));
        }
    }

    @Resource
    private JdbcTemplate jdbc;
    @Resource
    private PulseNewsRepository repository;

    @Test
    void boundsPublicationArrivalAndVersionAndRejectsSubsequentEdits() {
        jdbc.execute("CREATE TABLE news_report(id,arrival_sequence,source_name,provider_code,published_at,first_seen_at,url)");
        jdbc.execute("CREATE TABLE news_report_version(report_id,version,detected_at,title)");
        jdbc.execute("""
                INSERT INTO news_report VALUES
                ('a',1,'甲','FLASH','2026-12-16T10:01','2026-12-16T10:02:55',NULL),
                ('b',2,'乙','FLASH','2026-12-16T10:03','2026-12-16T10:01',NULL),
                ('c',3,'丙','FLASH','2026-12-16T10:01','2026-12-16T10:01',NULL),
                ('d',4,'丁','EASTMONEY_ANNOUNCEMENT','2026-12-15T18:00','2026-12-15T19:00',NULL),
                ('e',5,'戊','FLASH','2026-12-15T18:00','2026-12-15T19:00',NULL)
                """);
        jdbc.execute("INSERT INTO news_report_version SELECT id,1,first_seen_at,id FROM news_report");
        jdbc.update("UPDATE news_report_version SET detected_at='2026-12-16T10:03' WHERE report_id='c'");
        jdbc.update("INSERT INTO news_report_version VALUES('a',2,'2026-12-16T10:03','修订标题')");
        var day = LocalDate.parse("2026-12-16");
        var first = repository.firstEditions(day, 602);
        assertEquals(List.of("a", "d"), first.stream().map(h -> h.title()).toList());
        assertTrue(first.getLast().announcement());
        var later = repository.firstEditions(day, 603);
        assertEquals(List.of("b", "c", "a", "d"), later.stream().map(h -> h.title()).toList());
        assertEquals(day.atTime(10, 3), later.getFirst().visible());
    }
}
