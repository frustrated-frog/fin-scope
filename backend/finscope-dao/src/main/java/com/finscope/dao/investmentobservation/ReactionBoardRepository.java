package com.finscope.dao.investmentobservation;

import com.finscope.common.enums.investmentobservation.ReactionBoardView;
import com.finscope.domain.investmentobservation.ReactionBoard;
import com.finscope.domain.investmentobservation.ReactionBoardQuery;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Transactional;

import javax.annotation.Resource;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.List;

@Repository
public class ReactionBoardRepository {
    private static final String ACTIVE = "state='OBSERVING' AND ended=0";
    private static final String VALID = "excluded=0 AND state<>'DRAFT' AND instrument_code<>''";
    // 仅匹配来源明确记录的关系，不把公司名称或政策覆盖推断成受益。
    private static final String ROLE = """
            CASE WHEN event_type='POLICY' THEN '政策关联'
                WHEN relation_note LIKE '保荐%' OR relation_note LIKE '承销%' THEN '中介机构'
                WHEN relation_note LIKE '研报%' OR relation_note LIKE '分析师%' THEN '观点来源'
                WHEN event_type IN ('REPURCHASE','CONTRACT','EARNINGS') THEN '专项事件'
                WHEN instr(title,stock_name || ':')=1 OR instr(title,stock_name || '：')=1 THEN '标题主体'
                ELSE '关联提及' END
            """;
    private static final String ROWS = """
            SELECT p.*, (SELECT COUNT(*) FROM reaction_read x WHERE x.source_identity=p.source_identity
              AND x.excluded=0 AND x.state<>'DRAFT') AS linked,
              CASE WHEN p.sessions BETWEEN 1 AND 5 THEN json_extract(s.calculation_json,
                '$.points[' || (5+p.sessions) || '].tradeDate') END AS last_session
            FROM page p JOIN investment_reaction_sample s ON s.id=p.id
            """;
    @Resource
    private JdbcTemplate jdbcTemplate;
    @Resource
    private ReactionEventQueryRepository eventQueries;

    @Transactional(readOnly = true)
    public ReactionBoard read(ReactionBoardQuery query) {
        long revision = eventQueries.currentRevision();
        var day = query.date();
        var totals = jdbcTemplate.queryForObject("""
                SELECT COUNT(DISTINCT instrument_code),COUNT(DISTINCT CASE WHEN active THEN source_identity END),
                    COUNT(*) FILTER(WHERE active AND COALESCE(sessions,0)=0 AND failed=0),
                    COUNT(*) FILTER(WHERE failed=1),COUNT(DISTINCT CASE WHEN followed=1 THEN source_identity END),
                    COUNT(DISTINCT CASE WHEN on_day THEN source_identity END),
                    COUNT(DISTINCT CASE WHEN on_day THEN instrument_code END),
                    MAX(CASE WHEN ended=1 AND pp5 IS NOT NULL THEN fifth_session END)
                FROM (SELECT *,published_at>=? AND published_at<? on_day,
                """ + ACTIVE + " AS active FROM reaction_read WHERE " + VALID + ")",
                (rs, index) -> new ReactionBoard.Totals(rs.getLong(1), rs.getLong(2), rs.getLong(3),
                        rs.getLong(4), rs.getLong(5), rs.getLong(6), rs.getLong(7), rs.getString(8)),
                day.toString(), day.plusDays(1).toString());
        var days = jdbcTemplate.query("SELECT substr(published_at,1,10) d,COUNT(DISTINCT source_identity) total "
                        + "FROM reaction_read WHERE " + VALID + " AND published_at>=? AND published_at<? GROUP BY d ORDER BY d",
                (rs, n) -> new ReactionBoard.Day(rs.getString(1), rs.getLong(2)), day.minusDays(13).toString(), day.plusDays(1).toString());
        var params = new ArrayList<Object>();
        String where = conditions(query, params);
        String source = "WITH pool AS (SELECT *, " + ROLE + " AS role FROM reaction_read WHERE " + where + "), "
                + "filtered AS (SELECT * FROM pool " + (query.primaryOnly() ? "WHERE role IN ('专项事件','标题主体')" : "") + ") ";
        long total = jdbcTemplate.queryForObject(source + "SELECT COUNT(*) FROM filtered", Long.class, params.toArray());
        String order = "published_at DESC,id DESC";
        if (query.view() == ReactionBoardView.PERFORMANCE) {
            order = metric(query.sessions()) + (query.ascending() ? " ASC," : " DESC,") + order;
        }
        if (query.view() == ReactionBoardView.DAY) {
            order = "CASE role WHEN '专项事件' THEN 0 WHEN '标题主体' THEN 1 ELSE 2 END," + order;
        }
        params.add(query.size());
        params.add((query.page() - 1) * query.size());
        var rows = jdbcTemplate.query(source + ", page AS (SELECT * FROM filtered ORDER BY " + order
                + " LIMIT ? OFFSET ?) " + ROWS + " ORDER BY " + order.replace("id DESC", "p.id DESC"),
                this::row, params.toArray());
        return new ReactionBoard(revision, day, totals, days, query.view() == ReactionBoardView.DAY
                ? movers(totals.latestClose()) : List.of(), rows, total, query.view() == ReactionBoardView.HISTORY
                ? distributions(query.sessions()) : List.of());
    }

    private String conditions(ReactionBoardQuery query, List<Object> params) {
        String where = VALID;
        switch (query.view()) {
            case DAY -> {
                where += " AND published_at>=? AND published_at<?";
                params.add(query.date().toString());
                params.add(query.date().plusDays(1).toString());
            }
            case RADAR -> where += " AND " + ACTIVE;
            case FOLLOWING -> where += " AND followed=1";
            case FAILED -> where += " AND failed=1";
            case HISTORY -> where += " AND ended=1";
            case PERFORMANCE -> where += " AND failed=0 AND " + metric(query.sessions()) + " IS NOT NULL";
        }
        if (query.type() != null) {
            where += " AND (CASE WHEN case_subtype GLOB 'EARNINGS_*' THEN 'EARNINGS' "
                    + "WHEN case_subtype GLOB 'CONTRACT_*' THEN 'CONTRACT' ELSE event_type END)=?";
            params.add(query.type().name());
        }
        if (query.subtype() != null) {
            where += " AND case_subtype=?";
            params.add(query.subtype().name());
        }
        if (!query.search().isBlank()) {
            where += " AND instr(lower(title || ' ' || COALESCE(stock_name,'') || ' ' || instrument_code),lower(?))>0";
            params.add(query.search().strip());
        }
        return where;
    }

    private String metric(int sessions) {
        return switch (sessions) {
            case 1 -> "pp1";
            case 3 -> "pp3";
            case 5 -> "pp5";
            default -> throw new IllegalArgumentException("未知观察窗口");
        };
    }

    private List<ReactionBoard.Row> movers(String latest) {
        return jdbcTemplate.query("WITH ranked AS (SELECT *, " + ROLE + " AS role, ROW_NUMBER() OVER "
                + "(PARTITION BY instrument_code ORDER BY published_at,id) AS rn FROM reaction_read WHERE " + VALID
                + " AND fifth_session=? AND pp5 IS NOT NULL AND failed=0), page AS (SELECT * FROM ranked "
                + "WHERE rn=1 ORDER BY abs(pp5) DESC,id DESC LIMIT 8) " + ROWS + " ORDER BY abs(pp5) DESC,p.id DESC",
                this::row, latest);
    }

    private ReactionBoard.Row row(ResultSet rs, int index) throws SQLException {
        return new ReactionBoard.Row(rs.getLong("id"), rs.getString("instrument_code"), rs.getString("stock_name"),
                rs.getString("title"), rs.getString("published_at"), rs.getString("case_subtype"), rs.getString("role"),
                rs.getString("relation_note"), rs.getInt("linked"), rs.getBoolean("followed"), rs.getBoolean("failed"),
                rs.getBoolean("ended"), rs.getInt("sessions"), rs.getString("first_session"), rs.getString("last_session"),
                number(rs, "relative_pp"), number(rs, "pp1"), number(rs, "pp3"), number(rs, "pp5"), number(rs, "drawdown_pct"));
    }

    private Double number(ResultSet rs, String name) throws SQLException {
        double value = rs.getDouble(name);
        return rs.wasNull() || !Double.isFinite(value) ? null : value;
    }

    /** 同事项同股按最早披露保留，先去重再校验收益。按子类计算中位数与中间一半的边界。 */
    private List<ReactionBoard.Distribution> distributions(int sessions) {
        String sql = "WITH cases AS (SELECT *, " + metric(sessions) + " AS outcome,"
                + " ROW_NUMBER() OVER(PARTITION BY COALESCE(case_key,source_identity),instrument_code ORDER BY published_at,id) AS seq"
                + " FROM reaction_read WHERE " + VALID + " AND ended=1 AND case_subtype NOT IN "
                + "('DIRECT_COMPANY_ACTION','POLICY_BUSINESS_SCOPE','OPERATING_UPDATE','UNCLASSIFIED')), " + """
                ordered AS (SELECT case_subtype,COALESCE(case_key,source_identity) AS event,outcome,drawdown_pct,
                    ROW_NUMBER() OVER(PARTITION BY case_subtype ORDER BY outcome) AS pos,
                    ROW_NUMBER() OVER(PARTITION BY case_subtype ORDER BY drawdown_pct NULLS LAST) AS dd,
                    COUNT(drawdown_pct) OVER(PARTITION BY case_subtype) AS nd,
                    COUNT(*) OVER(PARTITION BY case_subtype) AS n
                    FROM cases WHERE seq=1 AND failed=0 AND outcome IS NOT NULL)
                SELECT case_subtype,COUNT(*) samples,COUNT(DISTINCT event) events,SUM(outcome>0) positive,
                    AVG(outcome) FILTER(WHERE pos IN ((n+1)/2,(n+2)/2)) AS median,
                    MAX(outcome) FILTER(WHERE pos=(n+3)/4) AS lower,
                    MAX(outcome) FILTER(WHERE pos=(3*n+3)/4) AS upper,
                    AVG(drawdown_pct) FILTER(WHERE dd IN ((nd+1)/2,(nd+2)/2)) AS drawdown
                FROM ordered GROUP BY case_subtype ORDER BY samples DESC,case_subtype LIMIT 50
                """;
        return jdbcTemplate.query(sql, (rs, i) -> {
            boolean enough = rs.getLong("events") >= 3;
            return new ReactionBoard.Distribution(rs.getString("case_subtype"), rs.getLong("samples"), rs.getLong("events"),
                    rs.getLong("positive"), enough ? number(rs, "median") : null, enough ? number(rs, "lower") : null,
                    enough ? number(rs, "upper") : null, enough && sessions == 5 ? number(rs, "drawdown") : null);
        });
    }
}
