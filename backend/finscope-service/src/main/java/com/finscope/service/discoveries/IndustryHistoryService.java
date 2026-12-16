package com.finscope.service.discoveries;

import com.finscope.common.enums.discoveries.IndustryFeed;
import com.finscope.common.enums.discoveries.IndustryIndicator;
import com.finscope.dao.discoveries.DiscoveryRepository;
import com.finscope.dao.discoveries.IndustryArchive;
import com.finscope.domain.discoveries.IndustryHistory;
import com.finscope.rpc.discoveries.IndustryHistoryClient;
import lombok.extern.slf4j.Slf4j;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;

import javax.annotation.Resource;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.concurrent.Executor;
import java.util.concurrent.atomic.AtomicBoolean;

@Slf4j
@Service
public class IndustryHistoryService {
    @Resource
    private IndustryArchive archive;
    @Resource
    private IndustryHistoryClient client;
    @Resource
    private DiscoveryRepository evidence;
    @Resource
    private Executor quoteTaskExecutor;
    private final AtomicBoolean running = new AtomicBoolean();
    private LocalDateTime nextCheck;
    private IndustryHistory snapshot;
    private LocalDate newsDay;

    public synchronized IndustryHistory history() {
        if (snapshot == null) {
            snapshot = new IndustryHistory(archive.history(), List.of());
        }
        return snapshot;
    }

    @Scheduled(initialDelay = 10000, fixedDelay = 900000)
    public void schedule() {
        if (!running.compareAndSet(false, true)) {
            return;
        }
        try {
            quoteTaskExecutor.execute(() -> {
                try {
                    refresh(LocalDateTime.now(ZoneId.of("Asia/Shanghai")));
                } catch (RuntimeException error) {
                    log.warn("产业数据更新失败，保留原档案", error);
                } finally {
                    running.set(false);
                }
            });
        } catch (RuntimeException error) {
            running.set(false);
            throw error;
        }
    }

    private synchronized void publish(List<String> failed) {
        snapshot = new IndustryHistory(archive.history(), List.copyOf(failed));
    }

    private int collectNews(LocalDateTime now) {
        try {
            var today = now.toLocalDate();
            var news = evidence.industryNews(today.minusDays(today.equals(newsDay) ? 1 : 7).toString(), now.toString());
            archive.saveReadings(TopicDigest.collect(news, false).topics());
            newsDay = today;
            return news.size();
        } catch (RuntimeException error) {
            log.warn("产业快讯归档失败，下一轮重试", error);
            return 0;
        }
    }

    void refresh(LocalDateTime now) {
        LocalDate today = now.toLocalDate();
        int count = collectNews(now);
        if (nextCheck != null && now.isBefore(nextCheck)) {
            return;
        }
        var current = history();
        var stored = new HashMap<String, IndustryHistory.Series>();
        current.series().forEach(row -> stored.put(row.symbol(), row));
        List<String> failed = new ArrayList<>();
        int updated = 0;
        for (var item : IndustryIndicator.values()) {
            int hour = item.feed == IndustryFeed.FREIGHT ? 22 : 16;
            LocalDate through = now.getHour() >= hour ? today : today.minusDays(1);
            while (through.getDayOfWeek().getValue() > 5) {
                through = through.minusDays(1);
            }
            var cached = stored.get(item.symbol);
            if (cached != null && cached.values().containsKey(through.toString())) {
                continue;
            }
            try {
                var rows = client.load(item, through);
                archive.save(item, rows);
                updated++;
                if (!through.equals(rows.lastKey())) {
                    failed.add(item.symbol);
                }
            } catch (RuntimeException error) {
                failed.add(item.symbol);
                log.warn("产业序列 {} 未更新，保留已有读数，原因 {}", item.symbol, error.getMessage());
            }
            if (Thread.currentThread().isInterrupted()) {
                return;
            }
        }
        if (updated > 0 || !current.unavailable().equals(failed)) {
            publish(failed);
        }
        nextCheck = now.withMinute(0).withSecond(0).withNano(0).plusHours(1);
        log.info("产业档案截至 {}，候选快讯 {}，更新序列 {}，未更新 {}", now, count, updated, failed);
    }
}
