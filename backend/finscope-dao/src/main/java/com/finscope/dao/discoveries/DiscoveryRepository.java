package com.finscope.dao.discoveries;

import com.finscope.domain.discoveries.DiscoveryTape.IndustryDay;
import com.finscope.domain.discoveries.DiscoveryTape.Seat;
import com.finscope.domain.discoveries.DiscoveryTopic.Story;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import javax.annotation.Resource;
import java.util.List;
import java.util.Map;

@Repository("marketDiscoveryEvidenceRepository")
public class DiscoveryRepository {
    @Resource
    private JdbcTemplate jdbc;

    public List<Map<String, Object>> breadth() {
        return jdbc.queryForList("""
                SELECT business_date AS day, snapshot_json AS payload FROM market_breadth_snapshot
                WHERE quality_status = 'FRESH_PRIMARY' ORDER BY business_date DESC LIMIT 252
                """);
    }

    public List<Map<String, Object>> series() {
        return jdbc.queryForList("""
                SELECT scope_key AS symbol, payload_json AS payload FROM market_data_snapshot
                WHERE capability='GLOBAL_MARKET_SERIES' ORDER BY scope_key LIMIT 64
                """);
    }

    public List<IndustryDay> sectors() {
        return jdbc.query("""
                WITH dates AS (SELECT id, business_date FROM sector_rotation_snapshot
                    WHERE quality_status='READY' ORDER BY business_date DESC LIMIT 65)
                SELECT s.business_date,i.sector_code,i.sector_name,
                    json_extract(i.item_json,'$.return1d'), json_extract(i.item_json,'$.return5d'),
                    json_extract(i.item_json,'$.return20d'), json_extract(i.item_json,'$.mainNetInflow'),
                    json_extract(i.item_json,'$.breadthRatio')
                FROM dates s JOIN sector_rotation_item i ON s.id=i.snapshot_id
                WHERE json_valid(i.item_json) ORDER BY s.business_date DESC, i.sector_code LIMIT 10000
                """, (rs, n) -> new IndustryDay(rs.getString(1), rs.getString(2), rs.getString(3),
                number(rs.getObject(4)), number(rs.getObject(5)), number(rs.getObject(6)),
                number(rs.getObject(7)), number(rs.getObject(8))));
    }

    private static Double number(Object value) {
        return value instanceof Number n && Double.isFinite(n.doubleValue()) ? n.doubleValue() : null;
    }

    public List<Seat> institutionalSeats() {
        return jdbc.query("""
                WITH records AS (SELECT *,row_number() OVER (
                    PARTITION BY instrument_id,trade_date,provider_code,external_id
                    ORDER BY retrieved_at DESC,id DESC) AS latest FROM market_dragon_tiger_record)
                SELECT r.trade_date, i.code,i.name,r.reason,s.direction,s.rank,s.seat_name,s.net_amount,r.change_rate
                FROM records r JOIN market_dragon_tiger_seat s ON r.id=s.record_id
                JOIN instrument i ON r.instrument_id=i.id
                WHERE r.latest=1 AND r.quality_status='COMPLETE' AND s.institutional=1
                ORDER BY r.trade_date DESC,r.id DESC,s.direction,s.rank LIMIT 300
                """, (rs, n) -> new Seat(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                rs.getString(5), rs.getInt(6), rs.getString(7), rs.getString(8), rs.getString(9)));
    }

    public List<Story> industryNews(String start, String through) {
        return jdbc.query("""
                SELECT published_at,title,substr(content,1,200),source_name,url FROM news_report
                WHERE published_at>=? AND published_at<=? AND (title LIKE '%铜库存%'
                    OR title LIKE '%MMLC电池级碳酸锂%' OR title LIKE '%波罗的海干散货运价指数%')
                ORDER BY published_at DESC,arrival_sequence DESC LIMIT 2000
                """, (rs, n) -> new Story(rs.getString(1), rs.getString(2), rs.getString(3),
                rs.getString(4), rs.getString(5)), start, through);
    }

    public List<Story> headlines(String start, String through, int limit) {
        return jdbc.query("""
                SELECT published_at,title,substr(content,1,200),source_name,url FROM news_report
                WHERE published_at>=? AND published_at<=? AND title<>''
                ORDER BY published_at DESC, arrival_sequence DESC LIMIT ?
                """, (rs, n) -> new Story(rs.getString(1), rs.getString(2), rs.getString(3),
                rs.getString(4), rs.getString(5)), start, through, limit);
    }
}
