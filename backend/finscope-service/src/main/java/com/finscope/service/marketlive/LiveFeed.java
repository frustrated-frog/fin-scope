package com.finscope.service.marketlive;

import com.finscope.dao.discoveries.DiscoveryRepository;
import com.finscope.dao.instrument.WatchlistRepository;
import com.finscope.dao.marketlive.LiveObservationRepository;
import com.finscope.domain.instrument.SectorCategory;
import com.finscope.domain.marketdata.MarketDataQualityStatus;
import com.finscope.domain.marketlive.LivePanel.Breadth;
import com.finscope.domain.marketlive.LivePanel.Source;
import com.finscope.domain.marketlive.MinuteLine;
import com.finscope.rpc.marketintel.ProviderContractException;
import com.finscope.rpc.marketlive.MarketMinuteClient;
import com.finscope.service.marketdata.MarketDataGateway;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import javax.annotation.Resource;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.Executor;
import java.util.concurrent.TimeUnit;

import static com.finscope.domain.marketlive.MinuteLine.time;

@Service
@Slf4j
public class LiveFeed {
    private static final List<String> INDEX = List.of("sh000300", "sh000001", "sz399001", "sz399006");
    @Resource
    private DiscoveryRepository discoveryRepository;
    @Resource
    private WatchlistRepository watchlistRepository;
    @Resource
    private MarketMinuteClient minutes;
    @Resource
    private MarketDataGateway gateway;
    @Resource
    private LiveObservationRepository archive;
    @Resource
    private Executor marketLiveExecutor;
    private LocalDate catalogDay;
    private LocalDate breadthDay;
    private Map<Integer, Map<String, Breadth>> observed = Map.of();
    private List<String> industry = List.of();

    record Batch(Map<String, MinuteLine> lines, List<Source> sources,
                 Map<Integer, Map<String, Breadth>> breadth, List<String> warnings, int industries) {
        int end() {
            return lines.values().stream().mapToInt(line -> line.bars().lastKey()).max().orElse(-1);
        }
    }

    private List<String> localIndustries() {
        var rows = discoveryRepository.sectors();
        return rows.stream().filter(row -> row.day().equals(rows.getFirst().day()))
                .map(row -> "bk_" + row.code()).filter(s -> s.matches("bk_88[0-9]{4}")).distinct().toList();
    }

    Batch replay(LocalDate day) {
        var lines = archive.restore(day);
        int industries = (int) lines.values().stream().filter(MinuteLine::industry).count();
        return new Batch(lines, List.of(), archive.history(day), List.of("仅展示本地保存的分时，未采集新行情。"),
                Math.max(industries, localIndustries().size()));
    }

    // Called only by the single refresh worker. Membership is independent of the day's quotes.
    Batch load(LiveSession session, LocalDateTime now, Map<String, MinuteLine> prior) {
        var warnings = new ArrayList<String>();
        if (prior.isEmpty()) {
            try {
                prior = archive.restore(session.day());
            } catch (RuntimeException error) {
                log.warn("分时归档读取失败 day={}", session.day(), error);
                warnings.add("本地分时缓存暂不可用。");
            }
        }
        if (!session.day().equals(catalogDay) || industry.isEmpty()) {
            industry = localIndustries();
            if (industry.isEmpty()) {
                var snapshot = gateway.fetchSectorCatalog(SectorCategory.INDUSTRY, false).getSnapshot();
                if (snapshot != null) {
                    industry = snapshot.getEntries().stream().map(row -> "bk_" + row.getCode())
                            .filter(s -> s.matches("bk_88[0-9]{4}")).distinct().toList();
                }
            }
            catalogDay = session.day();
        }
        var stocks = watchlistRepository.findByTypes(List.of("STOCK")).stream()
                .filter(i -> "SH".equals(i.getMarket()) || "SZ".equals(i.getMarket()))
                .map(i -> "hs_" + i.getCode()).filter(s -> s.matches("hs_[036][0-9]{5}")).distinct().limit(100).toList();
        var width = session.polling() ? CompletableFuture.supplyAsync(() -> sample(now), marketLiveExecutor)
                .completeOnTimeout(Map.of(), 6, TimeUnit.SECONDS) : CompletableFuture.<Map<String, Breadth>>completedFuture(Map.of());
        var batches = new ArrayList<CompletableFuture<List<MinuteLine>>>();
        INDEX.forEach(code -> batches.add(fetch(List.of(code))));
        for (var codes : List.of(industry, stocks)) {
            for (int i = 0; i < codes.size(); i += MarketMinuteClient.BATCH) {
                batches.add(fetch(codes.subList(i, Math.min(codes.size(), i + MarketMinuteClient.BATCH))));
            }
        }
        Map<String, MinuteLine> lines = new LinkedHashMap<>();
        for (var batch : batches) {
            for (var line : batch.join()) {
                if (!line.day().equals(session.day())) {
                    continue;
                }
                var valid = line.bars().headMap(session.minute(), true);
                if (!valid.isEmpty()) {
                    // Do not publish TreeMap range views. Their lazily cached sizes race under parallel reads.
                    var frozen = Collections.unmodifiableNavigableMap(new TreeMap<>(valid));
                    lines.put(line.code(), new MinuteLine(line.code(), line.name(), line.day(), line.previous(), frozen));
                }
            }
        }
        var sources = List.of(source("腾讯 · 指数", INDEX, lines, session.minute()),
                source("同花顺 · 行业", industry, lines, session.minute()),
                source("同花顺 · 自选", stocks, lines, session.minute()));
        if (industry.isEmpty()) {
            warnings.add("本机暂无行业目录，请在市场观察补刷新最近的收盘快照。");
        }
        // The source counts above never include restored bars.
        int reused = 0;
        for (var codes : List.of(INDEX, industry, stocks)) {
            for (var code : codes) {
                var old = prior.get(code);
                var current = lines.get(code);
                if (old == null || !old.day().equals(session.day()) || old.bars().lastKey() > session.minute()) {
                    continue;
                }
                if (current == null) {
                    lines.put(code, old);
                    reused++;
                } else if (old.previous() == current.previous() && !current.bars().keySet().containsAll(old.bars().keySet())) {
                    var merged = new TreeMap<>(old.bars());
                    merged.putAll(current.bars());
                    lines.put(code, new MinuteLine(code, current.name(), current.day(), current.previous(),
                            Collections.unmodifiableNavigableMap(merged)));
                    reused++;
                }
            }
        }
        if (reused > 0) {
            warnings.add(reused + " 个标的沿用同日已核验的分时点，缺少目标分钟的标的不参与本期比较。");
        }
        try {
            archive.save(session.day(), lines, prior);
        } catch (RuntimeException error) {
            log.warn("分时归档更新失败 day={}", session.day(), error);
            warnings.add("本地分时缓存更新失败。");
        }
        var sample = width.join();
        if (session.polling() && sample.isEmpty()) {
            warnings.add("本分钟缺少同步涨跌家数，暂停扩散识别。");
        }
        Map<Integer, Map<String, Breadth>> history = Map.of();
        try {
            if (!session.day().equals(breadthDay)) {
                observed = archive.history(session.day());
                breadthDay = session.day();
            }
            if (!sample.isEmpty()) {
                var combined = new HashMap<>(observed.getOrDefault(session.minute(), Map.of()));
                sample.forEach(combined::putIfAbsent);
                if (!combined.equals(observed.get(session.minute()))) {
                    archive.capture(session.day(), session.minute(), sample);
                    observed = new HashMap<>(observed);
                    observed.put(session.minute(), combined);
                }
            }
            history = observed;
        } catch (RuntimeException ex) {
            log.warn("盘中广度存档失败 day={}", session.day(), ex);
            warnings.add("涨跌家数存档暂不可用。");
        }
        return new Batch(lines, sources, history, warnings, industry.size());
    }

    private CompletableFuture<List<MinuteLine>> fetch(List<String> codes) {
        return CompletableFuture.supplyAsync(() -> minutes.fetch(codes), marketLiveExecutor)
                .orTimeout(22, TimeUnit.SECONDS).exceptionally(error -> {
                    log.warn("分钟行情批次未完成 first={} size={} error={}", codes.getFirst(),
                            codes.size(), error.getCause() instanceof ProviderContractException failure
                                    ? failure.getErrorType() : error.getClass().getSimpleName());
                    return List.of();
                });
    }

    private Map<String, Breadth> sample(LocalDateTime now) {
        Map<String, Breadth> result = new LinkedHashMap<>();
        try {
            var quote = gateway.fetchSectorCatalog(SectorCategory.INDUSTRY, false);
            var snapshot = quote.getSnapshot();
            if (snapshot == null || quote.getQualityStatus() != MarketDataQualityStatus.FRESH_PRIMARY
                    || !snapshot.getRetrievedAt().withSecond(0).withNano(0).equals(now.withSecond(0).withNano(0))) {
                return Map.of();
            }
            for (var row : snapshot.getEntries()) {
                Integer up = row.getAdvanceCount();
                Integer down = row.getDeclineCount();
                Double daily = row.getChangePct();
                if (up != null && down != null && up >= 0 && down >= 0 && up + down >= 5
                        && daily != null && Double.isFinite(daily) && row.getCode().matches("88[0-9]{4}")) {
                    result.put("bk_" + row.getCode(), new Breadth(up, down, daily, snapshot.getRetrievedAt().getSecond()));
                }
            }
        } catch (RuntimeException ex) {
            log.warn("盘中涨跌家数采样失败 minute={}", now, ex);
        }
        return result;
    }

    private Source source(String name, List<String> codes, Map<String, MinuteLine> lines, int target) {
        var missing = new ArrayList<String>();
        int oldest = Integer.MAX_VALUE;
        int newest = -1;
        for (var code : codes) {
            var line = lines.get(code);
            if (line == null || !line.bars().containsKey(target)) {
                missing.add(code);
            }
            if (line != null) {
                int t = line.bars().lastKey();
                oldest = Math.min(oldest, t);
                newest = Math.max(newest, t);
            }
        }
        return new Source(name, codes.size(), codes.size() - missing.size(), newest < 0 ? null : time(oldest),
                newest < 0 ? null : time(newest), missing);
    }
}
