package com.finscope.dao.investmentobservation;

import org.springframework.transaction.annotation.Transactional;
import java.util.Comparator;
import java.time.LocalDate;
import com.finscope.domain.investmentobservation.ReactionWindow;
import com.finscope.domain.investmentobservation.ReactionSource;
import com.finscope.domain.investmentobservation.ReactionPoint;
import com.finscope.domain.investmentobservation.ReactionChange;
import com.finscope.common.enums.investmentobservation.ReactionChangeType;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.common.enums.investmentobservation.ReactionSampleState;
import com.finscope.common.enums.investmentobservation.ReactionEventSubtype;
import com.finscope.common.enums.investmentobservation.ReactionWindowStatus;
import com.finscope.common.exception.BusinessException;
import com.finscope.common.exception.ErrorCode;
import com.finscope.common.util.TimeUtil;
import com.finscope.domain.investmentobservation.ReactionCalculation;
import com.finscope.domain.investmentobservation.ReactionHistoricalCase;
import com.finscope.domain.investmentobservation.ReactionRelatedStage;
import com.finscope.domain.investmentobservation.ReactionSample;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.stereotype.Repository;

import javax.annotation.Resource;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;

@Repository
public class ReactionSampleRepository {
    @Resource
    private JdbcTemplate jdbcTemplate;
    @Resource
    private ObjectMapper objectMapper;

    private final RowMapper<ReactionSample> mapper = (rs, rowNum) -> {
        ReactionSample sample = read(rs.getString("snapshot_json"), ReactionSample.class);
        sample.setId(rs.getLong("id"));
        sample.setFollowed(rs.getInt("followed") == 1);
        sample.setExcluded(rs.getInt("excluded") == 1);
        sample.setSourceIdentity(rs.getString("source_identity"));
        sample.setInstrumentCode(rs.getString("instrument_code"));
        sample.setState(ReactionSampleState.valueOf(rs.getString("state")));
        String subtype = rs.getString("case_subtype");
        if (subtype != null) {
            sample.setHistoricalCase(new ReactionHistoricalCase(ReactionEventSubtype.valueOf(subtype), rs.getString("case_key"), rs.getString("case_topic")));
        }
        sample.setRevision(rs.getInt("revision"));
        sample.setLastAttemptAt(TimeUtil.localDateTime(rs, "last_attempt_at"));
        sample.setRefreshError(rs.getString("refresh_error"));
        String calculation = rs.getString("calculation_json");
        sample.setCalculation(calculation == null ? null : read(calculation, ReactionCalculation.class));
        if (sample.getCalculation() != null) {
            new com.finscope.domain.investmentobservation.ReactionCalculator()
                    .describe(sample.getCalculation(), sample.getCalculation().getCalculatedAt());
        }
        return sample;
    };

    /** 数据库唯一键仲裁重试，不覆盖原始事件快照或用户确认。 */
    public ReactionSample create(ReactionSample sample) {
        if (sample.getSourceIdentity() == null) {
            sample.setSourceIdentity("MAJOR_EVENT:" + sample.getMajorEventId());
        }
        ReactionHistoricalCase historicalCase = ReactionHistoricalCase.from(sample);
        int changed = jdbcTemplate.update("INSERT INTO investment_reaction_sample(major_event_id,source_identity,instrument_code,"
                        + "state,snapshot_json,registered_at,followed,case_subtype,case_key,case_topic) VALUES(?,?,?,?,?,?,?,?,?,?) "
                        + "ON CONFLICT(source_identity,instrument_code) DO NOTHING",
                sample.getMajorEventId(), sample.getSourceIdentity(), sample.getInstrumentCode(), sample.getState().name(),
                write(sample), TimeUtil.text(sample.getRegisteredAt()), sample.isFollowed() ? 1 : 0,
                historicalCase.subtype().name(), historicalCase.key(), historicalCase.topicKey());
        if (changed != 0 && changed != 1) {
            throw new BusinessException(ErrorCode.DATA_INTEGRITY_ERROR);
        }
        return jdbcTemplate.query("SELECT * FROM investment_reaction_sample WHERE source_identity=? AND instrument_code=?",
                mapper, sample.getSourceIdentity(), sample.getInstrumentCode()).stream().findFirst()
                .orElseThrow(() -> new BusinessException(ErrorCode.DATA_INTEGRITY_ERROR));
    }

    @Transactional(rollbackFor = Exception.class)
    public boolean captureSource(ReactionSample proposed) {
        String origin = proposed.getSourceOriginType();
        String key = proposed.getSourceOriginKey();
        // 首条 SQL 即写入：旧身份匹配与插入原子完成，避免 WAL 读快照升级写锁失败。
        // 兼容旧版 NEWS 身份，同日完整标题和事实相同的新渠道仍挂到原事件。
        String publishedDate = proposed.getPublishedAt() == null
                ? null : proposed.getPublishedAt().toLocalDate().toString();
        int changed = jdbcTemplate.update("INSERT INTO investment_reaction_source(origin_type,origin_key,event_key,title,url,published_at,captured_at) "
                        + "VALUES(?,?,COALESCE((SELECT source_identity FROM investment_reaction_sample "
                        + "WHERE replace(json_extract(snapshot_json,'$.title'),' ','')=? "
                        + "AND substr(json_extract(snapshot_json,'$.publishedAt'),1,10)=? "
                        + "AND COALESCE(json_extract(snapshot_json,'$.fact'),json_extract(snapshot_json,'$.title'))=? "
                        + "ORDER BY id LIMIT 1),?),?,?,?,?) ON CONFLICT(origin_type,origin_key) DO NOTHING",
                origin, key, proposed.getTitle().replaceAll("\\s", ""), publishedDate,
                proposed.getFact() == null ? proposed.getTitle() : proposed.getFact(), proposed.getSourceIdentity(),
                proposed.getTitle(), proposed.getSourceUrl(), TimeUtil.text(proposed.getPublishedAt()),
                TimeUtil.text(proposed.getFirstCapturedAt()));
        if (changed != 0 && changed != 1) {
            throw new BusinessException(ErrorCode.DATA_INTEGRITY_ERROR);
        }
        String identity = jdbcTemplate.queryForObject("SELECT event_key FROM investment_reaction_source WHERE origin_type=? AND origin_key=?",
                String.class, origin, key);
        proposed.setSourceIdentity(identity);
        if (proposed.getPublishedAt() != null) {
            jdbcTemplate.update("UPDATE investment_reaction_source SET published_at=COALESCE(published_at,?) WHERE origin_type=? AND origin_key=?",
                    TimeUtil.text(proposed.getPublishedAt()), origin, key);
        }
        var versions = jdbcTemplate.queryForList("SELECT title,body,published_at FROM investment_reaction_source_version "
                + "WHERE origin_type=? AND origin_key=? ORDER BY id DESC LIMIT 1", origin, key);
        boolean contentChanged = versions.isEmpty() || !java.util.Objects.equals(versions.get(0).get("title"), proposed.getTitle())
                || !java.util.Objects.equals(versions.get(0).get("body"), proposed.getSummary());
        if (contentChanged || versions.get(0).get("published_at") == null && proposed.getPublishedAt() != null) {
            jdbcTemplate.update("INSERT INTO investment_reaction_source_version(origin_type,origin_key,event_key,title,body,published_at,captured_at) "
                            + "VALUES(?,?,?,?,?,?,?)", origin, key, identity, proposed.getTitle(), proposed.getSummary(),
                    TimeUtil.text(proposed.getPublishedAt()), TimeUtil.text(proposed.getRegisteredAt()));
        }
        List<ReactionSample> existing = findByIdentity(identity);
        if (existing.isEmpty()) {
            create(proposed);
            return true;
        }
        for (ReactionSample draft : existing) {
            boolean fillsTime = draft.getPublishedAt() == null && proposed.getPublishedAt() != null;
            if (draft.getState() == ReactionSampleState.DRAFT && !draft.isExcluded() && (contentChanged || fillsTime)) {
                if (fillsTime) {
                    draft.setPublishedAt(proposed.getPublishedAt());
                    draft.setOccurredDate(proposed.getOccurredDate());
                    draft.setHistoricalBackfill(proposed.getPublishedAt().toLocalDate().isBefore(draft.getRegisteredAt().toLocalDate()));
                }
                if (contentChanged) {
                    draft.setTitle(proposed.getTitle());
                    draft.setSummary(proposed.getSummary());
                    draft.setEventType(proposed.getEventType());
                    draft.setEventSubtype(proposed.getEventSubtype());
                    draft.setRuleVersion(proposed.getRuleVersion());
                    draft.setRuleEvidence(proposed.getRuleEvidence());
                    draft.setFact(proposed.getFact());
                }
                draft.setEnrichmentAttemptAt(null);
                if (!saveDraft(draft)) {
                    throw new BusinessException(ErrorCode.DATA_VERSION_CONFLICT);
                }
            }
        }
        if (contentChanged) {
            jdbcTemplate.update("UPDATE investment_reaction_sample SET revision=revision+1 WHERE source_identity=? AND state<>'DRAFT'", identity);
        }
        return false;
    }

    public List<ReactionSource> sources(String eventKey) {
        return sources(eventKey, null);
    }

    public List<ReactionSource> sources(String eventKey, String caseKey) {
        return jdbcTemplate.query("SELECT * FROM investment_reaction_source WHERE event_key=? OR event_key IN "
                + "(SELECT source_identity FROM investment_reaction_sample WHERE case_key=? AND excluded=0 AND state<>'DRAFT') "
                + "ORDER BY published_at IS NULL,published_at,captured_at LIMIT 100", (rs, n) -> {
            var source = new ReactionSource();
            source.setOriginType(rs.getString("origin_type"));
            source.setOriginKey(rs.getString("origin_key"));
            source.setEventKey(rs.getString("event_key"));
            source.setTitle(rs.getString("title"));
            source.setUrl(rs.getString("url"));
            source.setPublishedAt(TimeUtil.localDateTime(rs, "published_at"));
            source.setCapturedAt(TimeUtil.localDateTime(rs, "captured_at"));
            return source;
        }, eventKey, caseKey);
    }

    public boolean followEvent(String eventKey, boolean followed) {
        return jdbcTemplate.update("UPDATE investment_reaction_sample SET followed=?,revision=revision+1 WHERE source_identity=?",
                followed ? 1 : 0, eventKey) > 0;
    }

    public Optional<ReactionSample> findById(long id) {
        return jdbcTemplate.query("SELECT * FROM investment_reaction_sample WHERE id=?", mapper, id)
                .stream().findFirst();
    }

    public List<ReactionSample> recentForStock(String code, String market) {
        return jdbcTemplate.query("SELECT * FROM investment_reaction_sample WHERE instrument_code IN (?,?) "
                        + "AND excluded=0 AND state<>'DRAFT' ORDER BY json_extract(snapshot_json,'$.publishedAt') DESC,id DESC LIMIT 12",
                mapper, code, code + "." + market);
    }

    public Optional<ReactionSample> findBySource(long majorEventId, String instrumentCode) {
        return jdbcTemplate.query("SELECT * FROM investment_reaction_sample WHERE major_event_id=? AND instrument_code=?",
                mapper, majorEventId, instrumentCode).stream().findFirst();
    }

    public List<ReactionSample> findByIdentity(String identity) {
        return jdbcTemplate.query("SELECT * FROM investment_reaction_sample WHERE source_identity=? ORDER BY id",
                mapper, identity);
    }

    public List<ReactionSample> findByOrigin(String origin, String key) {
        return jdbcTemplate.query("SELECT s.* FROM investment_reaction_sample s "
                + "JOIN investment_reaction_source o ON o.event_key=s.source_identity "
                + "WHERE o.origin_type=? AND o.origin_key=? ORDER BY s.id LIMIT 100", mapper, origin, key);
    }

    public Optional<ReactionSample> findUnresolvedOrigin(String origin, String key) {
        return jdbcTemplate.query("SELECT * FROM investment_reaction_sample WHERE state='DRAFT' AND excluded=0 "
                        + "AND json_extract(snapshot_json,'$.sourceOriginType')=? "
                        + "AND json_extract(snapshot_json,'$.sourceOriginKey')=? ORDER BY id LIMIT 1",
                mapper, origin, key).stream().findFirst();
    }

    public boolean hasResolvedOrigin(String origin, String key, String title, String summary) {
        return Boolean.TRUE.equals(jdbcTemplate.queryForObject(
                "SELECT EXISTS(SELECT 1 FROM investment_reaction_source o "
                        + "JOIN investment_reaction_sample s ON s.source_identity=o.event_key "
                        + "JOIN investment_reaction_source_version v ON v.id=(SELECT id FROM investment_reaction_source_version "
                        + "WHERE origin_type=o.origin_type AND origin_key=o.origin_key ORDER BY id DESC LIMIT 1) "
                        + "WHERE o.origin_type=? AND o.origin_key=? AND (s.state<>'DRAFT' OR s.excluded=1) "
                        + "AND v.title IS ? AND v.body IS ?)",
                Boolean.class, origin, key, title, summary));
    }

    @Transactional(rollbackFor = Exception.class)
    public int captureResolvedSource(List<ReactionSample> resolved) {
        ReactionSample first = resolved.get(0);
        if (captureSource(first)) {
            for (int index = 1; index < resolved.size(); index++) {
                ReactionSample peer = resolved.get(index);
                peer.setSourceIdentity(first.getSourceIdentity());
                create(peer);
            }
            return resolved.size();
        }
        // 原文迟到时补上可证明的回购事项关联；不重写原始快照、公开时间或行情基线。
        for (ReactionSample proposed : resolved) {
            ReactionHistoricalCase value = ReactionHistoricalCase.from(proposed);
            if (proposed.isAutomatic() && proposed.getEventType()
                    == com.finscope.common.enums.investmentobservation.ReactionEventType.REPURCHASE && value.topicKey() != null) {
                jdbcTemplate.update("UPDATE investment_reaction_sample SET case_topic=?,revision=revision+1 WHERE source_identity=? "
                                + "AND instrument_code=? AND case_topic IS NULL AND case_subtype GLOB 'REPURCHASE_*' "
                                + "AND json_extract(snapshot_json,'$.automatic')=1",
                        value.topicKey(), first.getSourceIdentity(), proposed.getInstrumentCode());
            }
        }
        // 已经确认或排除的事件保持原状态。仅允许当前原文对应的旧自动草稿升级。
        List<ReactionSample> existing = findByIdentity(first.getSourceIdentity());
        if (existing.size() != 1) {
            return 0;
        }
        ReactionSample draft = existing.get(0);
        if (draft.getState() != ReactionSampleState.DRAFT || draft.isExcluded() || !draft.isAutomatic()
                || !first.getTitle().equals(draft.getTitle())) {
            return 0;
        }
        List<ReactionSample> eligible = resolved.stream()
                .filter(sample -> draft.getInstrumentCode().isBlank() || draft.getInstrumentCode().equals(sample.getInstrumentCode()))
                .toList();
        for (ReactionSample sample : eligible) {
            sample.setSourceIdentity(draft.getSourceIdentity());
            sample.setRegisteredAt(draft.getRegisteredAt());
            sample.setFirstCapturedAt(draft.getFirstCapturedAt());
            sample.setFollowed(draft.isFollowed());
        }
        return promoteDraft(draft, eligible) ? eligible.size() : 0;
    }

    @Transactional(rollbackFor = Exception.class)
    public boolean promoteDraft(ReactionSample draft, List<ReactionSample> samples) {
        if (samples.isEmpty()) {
            return false;
        }
        ReactionSample first = samples.get(0);
        ReactionHistoricalCase historicalCase = ReactionHistoricalCase.from(first);
        int updated = jdbcTemplate.update("UPDATE investment_reaction_sample SET instrument_code=?,state=?,snapshot_json=?,"
                        + "enrichment_attempt_at=?,case_subtype=?,case_key=?,case_topic=?,revision=revision+1 WHERE id=? AND revision=? AND state='DRAFT' AND excluded=0",
                first.getInstrumentCode(), first.getState().name(), write(first), TimeUtil.text(draft.getEnrichmentAttemptAt()),
                historicalCase.subtype().name(), historicalCase.key(), historicalCase.topicKey(), draft.getId(), draft.getRevision());
        if (updated != 1) {
            return false;
        }
        for (int i = 1; i < samples.size(); i++) {
            create(samples.get(i));
        }
        return true;
    }

    public boolean saveDraft(ReactionSample sample) {
        ReactionHistoricalCase historicalCase = ReactionHistoricalCase.from(sample);
        return jdbcTemplate.update("UPDATE investment_reaction_sample SET snapshot_json=?,enrichment_attempt_at=?,case_subtype=?,case_key=?,case_topic=?,revision=revision+1 "
                        + "WHERE id=? AND revision=? AND state='DRAFT' AND excluded=0", write(sample), TimeUtil.text(sample.getEnrichmentAttemptAt()),
                historicalCase.subtype().name(), historicalCase.key(), historicalCase.topicKey(), sample.getId(), sample.getRevision()) == 1;
    }

    public List<ReactionSample> recent(long beforeId, int limit) {
        return jdbcTemplate.query("SELECT * FROM investment_reaction_sample WHERE id<? ORDER BY id DESC LIMIT ?",
                mapper, beforeId, Math.max(1, Math.min(100, limit)));
    }

    public List<ReactionSample> list(ReactionSampleState state, long afterId, int limit) {
        int bounded = Math.max(1, Math.min(100, limit));
        if (state == null) {
            return jdbcTemplate.query("SELECT * FROM investment_reaction_sample WHERE id>? ORDER BY id LIMIT ?",
                    mapper, afterId, bounded);
        }
        return jdbcTemplate.query("SELECT * FROM investment_reaction_sample WHERE state=? AND id>? ORDER BY id LIMIT ?",
                mapper, state.name(), afterId, bounded);
    }

    public List<ReactionRelatedStage> overlaps(ReactionSample target, LocalDate start, LocalDate end) {
        String key = target.getHistoricalCase() == null ? null : target.getHistoricalCase().key();
        return jdbcTemplate.query("""
                WITH grouped AS (
                    SELECT id,case_subtype,json_extract(snapshot_json,'$.title') AS title,
                        json_extract(snapshot_json,'$.publishedAt') AS published_at,
                        ROW_NUMBER() OVER (PARTITION BY COALESCE(case_key,source_identity)
                            ORDER BY json_extract(snapshot_json,'$.publishedAt'),id) AS rank
                    FROM investment_reaction_sample
                    WHERE instrument_code=? AND source_identity<>? AND excluded=0 AND state<>'DRAFT'
                        AND (? IS NULL OR case_key IS NULL OR case_key<>?)
                        AND json_extract(snapshot_json,'$.publishedAt')>=?
                        AND json_extract(snapshot_json,'$.publishedAt')<?
                )
                SELECT * FROM grouped WHERE rank=1 ORDER BY published_at,id LIMIT 100
                """, (rs, n) -> new ReactionRelatedStage(rs.getLong("id"), rs.getString("title"),
                rs.getString("case_subtype") == null ? ReactionEventSubtype.UNCLASSIFIED
                        : ReactionEventSubtype.valueOf(rs.getString("case_subtype")), TimeUtil.localDateTime(rs, "published_at")),
                target.getInstrumentCode(), target.getSourceIdentity(), key, key, start.toString(), end.plusDays(1).toString());
    }

    public List<ReactionSample> comparableCandidates(ReactionEventSubtype subtype, long afterId) {
        return jdbcTemplate.query("SELECT * FROM investment_reaction_sample WHERE case_subtype=? "
                        + "AND id>? AND state<>'DRAFT' AND excluded=0 ORDER BY id LIMIT 100",
                mapper, subtype.name(), afterId);
    }

    public boolean confirm(ReactionSample sample, int revision) {
        ReactionHistoricalCase historicalCase = ReactionHistoricalCase.from(sample);
        return jdbcTemplate.update("UPDATE investment_reaction_sample SET instrument_code=?,state=?,snapshot_json=?,"
                        + "case_subtype=?,case_key=?,case_topic=?,revision=revision+1 WHERE id=? AND revision=? AND state=? "
                        + "AND NOT EXISTS (SELECT 1 FROM investment_reaction_sample existing "
                        + "WHERE existing.source_identity=? AND existing.instrument_code=? AND existing.id<>?)",
                sample.getInstrumentCode(), ReactionSampleState.OBSERVING.name(), write(sample), historicalCase.subtype().name(), historicalCase.key(), historicalCase.topicKey(), sample.getId(),
                revision, ReactionSampleState.DRAFT.name(), sample.getSourceIdentity(), sample.getInstrumentCode(), sample.getId()) == 1;
    }

    public List<ReactionRelatedStage> relatedStages(ReactionHistoricalCase current) {
        return relatedStages(current, -1L);
    }

    public List<ReactionRelatedStage> relatedStages(ReactionHistoricalCase current, long sampleId) {
        if (current.topicKey() == null) {
            return List.of();
        }
        boolean repurchase = current.subtype().name().startsWith("REPURCHASE_");
        return jdbcTemplate.query("WITH stage_sources AS (SELECT id,case_subtype,json_extract(snapshot_json,'$.title') AS title,"
                        + "json_extract(snapshot_json,'$.publishedAt') AS published_at,ROW_NUMBER() OVER("
                        + "PARTITION BY COALESCE(case_key,source_identity) ORDER BY json_extract(snapshot_json,'$.publishedAt'),id) AS rank "
                        + "FROM investment_reaction_sample WHERE case_topic=? AND "
                        + (repurchase ? "id<>?" : "case_subtype<>?") + " AND state<>'DRAFT' AND excluded=0) "
                        + "SELECT * FROM stage_sources WHERE rank=1 ORDER BY published_at,id LIMIT 12",
                (rs, index) -> new ReactionRelatedStage(rs.getLong("id"), rs.getString("title"),
                        ReactionEventSubtype.valueOf(rs.getString("case_subtype")), TimeUtil.localDateTime(rs, "published_at")),
                current.topicKey(), repurchase ? sampleId : current.subtype().name());
    }

    public List<ReactionSample> findDue(LocalDateTime before, int limit) {
        return jdbcTemplate.query("SELECT * FROM investment_reaction_sample WHERE state=? AND excluded=0 AND completed=0 "
                        + "AND (last_attempt_at IS NULL OR last_attempt_at<?) AND (next_attempt_at IS NULL OR next_attempt_at<?) "
                        + "ORDER BY last_attempt_at,id LIMIT ?",
                mapper, ReactionSampleState.OBSERVING.name(), TimeUtil.text(before), TimeUtil.text(before.plusMinutes(20)), Math.max(1, Math.min(20, limit)));
    }

    public boolean changeState(long id, int revision, ReactionSampleState state) {
        return jdbcTemplate.update("UPDATE investment_reaction_sample SET state=?,revision=revision+1 WHERE id=? AND revision=?",
                state.name(), id, revision) == 1;
    }

    @Transactional(rollbackFor = Exception.class)
    public boolean saveCalculation(long id, int revision, ReactionCalculation calculation, LocalDateTime attemptedAt) {
        ReactionSample previous = findById(id).orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));
        boolean complete = calculation.getPoints().size() == 11 && calculation.getPoints().stream()
                .allMatch(point -> point.getStatus() == ReactionWindowStatus.READY);
        LocalDate end = calculation.getWindows().stream().filter(window -> window.getSessions() == 5)
                .map(ReactionWindow::getEndDate).findFirst().orElse(null);
        boolean ended = end != null && !end.atTime(15, 0).isAfter(attemptedAt);
        boolean stop = ended && (complete || !attemptedAt.toLocalDate().isBefore(end.plusDays(7)));
        boolean updated = jdbcTemplate.update("UPDATE investment_reaction_sample SET calculation_json=?,last_attempt_at=?,"
                        + "refresh_error=NULL,completed=?,next_attempt_at=?,revision=revision+1 WHERE id=? AND revision=? AND state=?",
                write(calculation), TimeUtil.text(attemptedAt), stop ? 1 : 0,
                ended && !complete ? TimeUtil.text(attemptedAt.plusDays(1)) : null,
                id, revision, ReactionSampleState.OBSERVING.name()) == 1;
        if (updated) {
            recordChange(previous, calculation, attemptedAt, revision + 1);
        }
        return updated;
    }

    private void recordChange(ReactionSample previous, ReactionCalculation next, LocalDateTime now, int revision) {
        ReactionCalculation old = previous.getCalculation();
        var last = next.getPoints().stream().filter(point -> point.getSession() > 0 && point.getStatus() == ReactionWindowStatus.READY)
                .max(Comparator.comparingInt(ReactionPoint::getSession));
        if (last.isEmpty() || old != null && write(old.getPoints()).equals(write(next.getPoints()))) {
            return;
        }
        int oldSession = old == null ? 0 : old.getPoints().stream()
                .filter(point -> point.getSession() > 0 && point.getStatus() == ReactionWindowStatus.READY)
                .mapToInt(ReactionPoint::getSession).max().orElse(0);
        var type = ReactionChangeType.NEW_SESSION;
        if (oldSession >= last.get().getSession()) {
            type = ReactionChangeType.DATA_CORRECTION;
        } else if (last.get().getSession() == 5) {
            type = ReactionChangeType.WINDOW_COMPLETED;
        } else if (oldSession == 0) {
            type = ReactionChangeType.FIRST_REACTION;
        } else if (old != null && old.getPathType() != next.getPathType()) {
            type = ReactionChangeType.PATH_CHANGED;
        }
        String summary = next.getProfile() == null ? "新增第" + last.get().getSession() + "个交易日行情" : next.getProfile().getSummary();
        if (type == ReactionChangeType.DATA_CORRECTION) {
            summary = "已记录行情发生修正；" + summary;
        }
        jdbcTemplate.update("INSERT INTO investment_reaction_change(sample_id,revision,event_key,change_type,trade_date,detected_at,summary,snapshot_json) "
                        + "VALUES(?,?,?,?,?,?,?,?)", previous.getId(), revision, previous.getSourceIdentity(), type.name(),
                last.get().getTradeDate().toString(), now.toString(), summary, write(next));
    }

    public List<ReactionChange> changes(LocalDate date, long beforeId, int limit) {
        return jdbcTemplate.query("SELECT c.*,s.followed,s.snapshot_json AS sample_json FROM investment_reaction_change c "
                        + "JOIN investment_reaction_sample s ON s.id=c.sample_id WHERE c.detected_at>=? AND c.detected_at<? "
                        + "AND c.id<? AND s.state<>'ARCHIVED' ORDER BY c.id DESC LIMIT ?", (rs, n) -> {
            var change = new ReactionChange();
            var sample = read(rs.getString("sample_json"), ReactionSample.class);
            change.setId(rs.getLong("id"));
            change.setSampleId(rs.getLong("sample_id"));
            change.setEventKey(rs.getString("event_key"));
            change.setTitle(sample.getTitle());
            change.setInstrumentName(sample.getInstrumentName());
            change.setChangeType(ReactionChangeType.valueOf(rs.getString("change_type")));
            change.setTradeDate(LocalDate.parse(rs.getString("trade_date")));
            change.setDetectedAt(TimeUtil.localDateTime(rs, "detected_at"));
            change.setSummary(rs.getString("summary"));
            change.setFollowed(rs.getInt("followed") == 1);
            return change;
        }, date.atStartOfDay().toString(), date.plusDays(1).atStartOfDay().toString(), beforeId, Math.max(1, Math.min(100, limit)));
    }

    public List<ReactionSample> followed(long beforeId, int limit) {
        return jdbcTemplate.query("SELECT * FROM investment_reaction_sample WHERE followed=1 AND state<>'ARCHIVED' "
                + "AND id<? ORDER BY id DESC LIMIT ?", mapper, beforeId, Math.max(1, Math.min(100, limit)));
    }

    public boolean saveFailure(long id, int revision, String message, LocalDateTime attemptedAt) {
        ReactionSample sample = findById(id).orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));
        LocalDate end = sample.getCalculation() == null ? null : sample.getCalculation().getWindows().stream()
                .filter(window -> window.getSessions() == 5).map(ReactionWindow::getEndDate).findFirst().orElse(null);
        boolean pastWindow = end != null && !attemptedAt.toLocalDate().isBefore(end);
        boolean stop = pastWindow && !attemptedAt.toLocalDate().isBefore(end.plusDays(7));
        if (end == null && sample.getPublishedAt() != null && !attemptedAt.isBefore(sample.getPublishedAt().plusDays(28))) {
            stop = true;
        }
        return jdbcTemplate.update("UPDATE investment_reaction_sample SET last_attempt_at=?,refresh_error=?,revision=revision+1,"
                        + "completed=?,next_attempt_at=? WHERE id=? AND revision=? AND state=?", TimeUtil.text(attemptedAt), message,
                stop ? 1 : 0, pastWindow ? TimeUtil.text(attemptedAt.plusDays(1)) : null,
                id, revision, ReactionSampleState.OBSERVING.name()) == 1;
    }

    @Transactional(rollbackFor = Exception.class)
    public boolean exclude(long id, int revision, boolean excluded) {
        boolean updated = jdbcTemplate.update("UPDATE investment_reaction_sample SET excluded=?,revision=revision+1 WHERE id=? AND revision=?",
                excluded ? 1 : 0, id, revision) == 1;
        if (updated) {
            jdbcTemplate.update("DELETE FROM investment_news_withdrawn WHERE sample_id=?", id);
        }
        return updated;
    }

    public List<ReactionSource> sourceVersions(String eventKey) {
        return sourceVersions(eventKey, null);
    }

    public List<ReactionSource> sourceVersions(String eventKey, String caseKey) {
        return jdbcTemplate.query("SELECT * FROM investment_reaction_source_version WHERE event_key=? OR event_key IN "
                + "(SELECT source_identity FROM investment_reaction_sample WHERE case_key=? AND excluded=0 AND state<>'DRAFT') "
                + "ORDER BY id DESC LIMIT 100", (rs, n) -> {
            ReactionSource source = new ReactionSource();
            source.setOriginType(rs.getString("origin_type"));
            source.setOriginKey(rs.getString("origin_key"));
            source.setEventKey(rs.getString("event_key"));
            source.setTitle(rs.getString("title"));
            source.setBody(rs.getString("body"));
            source.setVersionId(rs.getLong("id"));
            source.setCapturedAt(TimeUtil.localDateTime(rs, "captured_at"));
            source.setPublishedAt(TimeUtil.localDateTime(rs, "published_at"));
            return source;
        }, eventKey, caseKey);
    }

    private String write(Object value) {
        try {
            return objectMapper.writeValueAsString(value);
        } catch (JsonProcessingException ex) {
            throw new BusinessException(ErrorCode.DATA_INTEGRITY_ERROR, "观察样本序列化失败", ex);
        }
    }

    private <T> T read(String value, Class<T> type) {
        try {
            return objectMapper.readValue(value, type);
        } catch (JsonProcessingException ex) {
            throw new BusinessException(ErrorCode.DATA_INTEGRITY_ERROR, "观察样本读取失败", ex);
        }
    }
}
