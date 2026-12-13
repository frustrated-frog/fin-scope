package com.finscope.dao.investmentobservation;

import com.finscope.common.enums.investmentobservation.ReactionEventSubtype;
import com.finscope.domain.investmentobservation.ReactionEventPage;
import com.finscope.domain.investmentobservation.ReactionEventQuery;
import com.finscope.domain.investmentobservation.ReactionStockPage;
import com.finscope.domain.investmentobservation.ReactionStockQuery;
import com.finscope.domain.investmentobservation.ReactionStockSummary;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;
import javax.annotation.Resource;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;

/** 先按稳定事件分组，再过滤分页；数量来自完整数据库，不依赖客户端已加载记录。 */
@Repository
public class ReactionEventQueryRepository {
    @Resource
    private JdbcTemplate jdbcTemplate;
    @Resource
    private ReactionSampleRepository samples;

    public ReactionEventPage query(ReactionEventQuery query) {
        long revision = currentRevision();
        if (query.getAnchor() == Long.MAX_VALUE) {
            query.setAnchor(currentAnchor());
        }
        List<Object> params = new ArrayList<>();
        List<String> filters = new ArrayList<>();
        String today = LocalDate.now(ZoneId.of("Asia/Shanghai")).toString();
        if (query.getEventType() != null) {
            filters.add("(CASE WHEN s.case_subtype GLOB 'EARNINGS_*' THEN 'EARNINGS' "
                    + "WHEN s.case_subtype GLOB 'CONTRACT_*' THEN 'CONTRACT' ELSE s.event_type END)=?");
            params.add(query.getEventType().name());
        }
        if (query.getEventSubtype() != null) {
            filters.add("s.case_subtype=?");
            params.add(query.getEventSubtype().name());
        }
        if (!query.getQuery().isBlank()) {
            String company = "COALESCE(s.stock_name,'')";
            String text = query.isCompanyOnly() ? company : "COALESCE(s.title,'') || ' ' "
                    + "|| COALESCE((SELECT json_extract(raw.snapshot_json,'$.summary') FROM investment_reaction_sample raw WHERE raw.id=s.id),'') || ' ' || " + company;
            filters.add("(instr(lower(" + text + "),lower(?))>0 OR instr(lower(s.instrument_code),lower(?))>0)");
            params.add(query.getQuery());
            params.add(query.getQuery());
        }
        if (query.isFollowed()) {
            filters.add("s.followed=1");
        }
        if (query.isChangedToday()) {
            filters.add("EXISTS(SELECT 1 FROM investment_reaction_change c WHERE c.event_key=s.source_identity AND c.detected_at>=?)");
            params.add(today);
        }
        if (query.getResolutionStatus() != null) {
            filters.add("COALESCE(s.resolution_status,'PENDING')=?");
            params.add(query.getResolutionStatus().name());
        }
        String matches = filters.isEmpty() ? "1" : String.join(" AND ", filters);
        params.add(query.getAnchor());
        String sampleScope = "";
        if (query.getStock() != null) {
            sampleScope = " AND s.instrument_code=?";
            params.add(query.getStock());
        }
        String grouped = groupedEvents(matches, sampleScope);
        ReactionEventPage result = new ReactionEventPage();
        var counts = new LinkedHashMap<String, Long>();
        List<Object> pageParams = new ArrayList<>(params);
        boolean excludedView = query.getView() == com.finscope.common.enums.investmentobservation.ReactionWorkspaceView.EXCLUDED;
        if (!excludedView) {
            pageParams.add(query.getView().name());
        }
        pageParams.add(query.getSize());
        pageParams.add((query.getPage() - 1L) * query.getSize());
        String pageSql = grouped + ", filtered AS (SELECT * FROM events WHERE case_matches=1),"
                + " totals AS (SELECT COUNT(*) FILTER(WHERE view='TRACKING') TRACKING,"
                + "COUNT(*) FILTER(WHERE view='HISTORY') HISTORY,COUNT(*) FILTER(WHERE view='PENDING') PENDING,"
                + "COUNT(*) FILTER(WHERE invalid_count>0) EXCLUDED FROM filtered),"
                + " page AS (SELECT * FROM filtered WHERE " + (excludedView ? "invalid_count>0" : "view=?")
                + " ORDER BY case_newest DESC LIMIT ? OFFSET ?) "
                + "SELECT * FROM totals LEFT JOIN page ON 1=1 ORDER BY case_newest DESC";
        var rows = jdbcTemplate.queryForList(pageSql, pageParams.toArray());
        for (var view : com.finscope.common.enums.investmentobservation.ReactionWorkspaceView.values()) {
            counts.put(view.name(), ((Number) rows.get(0).get(view.name())).longValue());
        }
        result.setCounts(counts);
        result.setTotal(counts.get(query.getView().name()));
        var items = new ArrayList<com.finscope.domain.investmentobservation.ReactionSample>();
        var stockCounts = new LinkedHashMap<String, Integer>();
        var stockNames = new LinkedHashMap<String, String>();
        var caseReportCounts = new LinkedHashMap<String, Integer>();
        for (var row : rows) {
            String key = (String) row.get("event_key");
            if (key == null) {
                continue;
            }
            long id = ((Number) row.get(excludedView ? "invalid_representative" : "representative")).longValue();
            var representative = samples.findById(id).orElseThrow(() ->
                    new com.finscope.common.exception.BusinessException(com.finscope.common.exception.ErrorCode.DATA_INTEGRITY_ERROR));
            items.add(representative);
            stockCounts.put(key, ((Number) row.get("stock_count")).intValue());
            stockNames.put(key, (String) row.get("stock_names"));
            caseReportCounts.put(key, ((Number) row.get("report_count")).intValue());
        }
        result.setItems(items);
        result.setStockCounts(stockCounts);
        result.setStockNames(stockNames);
        result.setCaseReportCounts(caseReportCounts);
        result.setAnchor(query.getAnchor());
        result.setRevision(revision);
        var reasons = new LinkedHashMap<String, Long>();
        jdbcTemplate.query("SELECT COALESCE(resolution_status,'PENDING') AS reason,COUNT(DISTINCT source_identity) AS total "
                + "FROM reaction_read WHERE state='DRAFT' AND excluded=0 GROUP BY reason", rs -> {
            reasons.put(rs.getString("reason"), rs.getLong("total"));
        });
        result.setPendingReasons(reasons);
        var metrics = jdbcTemplate.queryForMap("SELECT COUNT(DISTINCT source_identity) AS total,"
                + "COUNT(DISTINCT CASE WHEN instrument_code<>'' THEN source_identity END) AS linked,"
                + "MIN(CASE WHEN state='DRAFT' THEN registered_at END) AS oldest "
                + "FROM reaction_read WHERE excluded=0 AND automatic=1");
        result.setAutomaticEvents(((Number) metrics.get("total")).longValue());
        result.setLinkedEvents(((Number) metrics.get("linked")).longValue());
        result.setOldestPendingAt((String) metrics.get("oldest"));
        result.setPage(query.getPage());
        result.setSize(query.getSize());
        return result;
    }

    public ReactionStockPage queryStocks(ReactionStockQuery query) {
        long revision = currentRevision();
        long anchor = query.getAnchor() == Long.MAX_VALUE ? currentAnchor() : query.getAnchor();
        List<Object> params = new ArrayList<>();
        String matches = "1";
        if (!query.getQuery().isBlank()) {
            matches = "(instr(lower(COALESCE(stock_name,'')),lower(?))>0 OR instr(lower(instrument_code),lower(?))>0)";
            params.add(query.getQuery());
            params.add(query.getQuery());
        }
        params.add(anchor);
        // 每个来源与股票的组合在原表唯一。仅历史同事项合并，按最早披露确定代表行。
        String grouped = "WITH candidates AS (SELECT id,instrument_code,COALESCE(published_at,registered_at) stamp,"
                + "(state='OBSERVING' AND ended=0) AS tracking," + matches + " AS matched,"
                + "CASE WHEN (state<>'OBSERVING' OR ended=1) AND case_key IS NOT NULL THEN case_key END AS merge_key "
                + "FROM reaction_read WHERE id<=? AND excluded=0 AND state<>'DRAFT' AND instrument_code<>''),"
                + "cases AS (SELECT instrument_code,tracking,MIN(stamp) AS stamp,MAX(matched) AS matched,"
                + "MIN(printf('%-32s%020d',stamp,id)) AS ordering FROM candidates GROUP BY instrument_code,COALESCE(merge_key,id)),"
                + "stocks AS (SELECT instrument_code,SUM(tracking) tracking_count,COUNT(*)-SUM(tracking) history_count,"
                + "CAST(substr(MAX(ordering),-20) AS INTEGER) representative,MAX(stamp) AS latest FROM cases GROUP BY instrument_code "
                + "HAVING MAX(matched)=1" + (query.isTrackingOnly() ? " AND SUM(tracking)>0" : "") + ") ";
        var result = new ReactionStockPage();
        params.add(query.getSize());
        params.add((query.getPage() - 1L) * query.getSize());
        String sql = grouped + ", page AS (SELECT * FROM stocks ORDER BY latest DESC,instrument_code LIMIT ? OFFSET ?) "
                + "SELECT totals.total,s.instrument_code,s.stock_name,p.tracking_count,p.history_count,s.published_at,"
                + "s.title,s.case_subtype,s.relation_note,s.relative_pp,s.sessions,s.failed "
                + "FROM (SELECT COUNT(*) total FROM stocks) totals LEFT JOIN page p ON 1=1 "
                + "LEFT JOIN reaction_read s ON s.id=p.representative ORDER BY p.latest DESC,p.instrument_code";
        List<ReactionStockSummary> items = new ArrayList<>();
        jdbcTemplate.query(sql, rs -> {
            result.setTotal(rs.getLong("total"));
            if (rs.getString("instrument_code") != null) {
                String subtype = rs.getString("case_subtype");
                items.add(new ReactionStockSummary(rs.getString("instrument_code"), rs.getString("stock_name"),
                        rs.getLong("tracking_count"), rs.getLong("history_count"), rs.getString("title"),
                        rs.getString("published_at"), subtype == null ? null : ReactionEventSubtype.valueOf(subtype),
                        rs.getString("relation_note"), rs.getObject("relative_pp") == null ? null : rs.getDouble("relative_pp"),
                        rs.getInt("sessions"), rs.getBoolean("failed")));
            }
        }, params.toArray());
        result.setItems(items);
        result.setAnchor(anchor);
        result.setRevision(revision);
        result.setPage(query.getPage());
        result.setSize(query.getSize());
        return result;
    }

    private long currentAnchor() {
        return jdbcTemplate.queryForObject("SELECT COALESCE(MAX(id),0) FROM investment_reaction_sample", Long.class);
    }

    public long currentRevision() {
        return jdbcTemplate.queryForObject("SELECT revision FROM reaction_revision WHERE id=1", Long.class);
    }

    private String groupedEvents(String matches, String sampleScope) {
        return "WITH source_events AS (SELECT s.source_identity AS event_key,"
                + "COALESCE(MIN(CASE WHEN s.excluded=0 AND s.state='OBSERVING' THEN s.id END),MIN(s.id)) AS representative,"
                + "MIN(CASE WHEN s.excluded=1 THEN s.id END) AS invalid_representative,MAX(s.id) AS newest,"
                + "COUNT(DISTINCT CASE WHEN s.excluded=0 THEN NULLIF(s.instrument_code,'') END) AS stock_count,"
                + "GROUP_CONCAT(DISTINCT CASE WHEN s.excluded=0 THEN s.stock_name END) AS stock_names,"
                + "SUM(s.excluded) AS invalid_count,MIN(s.case_key) AS case_key,"
                + "MIN(CASE WHEN s.excluded=0 THEN s.published_at END) AS published_at,MIN(s.registered_at) AS registered_at,"
                + "MAX(CASE WHEN " + matches + " THEN 1 ELSE 0 END) AS matches,"
                + "CASE WHEN MIN(s.excluded)=1 THEN 'EXCLUDED' "
                + "WHEN MAX(CASE WHEN s.state='OBSERVING' AND s.excluded=0 AND s.ended=0 THEN 1 ELSE 0 END)=1 THEN 'TRACKING' "
                + "WHEN MAX(CASE WHEN s.state='DRAFT' AND s.excluded=0 THEN 1 ELSE 0 END)=1 THEN 'PENDING' ELSE 'HISTORY' END AS view "
                + "FROM reaction_read s WHERE s.id<=?" + sampleScope + " GROUP BY s.source_identity), "
                + "case_events AS (SELECT *,CASE WHEN view='HISTORY' AND stock_count=1 AND invalid_count=0 AND case_key IS NOT NULL "
                + "THEN 'CASE:' || case_key ELSE 'SOURCE:' || event_key END AS grouping_key FROM source_events), "
                + "ranked AS (SELECT *,ROW_NUMBER() OVER(PARTITION BY grouping_key ORDER BY published_at IS NULL,published_at,representative) AS rank,"
                + "COUNT(*) OVER(PARTITION BY grouping_key) AS report_count,MAX(matches) OVER(PARTITION BY grouping_key) AS case_matches,"
                + "MAX(newest) OVER(PARTITION BY grouping_key) AS case_newest FROM case_events), "
                + "events AS (SELECT * FROM ranked WHERE rank=1) ";
    }
}
