package com.finscope.service.investmentobservation;

import com.finscope.common.enums.investmentobservation.ReactionEventSubtype;
import com.finscope.common.enums.investmentobservation.ReactionSampleState;
import com.finscope.common.enums.investmentobservation.ReactionWindowStatus;
import com.finscope.common.exception.BusinessException;
import com.finscope.common.exception.ErrorCode;
import com.finscope.dao.instrument.InstrumentRepository;
import com.finscope.dao.investmentobservation.ReactionEventQueryRepository;
import com.finscope.dao.investmentobservation.ReactionSampleRepository;
import com.finscope.domain.investmentobservation.*;
import org.springframework.stereotype.Service;
import javax.annotation.Resource;
import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.LocalTime;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;

@Service
public class ReactionWorkspaceService {
    @Resource
    private ReactionSampleRepository repository;
    @Resource
    private ReactionRegistrationService registration;

    @Resource
    private ReactionEventQueryRepository eventQueries;

    @Resource
    private InstrumentRepository instruments;

    @Resource
    private com.finscope.dao.investmentobservation.ReactionBoardRepository board;

    public ReactionBoard board(ReactionBoardQuery query) {
        validatePage(query.search(), query.page(), query.size(), 0);
        if (query.view() == null || query.date() == null || query.date().getYear() < 1990
                || query.date().isAfter(LocalDate.now(ZoneId.of("Asia/Shanghai")))
                || !List.of(1, 3, 5).contains(query.sessions())) {
            throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID);
        }
        return board.read(query);
    }

    public long revision() {
        return eventQueries.currentRevision();
    }

    public ReactionEventPage query(ReactionEventQuery query) {
        if (query.getView() == null) {
            throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID);
        }
        validatePage(query.getQuery(), query.getPage(), query.getSize(), query.getAnchor());
        if (query.getStock() != null) {
            String code = query.getStock().strip().toUpperCase(Locale.ROOT);
            if (!code.matches("[0-9]{6}\\.(SH|SZ|BJ)")) {
                throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID);
            }
            query.setStock(code);
        }
        query.setQuery(query.getQuery().trim());
        return eventQueries.query(query);
    }

    public ReactionStockPage queryStocks(ReactionStockQuery query) {
        validatePage(query.getQuery(), query.getPage(), query.getSize(), query.getAnchor());
        query.setQuery(query.getQuery().strip());
        ReactionStockPage page = eventQueries.queryStocks(query);
        if (page.getTotal() == 0 && !query.getQuery().isEmpty() && !query.isTrackingOnly()) {
            page.setMatchedStock(findKnownStock(query.getQuery()));
        }
        return page;
    }

    private ReactionStockMatch findKnownStock(String search) {
        var matches = instruments.findAll().stream()
                .filter(instrument -> "STOCK".equals(instrument.getType())
                        && instrument.getMarket() != null && instrument.getMarket().matches("SH|SZ|BJ"))
                .filter(instrument -> search.equals(instrument.getName()) || search.equalsIgnoreCase(instrument.getCode())
                        || search.equalsIgnoreCase(instrument.getCode().replaceFirst("\\.(SH|SZ|BJ)$", "") + "." + instrument.getMarket()))
                .toList();
        if (matches.size() != 1) {
            return null;
        }
        var instrument = matches.get(0);
        var result = new ReactionStockMatch();
        result.setCode(instrument.getCode().replaceFirst("\\.(SH|SZ|BJ)$", "") + "." + instrument.getMarket());
        result.setName(instrument.getName());
        return result;
    }

    private void validatePage(String query, int page, int size, long anchor) {
        if (page < 1 || page > 100000 || size < 1 || size > 50 || anchor < 0
                || query == null || query.length() > 200) {
            throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID);
        }
    }

    public ReactionSample event(String key, String stock) {
        List<ReactionSample> samples = repository.findByIdentity(key);
        return samples.stream().filter(value -> stock == null || stock.equals(value.getInstrumentCode()))
                .findFirst().orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));
    }

    public ReactionSample exclude(long id, int revision, boolean excluded) {
        registration.require(id);
        if (!repository.exclude(id, revision, excluded)) {
            throw new BusinessException(ErrorCode.DATA_VERSION_CONFLICT);
        }
        return registration.require(id);
    }

    public List<ReactionSource> versions(long id) {
        ReactionSample sample = registration.require(id);
        return repository.sourceVersions(sample.getSourceIdentity(), historicalKey(sample));
    }

    public List<ReactionSample> peers(long id) {
        return repository.findByIdentity(registration.require(id).getSourceIdentity());
    }

    public List<ReactionSource> sources(long id) {
        ReactionSample sample = registration.require(id);
        return repository.sources(sample.getSourceIdentity(), historicalKey(sample));
    }

    public List<ReactionSample> follow(long id, boolean followed) {
        ReactionSample sample = registration.require(id);
        if (!repository.followEvent(sample.getSourceIdentity(), followed)) {
            throw new BusinessException(ErrorCode.DATA_VERSION_CONFLICT);
        }
        return peers(id);
    }

    public List<ReactionSample> followed(long beforeId) {
        validateCursor(beforeId);
        return repository.followed(beforeId, 100);
    }

    public List<ReactionChange> changes(LocalDate date, long beforeId) {
        validateCursor(beforeId);
        return repository.changes(date == null ? LocalDate.now(ZoneId.of("Asia/Shanghai")) : date, beforeId, 100);
    }

    public List<ReactionRelatedStage> overlaps(long id) {
        ReactionSample sample = registration.require(id);
        ReactionCalculation calculation = sample.getCalculation();
        if (calculation == null || calculation.getBaselineDate() == null || sample.getInstrumentCode().isBlank()) {
            return List.of();
        }
        return calculation.getWindows().stream()
                .filter(window -> window.getSessions() == 5 && window.getEndDate() != null)
                .findFirst().map(window -> repository.overlaps(sample, calculation.getBaselineDate(), window.getEndDate()))
                .orElseGet(List::of);
    }

    public ReactionHistoryComparison compare(long id, int sessions) {
        if (sessions != 1 && sessions != 3 && sessions != 5) {
            throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID);
        }
        ReactionSample target = registration.require(id);
        var distinct = new HashMap<String, ReactionSample>();
        ReactionEventSubtype subtype = subtype(target);
        ReactionHistoryComparison result = new ReactionHistoryComparison();
        result.setAsOf(target.getPublishedAt());
        if (target.isExcluded()) {
            result.setUnavailableReason("该样本已排除统计");
        } else if (subtype == null || !subtype.isSpecific()) {
            result.setUnavailableReason("此类关联包含不同性质的事项，缺少可比子类，暂不汇总收益");
        } else if (target.getPublishedAt() == null || target.getCalculation() == null) {
            result.setUnavailableReason("缺少公开时间或行情基准，暂不能匹配");
        } else {
            long cursor = 0;
            while (true) {
                List<ReactionSample> page = repository.comparableCandidates(subtype, cursor);
                for (ReactionSample candidate : page) {
                    if (eligible(target, candidate)) {
                        String key = caseIdentity(candidate) + "|" + candidate.getInstrumentCode();
                        distinct.merge(key, candidate, (first, next) -> next.getPublishedAt().isBefore(first.getPublishedAt()) ? next : first);
                    }
                }
                if (page.size() < 100) {
                    break;
                }
                cursor = page.get(page.size() - 1).getId();
            }
        }
        var eligible = distinct.values();
        result.setSessions(sessions);
        if (!target.isExcluded() && target.getHistoricalCase() != null && target.getHistoricalCase().topicKey() != null) {
            result.setRelatedStages(repository.relatedStages(target.getHistoricalCase(), target.getId()));
        }
        result.setSameCompany(group(target, eligible.stream().filter(value -> value.getInstrumentCode().equals(target.getInstrumentCode())).toList(), sessions));
        result.setOtherCompanies(group(target, eligible.stream().filter(value -> !value.getInstrumentCode().equals(target.getInstrumentCode())).toList(), sessions));
        return result;
    }

    private boolean eligible(ReactionSample target, ReactionSample candidate) {
        return !candidate.isExcluded() && candidate.getState() != ReactionSampleState.DRAFT && !target.getSourceIdentity().equals(candidate.getSourceIdentity())
                && !sameRepurchasePlan(target, candidate)
                && !caseIdentity(target).equals(caseIdentity(candidate))
                && candidate.getPublishedAt() != null && candidate.getPublishedAt().isBefore(target.getPublishedAt())
                && knownAt(candidate, target.getPublishedAt())
                && subtype(candidate) == subtype(target)
                && (candidate.getCalculation() == null || target.getCalculation().getBenchmarkCode().equals(candidate.getCalculation().getBenchmarkCode())
                && target.getCalculation().getMethodVersion().equals(candidate.getCalculation().getMethodVersion()));
    }

    private boolean knownAt(ReactionSample sample, java.time.LocalDateTime cutoff) {
        var known = sample.getFirstCapturedAt() == null ? sample.getRegisteredAt() : sample.getFirstCapturedAt();
        return known != null && !known.isAfter(cutoff);
    }

    private boolean sameRepurchasePlan(ReactionSample target, ReactionSample candidate) {
        return target.getEventType() == com.finscope.common.enums.investmentobservation.ReactionEventType.REPURCHASE
                && target.getHistoricalCase() != null && target.getHistoricalCase().topicKey() != null
                && candidate.getHistoricalCase() != null
                && target.getHistoricalCase().topicKey().equals(candidate.getHistoricalCase().topicKey());
    }

    private ReactionEventSubtype subtype(ReactionSample sample) {
        return sample.getHistoricalCase() == null ? sample.getEventSubtype() : sample.getHistoricalCase().subtype();
    }

    private String historicalKey(ReactionSample sample) {
        return sample.isExcluded() || sample.getHistoricalCase() == null ? null : sample.getHistoricalCase().key();
    }

    private String caseIdentity(ReactionSample sample) {
        String key = historicalKey(sample);
        return key == null ? "SOURCE:" + sample.getSourceIdentity() : "CASE:" + key;
    }

    private ReactionComparisonGroup group(ReactionSample target, List<ReactionSample> eligible, int sessions) {
        ReactionComparisonGroup result = new ReactionComparisonGroup();
        List<ReactionSample> strict = eligible.stream().filter(value -> timeBand(value) == timeBand(target)
                && beforeBand(value) != null && beforeBand(value).equals(beforeBand(target))).toList();
        boolean relaxed = strict.size() < 3 && strict.size() < eligible.size();
        List<ReactionSample> selected = relaxed ? eligible : strict;
        String criteria = relaxed ? "样本不足：放宽公开时段与事前相对表现；仍限定同事件子类、同基准、同计算口径"
                : "同事件子类、同公开时段、同事前相对表现分组、同基准及计算口径";
        result.setRelaxed(relaxed);
        result.setCriteria(criteria + "；缺失统计仅覆盖已选可比样本，无法判断可比性另列；按事件时间倒序选取有行情的展示案例，不按事后涨幅挑选");
        result.setBaseCandidateCount(eligible.size());
        result.setUnknownComparabilityCount((int) eligible.stream().filter(value -> beforeBand(value) == null).count());
        result.setSampleCount(selected.size());
        HashSet<String> events = new HashSet<>();
        HashSet<String> completeEvents = new HashSet<>();
        List<BigDecimal> returns = new ArrayList<>();
        List<ReactionSample> complete = new ArrayList<>();
        for (ReactionSample value : selected) {
            events.add(caseIdentity(value));
            ReactionWindow window = value.getCalculation() == null ? null : value.getCalculation().getWindows().stream()
                    .filter(item -> item.getSessions() == sessions).findFirst().orElse(null);
            if (window == null || window.getEndDate() == null) {
                result.setMissingCount(result.getMissingCount() + 1);
            } else if (!window.getEndDate().atTime(15, 0).isBefore(target.getPublishedAt())
                    || window.getStatus() == ReactionWindowStatus.NOT_DUE) {
                result.setNotDueCount(result.getNotDueCount() + 1);
            } else if (window.getStatus() == ReactionWindowStatus.READY && window.getRelativeReturnPp() != null) {
                complete.add(value);
                completeEvents.add(caseIdentity(value));
                returns.add(window.getRelativeReturnPp());
            } else {
                result.setMissingCount(result.getMissingCount() + 1);
            }
        }
        result.setEventCount(events.size());
        result.setCompleteEventCount(completeEvents.size());
        result.setCompleteCount(complete.size());
        result.setPositiveCount((int) returns.stream().filter(value -> value.signum() > 0).count());
        returns.sort(Comparator.naturalOrder());
        if (completeEvents.size() >= 3) {
            result.setMedian(quantile(returns, 0.5));
            result.setLowerQuartile(quantile(returns, 0.25));
            result.setUpperQuartile(quantile(returns, 0.75));
        }
        for (ReactionSample value : complete.stream().sorted(Comparator.comparing(ReactionSample::getPublishedAt).reversed()
                .thenComparing(ReactionSample::getId)).limit(4).toList()) {
            ReactionComparableCase item = new ReactionComparableCase();
            item.setSampleId(value.getId());
            item.setEventKey(value.getSourceIdentity());
            item.setTitle(value.getTitle());
            item.setInstrumentCode(value.getInstrumentCode());
            item.setInstrumentName(value.getInstrumentName());
            item.setPublishedAt(value.getPublishedAt());
            item.setMatchReason(criteria);
            item.setCalculation(pathUntil(value.getCalculation(), sessions, target.getPublishedAt()));
            result.getCases().add(item);
        }
        return result;
    }

    // 仅返回选定窗口内的路径，避免短窗口图表夹带后续价格、五日画像或结论。
    private ReactionCalculation pathUntil(ReactionCalculation source, int sessions, java.time.LocalDateTime cutoff) {
        var path = new ReactionCalculation();
        path.setAdjustment(source.getAdjustment());
        path.setMethodVersion(source.getMethodVersion());
        path.setBenchmarkCode(source.getBenchmarkCode());
        path.setBenchmarkName(source.getBenchmarkName());
        path.setBaselineDate(source.getBaselineDate());
        path.setFirstSession(source.getFirstSession());
        path.setPoints(source.getPoints().stream().filter(point -> point.getSession() <= sessions
                && point.getTradeDate() != null && point.getTradeDate().atTime(15, 0).isBefore(cutoff)).toList());
        path.setWindows(source.getWindows().stream().filter(window -> window.getSessions() <= sessions
                && window.getEndDate() != null && window.getEndDate().atTime(15, 0).isBefore(cutoff)).toList());
        return path;
    }

    private BigDecimal quantile(List<BigDecimal> values, double fraction) {
        double index = (values.size() - 1) * fraction;
        int low = (int) index;
        int high = Math.min(low + 1, values.size() - 1);
        return values.get(low).add(values.get(high).subtract(values.get(low)).multiply(BigDecimal.valueOf(index - low)));
    }

    private Integer beforeBand(ReactionSample sample) {
        ReactionProfile profile = sample.getCalculation() == null ? null : sample.getCalculation().getProfile();
        if (profile == null || profile.getBeforeRelativePp() == null) {
            return null;
        }
        double value = profile.getBeforeRelativePp().doubleValue();
        return value >= 2 ? 1 : value <= -2 ? -1 : 0;
    }

    private void validateCursor(long beforeId) {
        if (beforeId <= 0) {
            throw new BusinessException(ErrorCode.REQUEST_PARAMETER_INVALID);
        }
    }

    private int timeBand(ReactionSample sample) {
        if (sample.getCalculation() != null && sample.getCalculation().getFirstSession() != null
                && sample.getCalculation().getBaselineDate() != null
                && !sample.getPublishedAt().toLocalDate().equals(sample.getCalculation().getFirstSession())
                && !sample.getPublishedAt().toLocalDate().equals(sample.getCalculation().getBaselineDate())) {
            return 3;
        }
        LocalTime time = sample.getPublishedAt().toLocalTime();
        return time.isBefore(LocalTime.of(9, 30)) ? 0 : time.isBefore(LocalTime.of(15, 0)) ? 1 : 2;
    }
}
