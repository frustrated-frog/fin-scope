package com.finscope.service.marketlive;

import com.finscope.common.enums.marketlive.FollowState;
import com.finscope.common.exception.ResourceNotFoundException;
import com.finscope.dao.marketlive.LiveObservationRepository;
import com.finscope.dao.marketlive.PulseNewsRepository;
import com.finscope.domain.marketlive.PulseNews;
import com.finscope.domain.marketlive.LiveAnalysis;
import com.finscope.domain.marketlive.MinuteSample;
import com.finscope.domain.marketlive.PulseHistory;
import com.finscope.domain.marketlive.PulseStructure;
import com.finscope.domain.marketlive.PulseTrack;
import com.finscope.domain.marketlive.LivePanel;
import com.finscope.domain.marketlive.LivePanel.Trace;
import com.finscope.domain.marketlive.MinuteLine;
import com.finscope.rpc.marketintel.ProviderContractException;
import com.finscope.rpc.quote.PythonTradingCalendarClient;
import com.finscope.service.cache.ViewRevisionService;
import lombok.extern.slf4j.Slf4j;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;

import javax.annotation.Resource;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Executor;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Function;

import static com.finscope.domain.marketlive.MinuteLine.time;

@Service
@Slf4j
public class MarketLiveService {
    private static final ZoneId CHINA = ZoneId.of("Asia/Shanghai");
    @Resource
    private LiveFeed feed;
    @Resource
    private LiveObservationRepository archive;
    @Resource
    private PulseNewsRepository headlines;
    @Resource
    private Executor quoteTaskExecutor;
    @Resource
    private PythonTradingCalendarClient calendar;
    @Resource
    private ViewRevisionService revisions;
    private final AtomicBoolean running = new AtomicBoolean();
    private volatile LocalDateTime next = LocalDateTime.MIN;
    private volatile Snapshot latest;
    private volatile String failure;
    private int quietRetries;
    private LocalDate reference;
    private LocalDate tradingDay;
    private LocalDate historyDay;
    private Map<LocalDate, Map<String, MinuteSample>> baselines;

    private record Snapshot(LiveSession session, LiveFeed.Batch batch, int end, String sampled,
                            PulseEngine engine, Map<Integer, PulseEngine.Frame> frames,
                            Map<Integer, PulseStructure> structure, Map<Integer, List<PulseTrack>> tracks,
                            Map<Integer, PulseHistory> history, Map<Integer, PulseHistory> sameSide,
                            Map<Integer, PulseNews> news, Map<Integer, HeadlineMatcher.Book> books) {}

    private Snapshot checked(int span, Integer minute) {
        var data = latest;
        if (!PulseEngine.SPANS.contains(span)) {
            throw new IllegalArgumentException("仅支持 1、3、5、15、30 分钟");
        }
        if (minute != null && (!MinuteLine.tradingMinute(minute) || data != null && minute > data.end)) {
            throw new IllegalArgumentException("请选择已有交易分钟");
        }
        return data;
    }

    private <T> LiveAnalysis<T> analyze(int span, int minute, Function<Snapshot, Map<Integer, T>> cache,
                                        Function<Snapshot, T> read) {
        var data = checked(span, minute);
        if (data == null) {
            throw new ResourceNotFoundException("正在等候分钟行情");
        }
        T value = data.end == minute ? cache.apply(data).computeIfAbsent(span, key -> read.apply(data)) : read.apply(data);
        return new LiveAnalysis<>(data.session.day().toString(), time(minute), data.sampled, value);
    }

    public LiveAnalysis<PulseStructure> structure(int span, int minute) {
        return analyze(span, minute, Snapshot::structure, data -> new StructureEngine(data.engine).read(minute, span));
    }

    public LiveAnalysis<PulseTrack.Page> tracking(int span, int minute, String query, String phase, FollowState state, int page) {
        if (page < 1 || query.length() > 64 || phase.length() > 16) {
            throw new IllegalArgumentException("追踪筛选参数无效");
        }
        var tracks = analyze(span, minute, Snapshot::tracks, data -> new TrackingEngine(data.engine).read(minute, span));
        return new LiveAnalysis<>(tracks.day(), tracks.asOf(), tracks.sampledAt(),
                TrackingEngine.filter(tracks.value(), query.trim(), phase, state, page));
    }

    private synchronized Map<LocalDate, Map<String, MinuteSample>> historyBefore(LocalDate day) {
        if (!day.equals(historyDay)) {
            baselines = archive.baselines(day);
            historyDay = day;
        }
        return baselines;
    }

    public LiveAnalysis<PulseHistory> history(int span, int minute, boolean sameSide) {
        return analyze(span, minute, sameSide ? Snapshot::sameSide : Snapshot::history,
                data -> new HistoryEngine(minute, span).read(data.engine, historyBefore(data.session.day()), sameSide));
    }

    public LiveAnalysis<PulseNews> news(int span, int minute) {
        var data = checked(span, minute);
        if (data == null) {
            throw new ResourceNotFoundException("正在等候分钟行情");
        }
        var result = minute == data.end && !data.session.polling()
                ? data.news.computeIfAbsent(span, key -> linkNews(data, minute, key))
                : linkNews(data, minute, span);
        return new LiveAnalysis<>(data.session.day().toString(), time(minute), data.sampled, result);
    }

    private PulseNews linkNews(Snapshot data, int minute, int span) {
        var day = data.session.day();
        var book = data.session.polling() ? loadBook(data, minute) : closedBook(data);
        if (book.truncated() && minute != data.end) {
            book = loadBook(data, minute);
        }
        var tracking = new TrackingEngine(data.engine);
        var tracks = minute == data.end ? data.tracks.computeIfAbsent(span, n -> tracking.read(minute, n))
                : tracking.read(minute, span);
        var response = new NewsResponse(data.engine, tracks);
        var marks = archive.priorMarks(day);
        if (!marks.isEmpty()) {
            response.compare(marks, historyBefore(day));
        }
        return response.read(minute, span, book.counts()[minute], book.truncated(), book.through(minute));
    }

    private HeadlineMatcher.Book closedBook(Snapshot data) {
        return data.books.computeIfAbsent(data.end, minute -> loadBook(data, minute));
    }

    private HeadlineMatcher.Book loadBook(Snapshot data, int minute) {
        var reports = headlines.firstEditions(data.session.day(), minute);
        var now = LocalDateTime.now(CHINA);
        var visible = reports.stream().limit(PulseNewsRepository.LIMIT).filter(r -> !r.visible().isAfter(now)).toList();
        return new HeadlineMatcher(data.batch.lines()).index(visible, data.session.day(), minute,
                reports.size() > PulseNewsRepository.LIMIT);
    }

    private void captureNews(Snapshot data) {
        var day = data.session.day();
        try {
            var book = closedBook(data);
            if (book.truncated()) {
                log.warn("新闻超出单日读取上限，跳过同类样本归档 day={}", day);
                return;
            }
            archive.saveMarks(NewsResponse.marks(day, book.matches()), !partial(data.batch));
        } catch (RuntimeException error) {
            log.warn("盘中新闻样本归档失败 day={}", day, error);
        }
    }

    public LivePanel panel(int span, Integer minute) {
        var data = checked(span, minute);
        String error = failure;
        if (data == null) {
            return new LivePanel(null, null, null, null, "等待行情", span, 0, List.of(), List.of(), List.of(),
                    List.of(error == null ? "正在核对交易日并读取分时" : error));
        }
        int at = minute == null ? data.end : minute;
        var frame = at < 0 ? new PulseEngine.Frame(0, List.of(), List.of())
                : at == data.end ? data.frames.computeIfAbsent(span, n -> data.engine.frame(data.end, n))
                : data.engine.frame(at, span);
        var warnings = new ArrayList<>(data.batch.warnings());
        if (error != null) {
            warnings.add(error);
        }
        if (data.end < data.session.minute()) {
            warnings.add(data.end < 0 ? "没有通过日期与时点校验的分时数据。" : "目标分钟尚未到齐，展示最近有效行情。");
        }
        return new LivePanel(data.session.day().toString(), time(data.session.minute()),
                at < 0 ? null : time(at), data.sampled, data.session.label(), span,
                frame.ranked(), data.batch.sources(), frame.rows(), frame.signals(), warnings);
    }

    public Trace trace(String code) {
        var data = latest;
        MinuteLine line = data == null ? null : data.batch.lines().get(code);
        if (line == null) {
            throw new ResourceNotFoundException("该标的暂无可用分时");
        }
        int size = line.bars().size();
        var times = new ArrayList<String>(size);
        var prices = new ArrayList<Double>(size);
        var amounts = new ArrayList<Double>(size);
        line.bars().forEach((minute, bar) -> {
            times.add(time(minute));
            prices.add(bar.price());
            amounts.add(bar.amount());
        });
        return new Trace(line.day().toString(), code, line.previous(), times, prices, amounts);
    }

    @Scheduled(initialDelayString = "${finscope.market-live.initial-delay-ms:4000}", fixedDelay = 3000)
    public void schedule() {
        var now = LocalDateTime.now(CHINA);
        if (now.isBefore(next) || !running.compareAndSet(false, true)) {
            return;
        }
        try {
            quoteTaskExecutor.execute(() -> {
                try {
                    refresh(LocalDateTime.now(CHINA));
                } catch (RuntimeException error) {
                    failure = "本轮采集失败，等待重试。请核对数据日期。";
                    next = LocalDateTime.now(CHINA).plusMinutes(1);
                    log.warn("盘中脉搏刷新失败 retry={}", next, error);
                } finally {
                    running.set(false);
                }
            });
        } catch (RuntimeException rejected) {
            running.set(false);
            throw rejected;
        }
    }

    private boolean partial(LiveFeed.Batch batch) {
        return batch.sources().stream().anyMatch(s -> s.ready() < s.expected());
    }

    private Snapshot snapshot(LiveSession current, LiveFeed.Batch batch, LocalDateTime now) {
        int end = batch.end();
        var engine = new PulseEngine(batch.lines(), batch.breadth(), batch.industries());
        var snapshot = new Snapshot(current, batch, end, now.truncatedTo(ChronoUnit.SECONDS).toString(),
                engine, new ConcurrentHashMap<>(), new ConcurrentHashMap<>(), new ConcurrentHashMap<>(),
                new ConcurrentHashMap<>(), new ConcurrentHashMap<>(), new ConcurrentHashMap<>(), new ConcurrentHashMap<>());
        if (end >= 0) {
            snapshot.frames.put(5, engine.frame(end, 5));
        }
        return snapshot;
    }

    // A saved date is evidence for playback only. Never advance the calendar or archive on this path.
    private void restoreReplay(LocalDateTime now, LocalDate ref) {
        LocalDate day = archive.cachedDay();
        if (day == null || !day.isBefore(ref)) {
            return;
        }
        var batch = feed.replay(day);
        int end = batch.end();
        if (MinuteLine.tradingMinute(end) && end <= LiveSession.at(now, day).minute()) {
            latest = snapshot(new LiveSession(day, end, "本地回放", false), batch, now);
        }
    }

    void refresh(LocalDateTime now) {
        LocalDate ref = LiveSession.reference(now);
        if (!ref.equals(reference)) {
            try {
                tradingDay = calendar.previousSession(ref);
            } catch (ProviderContractException error) {
                failure = "交易日历暂不可用，正在重试，请核对数据日期。";
                next = now.plusMinutes(1);
                log.warn("盘中脉搏交易日历不可用 retry={} reason={}", next, error.getMessage());
                if (latest == null) {
                    restoreReplay(now, ref);
                }
                return;
            }
            reference = ref;
        }
        var current = LiveSession.at(now, tradingDay);
        var old = latest;
        boolean unchanged = old != null && current.equals(old.session);
        if (!unchanged) {
            quietRetries = 0;
        }
        if (unchanged && !current.polling() && failure == null
                && (quietRetries >= 2 || !partial(old.batch))) {
            next = now.plusMinutes(1).truncatedTo(ChronoUnit.MINUTES).plusSeconds(6);
            return;
        }
        long start = System.nanoTime();
        var batch = feed.load(current, now, old == null ? Map.of() : old.batch.lines());
        var snapshot = snapshot(current, batch, now);
        latest = snapshot;
        failure = null;
        if (!current.polling()) {
            quietRetries++;
        }
        boolean partial = partial(batch);
        var minute = now.truncatedTo(ChronoUnit.MINUTES);
        next = current.polling() && partial && now.getSecond() < 30 ? minute.plusSeconds(33)
                : minute.plusMinutes(1).plusSeconds(6);
        log.info("盘中脉搏 day={} target={} ready={} missing={} costMs={}", tradingDay, time(current.minute()),
                batch.sources().stream().mapToInt(LivePanel.Source::ready).sum(),
                batch.sources().stream().mapToInt(s -> s.missing().size()).sum(), (System.nanoTime() - start) / 1_000_000);
        try {
            revisions.invalidate("market-live", now);
        } catch (RuntimeException error) {
            log.warn("盘中脉搏快照已更新，版本通知失败", error);
        }
        if (snapshot.end == MinuteLine.CLOSE) {
            captureNews(snapshot);
        }
    }
}
