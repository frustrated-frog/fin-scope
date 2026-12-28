package com.finscope.service.quant.discovery;

import com.finscope.common.enums.quant.StockDiscoveryArchiveStatus;
import com.finscope.dao.quant.StockDiscoveryRepository;
import com.finscope.domain.quant.discovery.StockDiscoveryArchiveSummary;
import com.finscope.domain.quant.discovery.StockDiscoveryEventPublisher;
import com.finscope.domain.quant.discovery.StockDiscoveryReport;
import com.finscope.domain.quant.discovery.StockDiscoveryRequestedEvent;
import com.finscope.domain.quant.discovery.StockDiscoveryRun;
import com.finscope.rpc.quant.PythonStockDiscoveryClient;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.beans.factory.annotation.Value;

import javax.annotation.Resource;
import java.time.Duration;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Executor;

@Slf4j
@Service
public class StockDiscoveryService {
    public static final String POLICY_VERSION = "stock-discovery-v8-calibration-audit";
    private static final Duration MINIMUM_LEASE = Duration.ofMinutes(30);
    private static final Duration RESPONSE_MARGIN = Duration.ofMinutes(1);
    // Only local lease metadata. The database still owns the claim and all terminal transitions.
    private final Map<String, Long> localAttemptStarts = new ConcurrentHashMap<>();
    @Value("${finscope.stock-discovery.max-attempts:3}")
    private int maxAttempts = 3;
    @Value("${finscope.python-market-data.discovery-timeout-ms:900000}")
    private long discoveryTimeoutMs = 900000;
    @Resource
    private StockDiscoveryRepository repository;
    @Resource
    private StockDiscoveryEventPublisher publisher;
    @Resource
    private PythonStockDiscoveryClient client;
    @Resource(name = "stockDiscoveryExecutor")
    private Executor fallbackExecutor;

    public StockDiscoveryRun schedule(LocalDate businessDate, String triggerType) {
        String runKey = businessDate + ":" + POLICY_VERSION;
        StockDiscoveryRun run = repository.createIfAbsent(
                runKey, businessDate, 6000d, POLICY_VERSION, triggerType);
        if ("SUCCEEDED".equals(run.getStatus()) || "RUNNING".equals(run.getStatus())
                || run.getAttemptCount() >= Math.max(1, maxAttempts)) {
            return run;
        }
        StockDiscoveryRequestedEvent event = event(run);
        boolean delivered = publisher.publish(event);
        boolean unclaimedRecovery = "RECOVERY".equals(triggerType)
                && "CREATED".equals(run.getStatus());
        if (!delivered || unclaimedRecovery) {
            try {
                fallbackExecutor.execute(() -> execute(event));
            } catch (RuntimeException error) {
                log.warn("股票发现本地降级任务提交失败，runKey={}", run.getRunKey(), error);
            }
        }
        return repository.findById(run.getId()).orElse(run);
    }

    public void execute(StockDiscoveryRequestedEvent event) {
        StockDiscoveryRun current = repository.findById(event.getRunId()).orElse(null);
        if (current == null || "SUCCEEDED".equals(current.getStatus())) {
            return;
        }
        String attemptToken = UUID.randomUUID().toString();
        localAttemptStarts.put(attemptToken, System.nanoTime());
        try {
            if (repository.tryMarkRunning(event.getRunId(), attemptToken)) {
                executeClaimed(event, attemptToken);
            }
        } finally {
            localAttemptStarts.remove(attemptToken);
        }
    }

    private void executeClaimed(StockDiscoveryRequestedEvent event, String attemptToken) {
        try {
            StockDiscoveryReport report = client.discover(
                    LocalDate.parse(event.getBusinessDate()), event.getBudget(), event.getPolicyVersion());
            if (!event.getBusinessDate().equals(report.getAsOfDate())) {
                throw new IllegalStateException("股票发现收盘数据日期不匹配：请求 " + event.getBusinessDate()
                        + "，实际 " + report.getAsOfDate() + "；保留上一份成功报告并等待重试");
            }
            repository.complete(event.getRunId(), attemptToken, report);
        } catch (RuntimeException error) {
            repository.fail(event.getRunId(), attemptToken, safe(error));
            throw error;
        }
    }

    public void recoverExpiredRuns() {
        recoverExpiredRuns(LocalDateTime.now(), System.nanoTime());
    }

    void recoverExpiredRuns(LocalDateTime now, long monotonicNow) {
        Duration lease = Duration.ofMillis(discoveryTimeoutMs).plus(RESPONSE_MARGIN);
        if (lease.compareTo(MINIMUM_LEASE) < 0) {
            lease = MINIMUM_LEASE;
        }
        // A wall-clock jump can age a row while this JVM is still waiting for the same attempt.
        long leaseNanos = lease.toNanos();
        List<String> protectedAttempts = localAttemptStarts.entrySet().stream()
                .filter(entry -> monotonicNow - entry.getValue() < leaseNanos)
                .map(Map.Entry::getKey)
                .toList();
        int expired = repository.expireRunningBefore(now.minus(lease), now, 100, protectedAttempts);
        if (expired > 0) {
            log.warn("股票发现超时执行已回收，count={}", expired);
        }
    }

    public boolean isRetryPending(StockDiscoveryRun run) {
        return "FAILED".equals(run.getStatus()) && run.getAttemptCount() < Math.max(1, maxAttempts);
    }

    public Optional<StockDiscoveryRun> latest() {
        return repository.findLatestSuccess();
    }

    public List<StockDiscoveryRun> history(int limit) {
        return repository.findRecent(limit);
    }

    public StockDiscoveryRun detail(Long id) {
        return repository.findById(id)
                .orElseThrow(() -> new IllegalArgumentException("股票发现批次不存在"));
    }

    public StockDiscoveryArchiveSummary archiveSummary(Long id) {
        StockDiscoveryRun run = detail(id);
        StockDiscoveryArchiveSummary summary = client.archiveSummary(run.getBusinessDate());
        if (summary.getStatus() == StockDiscoveryArchiveStatus.AVAILABLE
                && (!summary.getPolicyVersion().equals(run.getPolicyVersion())
                || Double.compare(summary.getBudget(), run.getBudget()) != 0)) {
            StockDiscoveryArchiveSummary mismatch = new StockDiscoveryArchiveSummary();
            mismatch.setStatus(StockDiscoveryArchiveStatus.MISMATCH);
            mismatch.setAsOfDate(run.getBusinessDate().toString());
            return mismatch;
        }
        return summary;
    }

    private StockDiscoveryRequestedEvent event(StockDiscoveryRun run) {
        StockDiscoveryRequestedEvent value = new StockDiscoveryRequestedEvent();
        value.setEventId(UUID.randomUUID().toString());
        value.setRunId(run.getId());
        value.setRunKey(run.getRunKey());
        value.setBusinessDate(run.getBusinessDate().toString());
        value.setBudget(run.getBudget());
        value.setPolicyVersion(run.getPolicyVersion());
        return value;
    }

    private String safe(RuntimeException error) {
        String message = error.getMessage() == null ? error.getClass().getSimpleName() : error.getMessage();
        return message.replace('\n', ' ').replace('\r', ' ').substring(0, Math.min(500, message.length()));
    }
}
