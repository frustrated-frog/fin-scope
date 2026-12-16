package com.finscope.dao.marketlive;

import com.finscope.domain.marketlive.PulseHeadline;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import javax.annotation.Resource;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.List;

import static com.finscope.common.constant.ContentConstants.PROVIDER_EASTMONEY_ANNOUNCEMENT;

@Repository
public class PulseNewsRepository {
    public static final int LIMIT = 10000;
    @Resource
    private JdbcTemplate jdbc;

    /** Read the indexed publication window, but also bound both recorded arrival times. */
    public List<PulseHeadline> firstEditions(LocalDate day, int minute) {
        String until = day.atStartOfDay().plusMinutes(minute + 1L).toString();
        return jdbc.query("""
                SELECT n.id,n.source_name,v.title,n.url,n.provider_code,n.published_at,n.first_seen_at,v.detected_at
                FROM news_report n JOIN news_report_version v ON v.report_id=n.id AND v.version=1
                WHERE COALESCE(n.published_at,n.first_seen_at)>=? AND COALESCE(n.published_at,n.first_seen_at)<?
                  AND (n.provider_code=? OR COALESCE(n.published_at,n.first_seen_at)>=?)
                  AND n.first_seen_at<? AND v.detected_at<? AND length(trim(v.title))>0
                ORDER BY COALESCE(n.published_at,n.first_seen_at) DESC,n.arrival_sequence DESC LIMIT ?
                """, (rs, row) -> {
            String published = rs.getString(6);
            return new PulseHeadline(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                    PROVIDER_EASTMONEY_ANNOUNCEMENT.equals(rs.getString(5)),
                    published == null ? null : LocalDateTime.parse(published),
                    LocalDateTime.parse(rs.getString(7)), LocalDateTime.parse(rs.getString(8)));
        }, day.minusDays(1).atTime(15, 1).toString(), until, PROVIDER_EASTMONEY_ANNOUNCEMENT,
                day.atTime(9, 0).toString(), until, until, LIMIT + 1);
    }
}
