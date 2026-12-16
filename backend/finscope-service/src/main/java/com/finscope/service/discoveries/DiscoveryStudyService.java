package com.finscope.service.discoveries;

import com.fasterxml.jackson.databind.node.MissingNode;
import com.finscope.common.exception.ResourceNotFoundException;
import com.finscope.dao.discoveries.IndustryArchive;
import com.finscope.domain.discoveries.DiscoveryStudy;
import com.finscope.domain.discoveries.DiscoveryStudy.Event;
import com.finscope.domain.discoveries.Transmission;
import lombok.extern.slf4j.Slf4j;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;

import javax.annotation.Resource;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import java.util.concurrent.Executor;
import java.util.concurrent.atomic.AtomicBoolean;

@Service
@Slf4j
public class DiscoveryStudyService {
    @Resource
    private DiscoveryService discoveries;
    @Resource
    private IndustryArchive archive;
    @Resource
    private StudyHistory history;
    @Resource
    private Executor quoteTaskExecutor;
    private final AtomicBoolean running = new AtomicBoolean();
    private volatile Snapshot latest;
    private StudyHistory.Prices prices;
    private LocalDateTime checkAfter;

    private record Snapshot(DiscoveryStudy index, Transmission routes, StudyBook book) {}

    public DiscoveryStudy index() {
        var snapshot = latest;
        return snapshot == null ? new DiscoveryStudy(null, null, List.of(), Set.of(), List.of("正在准备异象档案")) : snapshot.index;
    }

    public DiscoveryStudy.Review review(long id) {
        var snapshot = latest;
        if (snapshot == null) {
            throw new ResourceNotFoundException("正在准备异象档案");
        }
        return snapshot.book.review(id);
    }

    public Transmission routes() {
        var snapshot = latest;
        return snapshot == null ? new Transmission(null, null, null, null, null, List.of(), List.of("正在准备行业日线")) : snapshot.routes;
    }

    @Scheduled(initialDelay = 15000, fixedDelay = 300000)
    public void schedule() {
        if (running.compareAndSet(false, true)) {
            try {
                quoteTaskExecutor.execute(() -> {
                    try {
                        refresh(LocalDateTime.now(ZoneId.of("Asia/Shanghai")));
                    } catch (RuntimeException error) {
                        log.warn("异象验证未完成，保留上轮结果", error);
                    } finally {
                        running.set(false);
                    }
                });
            } catch (RuntimeException rejected) {
                running.set(false);
                throw rejected;
            }
        }
    }

    void refresh(LocalDateTime now) {
        var scan = discoveries.current();
        var screened = archive.screened();
        var changes = scan.analysis().changes(screened);
        int added = archive.capture(scan.analysis().fresh(screened), changes, now);
        screened.putAll(changes);
        var events = archive.events();
        var through = now.toLocalDate().minusDays(now.getHour() < 16 ? 1 : 0);
        while (through.getDayOfWeek().getValue() > 5) {
            through = through.minusDays(1);
        }
        boolean refresh = prices == null || !now.isBefore(checkAfter) || added > 0;
        if (refresh) {
            prices = history.load(scan.sectors(), events, through);
            checkAfter = now.truncatedTo(ChronoUnit.HOURS).plusHours(1);
        }
        var book = new StudyBook(scan, prices.data(), events, archive.outcomes(), screened, through.toString());
        var settled = book.settle();
        archive.settle(settled);
        var warnings = new ArrayList<>(prices.warnings());
        if (!scan.input().unavailable().isEmpty()) {
            warnings.add("产业序列未更新 · " + String.join("、", scan.input().unavailable()));
        }
        var summary = new DiscoveryStudy(scan.analysis().radar().scannedAt(),
                book.calendar.isEmpty() ? null : book.calendar.getLast(), events, book.completed(), List.copyOf(warnings));
        var routes = latest == null ? null : latest.routes;
        if (refresh || routes == null) {
            try {
                routes = IndustryRoutes.build(book, discoveries.industries(), warnings);
            } catch (RuntimeException error) {
                log.warn("行业财报暂不可用", error);
                warnings.add("行业财报暂缺，保留市场对照");
                routes = IndustryRoutes.build(book, MissingNode.getInstance(), warnings);
            }
        }
        latest = new Snapshot(summary, routes, book);
        log.info("异象档案 {} 新增 {}，补全窗口 {}，基准截至 {}", events.size(), added, settled.size(), summary.asOf());
    }
}
