package com.finscope.service.quant.discovery;

import com.finscope.common.enums.quant.StockDiscoveryArchiveStatus;
import com.finscope.dao.quant.StockDiscoveryRepository;
import com.finscope.domain.quant.discovery.StockDiscoveryArchiveSummary;
import com.finscope.domain.quant.discovery.StockDiscoveryEventPublisher;
import com.finscope.domain.quant.discovery.StockDiscoveryReport;
import com.finscope.domain.quant.discovery.StockDiscoveryRequestedEvent;
import com.finscope.domain.quant.discovery.StockDiscoveryRun;
import com.finscope.rpc.quant.PythonStockDiscoveryClient;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Duration;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;
import java.util.concurrent.Executor;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoMoreInteractions;
import static org.mockito.Mockito.when;

class StockDiscoveryServiceTest {
    @Test
    void comparesArchivePolicyAndBudgetWithoutChangingTheFailedRun() {
        StockDiscoveryRepository repository = mock(StockDiscoveryRepository.class);
        PythonStockDiscoveryClient client = mock(PythonStockDiscoveryClient.class);
        StockDiscoveryService service = service(repository, mock(StockDiscoveryEventPublisher.class), client);
        StockDiscoveryRun failed = run("FAILED");
        when(repository.findById(7L)).thenReturn(Optional.of(failed));
        StockDiscoveryArchiveSummary archive = new StockDiscoveryArchiveSummary();
        archive.setStatus(StockDiscoveryArchiveStatus.AVAILABLE);
        archive.setAsOfDate(failed.getBusinessDate().toString());
        archive.setPolicyVersion(failed.getPolicyVersion());
        archive.setBudget(failed.getBudget());
        archive.setFinalCount(0);
        when(client.archiveSummary(failed.getBusinessDate())).thenReturn(archive);

        assertEquals(0, service.archiveSummary(7L).getFinalCount());
        archive.setBudget(250000d);
        StockDiscoveryArchiveSummary differentBudget = service.archiveSummary(7L);
        assertEquals(StockDiscoveryArchiveStatus.MISMATCH, differentBudget.getStatus());
        assertNull(differentBudget.getFinalCount());
        archive.setBudget(failed.getBudget());
        archive.setPolicyVersion("old-policy");
        assertEquals(StockDiscoveryArchiveStatus.MISMATCH, service.archiveSummary(7L).getStatus());
        assertEquals("FAILED", failed.getStatus());
        verify(repository, org.mockito.Mockito.times(3)).findById(7L);
        verify(client, org.mockito.Mockito.times(3)).archiveSummary(failed.getBusinessDate());
        verifyNoMoreInteractions(repository, client);
    }

    @Test
    void doesNotRepublishActiveOrExhaustedRuns() {
        StockDiscoveryRepository repository = mock(StockDiscoveryRepository.class);
        StockDiscoveryEventPublisher publisher = mock(StockDiscoveryEventPublisher.class);
        StockDiscoveryService service = service(repository, publisher, mock(PythonStockDiscoveryClient.class));
        StockDiscoveryRun active = run("RUNNING");
        when(repository.createIfAbsent(any(), any(), any(Double.class), any(), any())).thenReturn(active);
        service.schedule(LocalDate.of(2026, 8, 14), "RECOVERY");
        StockDiscoveryRun exhausted = run("FAILED");
        exhausted.setAttemptCount(3);
        when(repository.createIfAbsent(any(), any(), any(Double.class), any(), any())).thenReturn(exhausted);
        service.schedule(LocalDate.of(2026, 8, 14), "RECOVERY");
        verify(publisher, never()).publish(any());
        org.junit.jupiter.api.Assertions.assertFalse(service.isRetryPending(exhausted));
        exhausted.setAttemptCount(2);
        org.junit.jupiter.api.Assertions.assertTrue(service.isRetryPending(exhausted));
    }

    @Test
    void recoveryLeaseExceedsTheConfiguredRpcBudget() {
        StockDiscoveryRepository repository = mock(StockDiscoveryRepository.class);
        StockDiscoveryService service = service(repository, mock(StockDiscoveryEventPublisher.class),
                mock(PythonStockDiscoveryClient.class));
        ReflectionTestUtils.setField(service, "discoveryTimeoutMs", 3600000L);
        service.recoverExpiredRuns();
        var cutoff = org.mockito.ArgumentCaptor.forClass(LocalDateTime.class);
        var now = org.mockito.ArgumentCaptor.forClass(LocalDateTime.class);
        verify(repository).expireRunningBefore(cutoff.capture(), now.capture(), eq(100), eq(List.of()));
        assertEquals(3660, java.time.Duration.between(cutoff.getValue(), now.getValue()).getSeconds());
    }

    @Test
    void wallClockJumpProtectsOnlyTheCurrentAttemptWithinItsElapsedTimeBudget() {
        StockDiscoveryRepository repository = mock(StockDiscoveryRepository.class);
        PythonStockDiscoveryClient client = mock(PythonStockDiscoveryClient.class);
        StockDiscoveryService service = service(repository, mock(StockDiscoveryEventPublisher.class), client);
        StockDiscoveryRun run = run("CREATED");
        when(repository.findById(7L)).thenReturn(Optional.of(run));
        when(repository.tryMarkRunning(eq(7L), anyString())).thenReturn(true);
        StockDiscoveryRequestedEvent event = new StockDiscoveryRequestedEvent();
        event.setRunId(7L);
        event.setBusinessDate(run.getBusinessDate().toString());
        event.setBudget(run.getBudget());
        event.setPolicyVersion(run.getPolicyVersion());
        StockDiscoveryReport report = new StockDiscoveryReport();
        report.setAsOfDate(event.getBusinessDate());
        LocalDateTime resumed = LocalDateTime.now().plusHours(2);
        when(client.discover(any(), any(Double.class), any())).thenAnswer(invocation -> {
            long elapsed = System.nanoTime();
            service.recoverExpiredRuns(resumed, elapsed);
            service.recoverExpiredRuns(resumed.plusMinutes(31), elapsed + Duration.ofMinutes(31).toNanos());
            return report;
        });

        service.execute(event);
        service.recoverExpiredRuns(resumed.plusMinutes(32), System.nanoTime());

        ArgumentCaptor<String> token = ArgumentCaptor.forClass(String.class);
        verify(repository).tryMarkRunning(eq(7L), token.capture());
        verify(repository).expireRunningBefore(resumed.minusMinutes(30), resumed, 100, List.of(token.getValue()));
        verify(repository).expireRunningBefore(resumed.plusMinutes(1), resumed.plusMinutes(31), 100, List.of());
        verify(repository).complete(7L, token.getValue(), report);
        verify(repository).expireRunningBefore(resumed.plusMinutes(2), resumed.plusMinutes(32), 100, List.of());
    }

    @Test
    void rejectsReportWithoutRequestedClosingDate() {
        StockDiscoveryRepository repository = mock(StockDiscoveryRepository.class);
        PythonStockDiscoveryClient client = mock(PythonStockDiscoveryClient.class);
        when(repository.findById(7L)).thenReturn(Optional.of(run("CREATED")));
        when(repository.tryMarkRunning(eq(7L), anyString())).thenReturn(true);
        StockDiscoveryReport report = new StockDiscoveryReport();
        report.setAsOfDate("2026-08-13");
        when(client.discover(any(), any(Double.class), any())).thenReturn(report);
        StockDiscoveryService service = service(repository, mock(StockDiscoveryEventPublisher.class), client);
        StockDiscoveryRequestedEvent event = new StockDiscoveryRequestedEvent();
        event.setRunId(7L);
        event.setBusinessDate("2026-08-14");
        event.setBudget(6000d);
        event.setPolicyVersion(StockDiscoveryService.POLICY_VERSION);

        assertThrows(IllegalStateException.class, () -> service.execute(event));
        verify(repository, never()).complete(any(), anyString(), any());
        verify(repository).fail(eq(7L), anyString(), eq("股票发现收盘数据日期不匹配：请求 2026-08-14，实际 2026-08-13；保留上一份成功报告并等待重试"));
    }

    @Test
    void recoveryExecutesLocallyWhenAcceptedMessageNeverReachedAWorker() {
        StockDiscoveryRepository repository = mock(StockDiscoveryRepository.class);
        StockDiscoveryEventPublisher publisher = mock(StockDiscoveryEventPublisher.class);
        PythonStockDiscoveryClient client = mock(PythonStockDiscoveryClient.class);
        Executor executor = mock(Executor.class);
        StockDiscoveryRun run = run("CREATED");
        run.setCreatedAt(LocalDateTime.now().minusHours(1));
        when(repository.createIfAbsent(any(), any(), any(Double.class), any(), any())).thenReturn(run);
        when(repository.findById(7L)).thenReturn(Optional.of(run));
        when(publisher.publish(any())).thenReturn(true);
        StockDiscoveryService service = service(repository, publisher, client);
        ReflectionTestUtils.setField(service, "fallbackExecutor", executor);

        service.schedule(LocalDate.of(2026, 8, 14), "RECOVERY");

        verify(executor).execute(any(Runnable.class));
        verify(client, never()).discover(any(), any(Double.class), any());
    }

    @Test
    void dispatchesKafkaFallbackWithoutBlockingTheSchedulingThread() {
        StockDiscoveryRepository repository = mock(StockDiscoveryRepository.class);
        StockDiscoveryEventPublisher publisher = mock(StockDiscoveryEventPublisher.class);
        PythonStockDiscoveryClient client = mock(PythonStockDiscoveryClient.class);
        Executor executor = mock(Executor.class);
        StockDiscoveryRun run = run("CREATED");
        StockDiscoveryReport report = new StockDiscoveryReport();
        report.setAsOfDate("2026-08-14");
        when(repository.createIfAbsent(any(), any(), any(Double.class), any(), any())).thenReturn(run);
        when(repository.findById(7L)).thenReturn(Optional.of(run));
        when(repository.tryMarkRunning(eq(7L), anyString())).thenReturn(true);
        when(publisher.publish(any())).thenReturn(false);
        when(client.discover(LocalDate.of(2026, 8, 14), 6000d, StockDiscoveryService.POLICY_VERSION))
                .thenReturn(report);
        StockDiscoveryService service = service(repository, publisher, client);
        ReflectionTestUtils.setField(service, "fallbackExecutor", executor);

        service.schedule(LocalDate.of(2026, 8, 14), "RECOVERY");

        verify(executor).execute(any(Runnable.class));
        verify(client, never()).discover(any(), any(Double.class), any());
    }

    @Test
    void fallbackWorkerExecutesAndFreezesTheReport() {
        StockDiscoveryRepository repository = mock(StockDiscoveryRepository.class);
        StockDiscoveryEventPublisher publisher = mock(StockDiscoveryEventPublisher.class);
        PythonStockDiscoveryClient client = mock(PythonStockDiscoveryClient.class);
        StockDiscoveryRun run = run("CREATED");
        StockDiscoveryReport report = new StockDiscoveryReport();
        report.setAsOfDate("2026-08-14");
        when(repository.createIfAbsent(any(), any(), any(Double.class), any(), any())).thenReturn(run);
        when(repository.findById(7L)).thenReturn(Optional.of(run));
        when(repository.tryMarkRunning(eq(7L), anyString())).thenReturn(true);
        when(publisher.publish(any())).thenReturn(false);
        when(client.discover(LocalDate.of(2026, 8, 14), 6000d, StockDiscoveryService.POLICY_VERSION))
                .thenReturn(report);
        StockDiscoveryService service = service(repository, publisher, client);
        ReflectionTestUtils.setField(service, "fallbackExecutor", (Executor) Runnable::run);

        service.schedule(LocalDate.of(2026, 8, 14), "RECOVERY");

        verify(repository).tryMarkRunning(eq(7L), anyString());
        verify(repository).complete(eq(7L), anyString(), eq(report));
    }

    @Test
    void keepsSucceededBusinessDateIdempotent() {
        StockDiscoveryRepository repository = mock(StockDiscoveryRepository.class);
        StockDiscoveryEventPublisher publisher = mock(StockDiscoveryEventPublisher.class);
        PythonStockDiscoveryClient client = mock(PythonStockDiscoveryClient.class);
        StockDiscoveryRun run = run("SUCCEEDED");
        when(repository.createIfAbsent(any(), any(), any(Double.class), any(), any())).thenReturn(run);
        StockDiscoveryService service = service(repository, publisher, client);

        StockDiscoveryRun result = service.schedule(LocalDate.of(2026, 8, 14), "RECOVERY");

        assertEquals(7L, result.getId());
        verify(publisher, never()).publish(any());
        verify(client, never()).discover(any(), any(Double.class), any());
    }

    @Test
    void preservesFailedRunAndRethrowsForListenerRetry() {
        StockDiscoveryRepository repository = mock(StockDiscoveryRepository.class);
        StockDiscoveryEventPublisher publisher = mock(StockDiscoveryEventPublisher.class);
        PythonStockDiscoveryClient client = mock(PythonStockDiscoveryClient.class);
        StockDiscoveryRun run = run("FAILED");
        when(repository.findById(7L)).thenReturn(Optional.of(run));
        when(repository.tryMarkRunning(eq(7L), anyString())).thenReturn(true);
        when(client.discover(any(), any(Double.class), any())).thenThrow(new IllegalStateException("provider timeout"));
        StockDiscoveryService service = service(repository, publisher, client);
        StockDiscoveryRequestedEvent event = new StockDiscoveryRequestedEvent();
        event.setRunId(7L);
        event.setBusinessDate("2026-08-14");
        event.setBudget(6000d);
        event.setPolicyVersion(StockDiscoveryService.POLICY_VERSION);

        assertThrows(IllegalStateException.class, () -> service.execute(event));
        verify(repository).fail(eq(7L), anyString(), eq("provider timeout"));
        service.recoverExpiredRuns();
        verify(repository).expireRunningBefore(any(), any(), eq(100), eq(List.of()));
    }

    @Test
    void ignoresDuplicateExecutionWhenTheRunWasAlreadyClaimed() {
        StockDiscoveryRepository repository = mock(StockDiscoveryRepository.class);
        StockDiscoveryEventPublisher publisher = mock(StockDiscoveryEventPublisher.class);
        PythonStockDiscoveryClient client = mock(PythonStockDiscoveryClient.class);
        StockDiscoveryRun run = run("RUNNING");
        when(repository.findById(7L)).thenReturn(Optional.of(run));
        when(repository.tryMarkRunning(eq(7L), anyString())).thenReturn(false);
        StockDiscoveryService service = service(repository, publisher, client);
        StockDiscoveryRequestedEvent event = new StockDiscoveryRequestedEvent();
        event.setRunId(7L);
        event.setBusinessDate("2026-08-14");
        event.setBudget(6000d);
        event.setPolicyVersion(StockDiscoveryService.POLICY_VERSION);

        service.execute(event);

        verify(client, never()).discover(any(), any(Double.class), any());
        verify(repository, never()).complete(any(), anyString(), any());
        verify(repository, never()).fail(any(), anyString(), anyString());
        service.recoverExpiredRuns();
        verify(repository).expireRunningBefore(any(), any(), eq(100), eq(List.of()));
    }

    private StockDiscoveryService service(StockDiscoveryRepository repository,
                                          StockDiscoveryEventPublisher publisher,
                                          PythonStockDiscoveryClient client) {
        StockDiscoveryService service = new StockDiscoveryService();
        ReflectionTestUtils.setField(service, "repository", repository);
        ReflectionTestUtils.setField(service, "publisher", publisher);
        ReflectionTestUtils.setField(service, "client", client);
        return service;
    }

    private StockDiscoveryRun run(String status) {
        StockDiscoveryRun run = new StockDiscoveryRun();
        run.setId(7L);
        run.setRunKey("2026-08-14:" + StockDiscoveryService.POLICY_VERSION);
        run.setBusinessDate(LocalDate.of(2026, 8, 14));
        run.setBudget(6000d);
        run.setPolicyVersion(StockDiscoveryService.POLICY_VERSION);
        run.setStatus(status);
        return run;
    }
}
