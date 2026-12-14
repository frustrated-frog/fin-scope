package com.finscope.dao.investmentobservation;

import com.finscope.common.enums.investmentobservation.ReactionEventSubtype;
import com.finscope.common.util.TimeUtil;
import com.finscope.domain.investmentobservation.OpportunityBoard;
import com.finscope.domain.investmentobservation.OpportunityObservation;
import com.finscope.domain.investmentobservation.OpportunityStudyCalculator;
import com.finscope.common.exception.BusinessException;
import com.finscope.common.exception.ErrorCode;
import java.util.List;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Transactional;

import javax.annotation.Resource;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.Map;

import static com.finscope.domain.investmentobservation.OpportunityBoard.*;

@Repository
public class OpportunityRepository {
    private static final int LIMIT = 1000;
    @Resource
    private JdbcTemplate jdbcTemplate;
    @Resource
    private ReactionEventQueryRepository eventQueries;

    // 其他公司动态只保留自选中的明确标题主体。同行业只认同一行业代码，不以相似名称推断。
    private static final String LEADS = """
            WITH recent AS MATERIALIZED (
                SELECT r.*,i.id AS stock_id,w.id IS NOT NULL AS watched,
                       count(*) OVER (PARTITION BY r.instrument_code,r.first_session) AS shared
                FROM reaction_read r
                LEFT JOIN instrument i ON i.code=substr(r.instrument_code,1,6)
                    AND i.market=substr(r.instrument_code,8) AND i.type='STOCK'
                LEFT JOIN watchlist_item w ON w.instrument_id=i.id
                WHERE r.excluded=0 AND r.state='OBSERVING' AND length(r.instrument_code)=9
                    AND r.published_at>=:start AND r.published_at<=:now AND r.registered_at<=:now
            ), selected AS MATERIALIZED (
                SELECT * FROM recent WHERE
                    (case_subtype GLOB 'EARNINGS_*' OR case_subtype GLOB 'REPURCHASE_*'
                    OR case_subtype GLOB 'CONTRACT_*' OR (case_subtype='DIRECT_COMPANY_ACTION'
                    AND watched AND (instr(title,stock_name||':')=1 OR instr(title,stock_name||'：')=1)))
                    AND coalesce(relation_note,'') NOT LIKE '保荐%'
                    AND coalesce(relation_note,'') NOT LIKE '承销%'
                ORDER BY published_at DESC,id DESC LIMIT :limit
            ), runs AS MATERIALIZED (
                SELECT id,as_of_date,completed_at FROM stock_discovery_run
                WHERE status='SUCCEEDED' AND business_date BETWEEN :mapping AND :day
                    AND as_of_date BETWEEN :mapping AND :day AND completed_at<=:now
            ), scans AS MATERIALIZED (
                SELECT c.instrument_code,run.as_of_date,c.lightweight_rank,c.admitted,c.sector_codes_json,
                    row_number() OVER (PARTITION BY c.instrument_code ORDER BY run.as_of_date DESC,
                        run.completed_at DESC,run.id DESC,c.id DESC) AS seq
                FROM runs run CROSS JOIN stock_discovery_candidate c ON c.run_id=run.id
                WHERE c.instrument_code IN (SELECT instrument_code FROM selected)
            ), sectors AS (
                SELECT it.* ,snap.business_date FROM sector_rotation_snapshot snap
                JOIN sector_rotation_item it ON it.snapshot_id=snap.id
                WHERE snap.id=(SELECT id FROM sector_rotation_snapshot WHERE calculated_at<=:now
                    AND business_date BETWEEN :week AND :day AND quality_status='READY'
                    ORDER BY business_date DESC,id DESC LIMIT 1)
            ), mapped AS MATERIALIZED (
                SELECT sc.instrument_code,sc.as_of_date,g.business_date,g.sector_name,g.item_json,
                    row_number() OVER (PARTITION BY sc.instrument_code ORDER BY sc.seq,k.key) AS rn
                FROM scans sc CROSS JOIN json_each(CASE WHEN json_valid(sc.sector_codes_json)
                    THEN sc.sector_codes_json ELSE '[]' END) k
                CROSS JOIN sectors g ON g.sector_code=k.value
            ), latest AS (
                SELECT f.id,f.instrument_id,f.period_end,substr(f.published_at,1,10) AS publication,
                    row_number() OVER (PARTITION BY f.instrument_id ORDER BY f.period_end DESC,f.published_at DESC,f.id DESC) rn
                FROM financial_report f WHERE f.scope='CONSOLIDATED' AND f.quality_status='FRESH'
                    AND f.published_at<=:now AND f.period_end<=:day
                    AND f.instrument_id IN (SELECT stock_id FROM selected)
            ), accounts AS (
                SELECT l.instrument_id,l.period_end,l.publication,
                    max(CASE WHEN m.metric_code='REVENUE_YOY' THEN m.value END) AS revenue,
                    max(CASE WHEN m.metric_code='NET_PROFIT_PARENT_YOY' THEN m.value END) AS profit,
                    max(CASE WHEN m.metric_code='OPERATING_CASH_TO_NET_PROFIT' THEN m.value END) AS cash
                FROM latest l JOIN financial_metric m ON m.report_id=l.id
                WHERE l.rn=1 AND m.quality_status='FRESH' AND m.unit='%' GROUP BY l.id
            ), flows AS (
                SELECT instrument_id,data_date,main_net_inflow,
                    row_number() OVER (PARTITION BY instrument_id ORDER BY data_date DESC,retrieved_at DESC,id DESC) rn
                FROM market_capital_flow_snapshot WHERE granularity='DAY_1' AND quality_status='COMPLETE'
                    AND retrieved_at<=:now AND observed_at<=:now AND data_date BETWEEN :week AND :day
                    AND instrument_id IN (SELECT stock_id FROM selected)
            )
            SELECT e.*,json_extract(s.snapshot_json,'$.firstCapturedAt') captured,
                json_extract(s.snapshot_json,'$.historicalBackfill') backfill,
                json_extract(s.calculation_json,'$.profile.beforeRelativePp') prior_pp,
                json_extract(s.calculation_json,'$.profile.currentVolumeRatio') volume_ratio,
                CASE WHEN e.sessions BETWEEN 1 AND 5 THEN
                    json_extract(s.calculation_json,'$.points['||(5+e.sessions)||'].tradeDate') END last_date,
                d.as_of_date scan_date,d.lightweight_rank,d.admitted,g.sector_name,g.as_of_date membership_date,
                g.business_date sector_date,json_extract(g.item_json,'$.return5d') sector_return,
                json_extract(g.item_json,'$.excessReturn5d') sector_excess,json_extract(g.item_json,'$.mainNetInflow') sector_flow,
                a.period_end,a.publication,a.revenue,a.profit,a.cash,f.data_date,f.main_net_inflow
            FROM selected e JOIN investment_reaction_sample s ON s.id=e.id
            LEFT JOIN scans d ON d.instrument_code=e.instrument_code AND d.seq=1
            LEFT JOIN mapped g ON g.instrument_code=e.instrument_code AND g.rn=1
            LEFT JOIN accounts a ON a.instrument_id=e.stock_id
            LEFT JOIN flows f ON f.instrument_id=e.stock_id AND f.rn=1
            ORDER BY e.published_at DESC,e.id DESC
            """;

    @Transactional(readOnly = true)
    public OpportunityBoard discover(LocalDate from, LocalDateTime now) {
        long revision = eventQueries.currentRevision();
        var day = now.toLocalDate();
        var args = Map.of("start", from.toString(), "now", now.toString(), "day", day.toString(),
                "mapping", day.minusDays(29).toString(), "week", day.minusDays(6).toString(), "limit", LIMIT + 1);
        var leads = new NamedParameterJdbcTemplate(jdbcTemplate).query(LEADS, args, this::lead);
        boolean truncated = leads.size() > LIMIT;
        return new OpportunityBoard(revision, from, now, truncated, truncated ? leads.subList(0, LIMIT) : leads);
    }

    private Lead lead(ResultSet rs, int index) throws SQLException {
        Sector sector = rs.getString("sector_name") == null ? null : new Sector(rs.getString("sector_name"),
                TimeUtil.localDate(rs, "membership_date"), TimeUtil.localDate(rs, "sector_date"),
                number(rs, "sector_return"), number(rs, "sector_excess"), number(rs, "sector_flow"));
        Scan scan = rs.getString("scan_date") == null ? null : new Scan(TimeUtil.localDate(rs, "scan_date"),
                (Integer) rs.getObject("lightweight_rank"), rs.getBoolean("admitted"));
        Accounts accounts = rs.getString("period_end") == null ? null : new Accounts(
                TimeUtil.localDate(rs, "period_end"), TimeUtil.localDate(rs, "publication"),
                number(rs, "revenue"), number(rs, "profit"), number(rs, "cash"));
        Flow flow = rs.getString("data_date") == null ? null : new Flow(TimeUtil.localDate(rs, "data_date"),
                number(rs, "main_net_inflow"));
        return new Lead(rs.getLong("id"), rs.getString("instrument_code"), rs.getString("stock_name"),
                rs.getString("title"), ReactionEventSubtype.valueOf(rs.getString("case_subtype")),
                TimeUtil.localDateTime(rs, "published_at"), TimeUtil.localDateTime(rs, "captured"),
                TimeUtil.localDateTime(rs, "registered_at"), rs.getBoolean("backfill"), rs.getString("relation_note"),
                rs.getBoolean("watched"), rs.getBoolean("followed"), rs.getString("first_session") == null ? 0 : rs.getInt("shared"),
                rs.getBoolean("failed"), TimeUtil.localDate(rs, "first_session"), TimeUtil.localDate(rs, "last_date"),
                rs.getInt("sessions"), number(rs, "prior_pp"), number(rs, "relative_pp"), number(rs, "volume_ratio"),
                sector, scan, accounts, flow);
    }

    // 对照只使用目标公开前本地已登记的同类事项。共现标记同样必须在入场截止时已知。
    private static final int STUDY_LIMIT = 5000;
    private static final String HISTORY = """
            WITH history AS (
                SELECT r.*,coalesce(r.case_key,r.source_identity) AS event,
                    json_extract(s.snapshot_json,'$.firstCapturedAt') AS captured,
                    json_extract(s.snapshot_json,'$.historicalBackfill') AS backfill,
                    json_extract(s.calculation_json,'$.windows[0]') AS entry,
                    json_extract(s.calculation_json,:path) AS finish,
                    json_extract(s.calculation_json,'$.benchmarkCode') AS benchmark,
                    json_extract(s.calculation_json,'$.adjustment') AS adjustment
                FROM reaction_read r JOIN investment_reaction_sample s ON r.id=s.id
                WHERE r.case_subtype=:kind AND r.excluded=0 AND r.state<>'DRAFT' AND r.instrument_code<>''
                    AND r.published_at>=:start AND r.published_at<:asOf AND r.registered_at<:asOf
                    AND r.source_identity<>:source AND coalesce(r.case_key,r.source_identity)<>:event
                    AND coalesce(r.relation_note,'') NOT LIKE '保荐%' AND coalesce(r.relation_note,'') NOT LIKE '承销%'
                ORDER BY r.published_at DESC,r.id DESC LIMIT :limit
            )
            SELECT h.id,h.stock_name,h.instrument_code,h.published_at,h.registered_at,h.captured,h.backfill,h.event,
                h.first_session,json_extract(h.finish,'$.endDate') AS exit_date,
                h.failed OR h.benchmark IS NOT '000300.SH' OR h.adjustment IS NOT 'QFQ'
                    OR json_extract(h.entry,'$.status') IS NOT 'READY'
                    OR json_extract(h.entry,'$.endDate') IS NOT h.first_session
                    OR json_extract(h.entry,'$.sessions') IS NOT 1
                    OR json_extract(h.finish,'$.status') IS NOT 'READY'
                    OR json_extract(h.finish,'$.sessions') IS NOT :exit AS invalid,
                json_extract(h.entry,'$.stockReturnPct') AS start_stock,
                json_extract(h.entry,'$.benchmarkReturnPct') AS start_index,
                json_extract(h.finish,'$.stockReturnPct') AS end_stock,
                json_extract(h.finish,'$.benchmarkReturnPct') AS end_index,
                EXISTS(SELECT 1 FROM reaction_read x JOIN investment_reaction_sample b ON b.id=x.id
                    WHERE x.instrument_code=h.instrument_code AND x.first_session=h.first_session
                    AND x.excluded=0 AND x.state<>'DRAFT' AND x.id<>h.id
                    AND coalesce(x.case_key,x.source_identity)<>h.event AND x.source_identity<>h.source_identity
                    AND x.published_at<h.first_session||:cutoff AND x.registered_at<h.first_session||:cutoff
                    AND json_extract(b.snapshot_json,'$.firstCapturedAt')<h.first_session||:cutoff
                    AND x.published_at<:asOf AND x.registered_at<:asOf
                    AND json_extract(b.snapshot_json,'$.firstCapturedAt')<:asOf) AS mixed
            FROM history h
            """;

    public List<OpportunityObservation> earlier(OpportunityStudyCalculator study, String source, String key) {
        var args = Map.of("start", study.from().toString(), "asOf", study.asOf().toString(),
                "kind", study.subtype().name(), "exit", study.exit(), "limit", STUDY_LIMIT + 1,
                "path", study.exit() == 3 ? "$.windows[1]" : "$.windows[2]",
                "cutoff", "T" + study.cutoff(), "source", source, "event", key == null ? source : key);
        var rows = new NamedParameterJdbcTemplate(jdbcTemplate).query(HISTORY, args, (rs, i) ->
                new OpportunityObservation(rs.getLong("id"), rs.getString("event"), rs.getString("stock_name"),
                        rs.getString("instrument_code"), TimeUtil.localDateTime(rs, "published_at"),
                        TimeUtil.localDateTime(rs, "captured"), TimeUtil.localDateTime(rs, "registered_at"),
                        rs.getBoolean("backfill"), rs.getBoolean("mixed"), rs.getBoolean("invalid"),
                        TimeUtil.localDate(rs, "first_session"), TimeUtil.localDate(rs, "exit_date"),
                        number(rs, "start_stock"), number(rs, "start_index"), number(rs, "end_stock"), number(rs, "end_index")));
        if (rows.size() > STUDY_LIMIT) {
            throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID, "同类记录超过 5000 条，暂停汇总以免截断样本");
        }
        return rows;
    }

    private Double number(ResultSet rs, String name) throws SQLException {
        String raw = rs.getString(name);
        if (raw == null || raw.isBlank()) {
            return null;
        }
        try {
            double value = Double.parseDouble(raw);
            return Double.isFinite(value) ? value : null;
        } catch (NumberFormatException invalid) {
            // 财报原始字段可能为占位符，不能按 SQLite 的隐式转换展示为 0。
            return null;
        }
    }
}
