package com.finscope.service.research.material;

import com.finscope.domain.research.material.ResearchMaterial;
import com.finscope.domain.research.material.ResearchMaterialCacheEntry;
import com.finscope.common.enums.research.ResearchMaterialType;
import com.finscope.dao.cache.ResearchMaterialCacheRepository;
import com.finscope.rpc.marketdata.ProviderResult;
import com.finscope.rpc.marketintel.ProviderContractException;
import com.finscope.rpc.marketintel.ProviderRequestGuard;
import com.finscope.rpc.research.material.ResearchMaterialProvider;
import com.finscope.rpc.research.material.ResearchMaterialRequest;
import com.finscope.service.marketdata.ProviderRoutePolicy;
import org.junit.jupiter.api.Test;

import java.time.Duration;
import java.time.LocalDateTime;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class ResearchMaterialGatewayTest {
    @Test
    void preservesSuccessfulMaterialsWhenAnotherProviderFails() {
        ResearchMaterialProvider failed = provider("FAILED", 10, true);
        ResearchMaterialProvider healthy = provider("HEALTHY", 20, false);
        ProviderRequestGuard guard = new ProviderRequestGuard();
        ResearchMaterialGateway gateway = new ResearchMaterialGateway(
                Arrays.asList(failed, healthy), new ProviderRoutePolicy(guard), guard);

        ResearchMaterialGatewayResult result = gateway.search(ResearchMaterialType.NEWS_FLASH,
                new ResearchMaterialRequest("000001", "订单", 10));

        assertEquals(1, result.getMaterials().size());
        assertEquals("HEALTHY", result.getMaterials().get(0).getProviderCode());
        assertTrue(result.getWarnings().get(0).contains("FAILED"));
    }

    @Test
    void reportsWhenSupportedProvidersAreFilteredByRoutingHealth() {
        ResearchMaterialProvider provider = provider("OPEN_CIRCUIT", 10, false);
        ProviderRequestGuard guard = new ProviderRequestGuard();
        ProviderRoutePolicy routes = mock(ProviderRoutePolicy.class);
        when(routes.orderExternal(anyList(), anyString(), any())).thenReturn(Collections.emptyList());
        ResearchMaterialGateway gateway = new ResearchMaterialGateway(
                Collections.singletonList(provider), routes, guard);

        ResearchMaterialGatewayResult result = gateway.search(ResearchMaterialType.NEWS_FLASH,
                new ResearchMaterialRequest("000001", "订单", 10));

        assertTrue(result.getMaterials().isEmpty());
        assertTrue(result.getWarnings().get(0).contains("熔断或暂停"));
    }

    @Test
    void returnsCachedMaterialsWithoutCallingProviders() {
        FakeCache cache = new FakeCache(new ResearchMaterialCacheEntry(
                Collections.singletonList(material("cached", "缓存资讯")),
                Collections.singletonList("cached-warning"), LocalDateTime.now()));
        ResearchMaterialProvider provider = provider("NETWORK", 10, true);
        ProviderRequestGuard guard = new ProviderRequestGuard();
        ResearchMaterialGateway gateway = new ResearchMaterialGateway(
                Collections.singletonList(provider), new ProviderRoutePolicy(guard), guard, cache);

        ResearchMaterialGatewayResult result = gateway.search(ResearchMaterialType.NEWS_FLASH,
                new ResearchMaterialRequest("000001", "订单", 10));

        assertEquals("cached", result.getMaterials().get(0).getExternalId());
        assertEquals(1, cache.reads);
        assertEquals(0, cache.writes);
    }

    @Test
    void storesSuccessfulProviderResultsAfterCacheMiss() {
        FakeCache cache = new FakeCache();
        ProviderRequestGuard guard = new ProviderRequestGuard();
        ResearchMaterialGateway gateway = new ResearchMaterialGateway(
                Collections.singletonList(provider("NETWORK", 10, false)),
                new ProviderRoutePolicy(guard), guard, cache);

        ResearchMaterialGatewayResult result = gateway.search(ResearchMaterialType.NEWS_FLASH,
                new ResearchMaterialRequest("000001", "订单", 10));

        assertEquals(1, result.getMaterials().size());
        assertEquals(1, cache.writes);
    }

    @Test
    void keepsPreviousProviderSnapshotWhenAnotherProviderRefreshFails() {
        FakeCache cache = new FakeCache();
        cache.entries.put("finscope:news-source:FAILED", new ResearchMaterialCacheEntry(
                Collections.singletonList(material("old-failed", "上次成功资讯")), Collections.emptyList(), LocalDateTime.now()));
        ProviderRequestGuard guard = new ProviderRequestGuard();
        ResearchMaterialGateway gateway = new ResearchMaterialGateway(
                Arrays.asList(provider("FAILED", 10, true), provider("HEALTHY", 20, false)),
                new ProviderRoutePolicy(guard), guard, cache);

        ResearchMaterialGatewayResult result = gateway.refreshNewsFlashSources(
                new ResearchMaterialRequest("000001", "订单", 10));

        assertEquals(2, result.getMaterials().size());
        assertTrue(result.getWarnings().get(0).contains("FAILED"));
        var fallback = result.getFetchCounts().stream().filter(source -> source.providerCode().equals("FAILED")).findFirst().orElseThrow();
        assertEquals(0, fallback.fetched());
        assertEquals(1, fallback.cached());
        assertEquals(1, result.getFetchCounts().stream().mapToInt(com.finscope.domain.news.NewsFetchCount::fetched).sum());
        assertTrue(cache.entries.containsKey("finscope:news-source:HEALTHY"));
        assertEquals(Duration.ofHours(36), cache.lastTtl);
        LocalDateTime successAt = cache.entries.get("finscope:news-source:FAILED").getFetchedAt();
        ResearchMaterialGatewayResult read = gateway.readNewsFlashSources(new ResearchMaterialRequest("000001", "", 10));
        assertTrue(read.getWarnings().stream().anyMatch(value -> value.contains("最近一次成功快照")));
        com.finscope.domain.news.NewsSourceHealth failed = read.getSourceHealth().stream()
                .filter(value -> "FAILED".equals(value.getProviderCode())).findFirst().orElseThrow();
        assertEquals(com.finscope.common.enums.news.NewsSourceStatus.DEGRADED, failed.getStatus());
        assertEquals(successAt, failed.getLastSuccessAt());
        assertTrue(failed.getLastAttemptAt() != null);
    }

    @Test
    void readsSourceSnapshotsWithoutCallingProviders() {
        FakeCache cache = new FakeCache();
        var cached = material("cached-source", "源快照资讯");
        cached.setPublishedAt(LocalDateTime.now().minusHours(3));
        var future = material("future", "异常时间");
        future.setPublishedAt(LocalDateTime.now().plusHours(1));
        cache.entries.put("finscope:news-source:NETWORK", new ResearchMaterialCacheEntry(
                List.of(cached, future), List.of("数据更新时间无法识别"), LocalDateTime.now()));
        ResearchMaterialProvider provider = provider("NETWORK", 10, true);
        ProviderRequestGuard guard = new ProviderRequestGuard();
        ResearchMaterialGateway gateway = new ResearchMaterialGateway(
                Collections.singletonList(provider), new ProviderRoutePolicy(guard), guard, cache);

        ResearchMaterialGatewayResult result = gateway.readNewsFlashSources(
                new ResearchMaterialRequest("000001", "订单", 10));

        assertEquals("cached-source", result.getMaterials().get(0).getExternalId());
        var health = result.getSourceHealth().get(0);
        assertEquals(cached.getPublishedAt(), health.getLatestPublishedAt());
        assertTrue(health.getPublicationAgeMinutes() >= 180);
        assertTrue(health.isSourceWarning());
    }

    @Test
    void refreshesIndependentProvidersConcurrently() throws Exception {
        CountDownLatch started = new CountDownLatch(2);
        CountDownLatch release = new CountDownLatch(1);
        ExecutorService executor = Executors.newFixedThreadPool(2);
        ExecutorService caller = Executors.newSingleThreadExecutor();
        try {
            ProviderRequestGuard guard = new ProviderRequestGuard();
            ResearchMaterialGateway gateway = new ResearchMaterialGateway(
                    Arrays.asList(blockingProvider("CLS", 10, started, release),
                            blockingProvider("THS", 20, started, release)),
                    new ProviderRoutePolicy(guard), guard, new FakeCache(), executor, 240L, 120L);

            java.util.concurrent.Future<ResearchMaterialGatewayResult> future = caller.submit(
                    () -> gateway.refreshNewsFlashSources(new ResearchMaterialRequest("000001", "", 10)));

            assertTrue(started.await(1, TimeUnit.SECONDS));
            release.countDown();
            assertEquals(2, future.get(1, TimeUnit.SECONDS).getMaterials().size());
        } finally {
            caller.shutdownNow();
            executor.shutdownNow();
        }
    }

    private ResearchMaterial material(String id, String title) {
        ResearchMaterial value = new ResearchMaterial();
        value.setMaterialType(ResearchMaterialType.NEWS_FLASH);
        value.setExternalId(id);
        value.setTitle(title);
        value.setContent(title);
        value.setProviderCode("CACHE");
        value.setProviderFamily("CACHE");
        value.setSourceTier("T2");
        value.setUrl("https://example.com/" + id);
        return value;
    }

    private static final class FakeCache implements ResearchMaterialCacheRepository {
        private ResearchMaterialCacheEntry entry;
        private final Map<String, ResearchMaterialCacheEntry> entries = new LinkedHashMap<String, ResearchMaterialCacheEntry>();
        private int reads;
        private int writes;
        private Duration lastTtl;

        private FakeCache() { }

        private FakeCache(ResearchMaterialCacheEntry entry) { this.entry = entry; }

        @Override
        public Optional<ResearchMaterialCacheEntry> get(String key) {
            reads++;
            return Optional.ofNullable(entries.containsKey(key) ? entries.get(key) : entry);
        }

        @Override
        public void put(String key, ResearchMaterialCacheEntry value, Duration ttl) {
            writes++;
            lastTtl = ttl;
            entries.put(key, value);
            entry = value;
        }
    }

    private ResearchMaterialProvider provider(String code, int priority, boolean fail) {
        return new ResearchMaterialProvider() {
            public String providerCode() { return code; }
            public String providerFamily() { return code; }
            public int priority() { return priority; }
            public int batchLimit() { return 10; }
            public Duration minimumInterval() { return Duration.ZERO; }
            public Duration timeout() { return Duration.ofSeconds(1); }
            public java.util.Set<ResearchMaterialType> materialTypes() {
                return Collections.singleton(ResearchMaterialType.NEWS_FLASH);
            }
            public ProviderResult<java.util.List<ResearchMaterial>> fetch(
                    ResearchMaterialType type, ResearchMaterialRequest request) {
                if (fail) throw new ProviderContractException("HTTP_503", "busy", false);
                ResearchMaterial material = new ResearchMaterial();
                material.setMaterialType(type); material.setExternalId("same"); material.setTitle("订单增长");
                material.setContent("订单增长"); material.setProviderCode(code); material.setProviderFamily(code);
                material.setSourceTier("T2"); material.setUrl("https://example.com/" + code);
                return ProviderResult.of(Collections.singletonList(material), LocalDateTime.now(), "hash", Collections.emptyList());
            }
        };
    }

    private ResearchMaterialProvider blockingProvider(String code, int priority, CountDownLatch started,
                                                      CountDownLatch release) {
        return new ResearchMaterialProvider() {
            public String providerCode() { return code; }
            public String providerFamily() { return code; }
            public int priority() { return priority; }
            public int batchLimit() { return 10; }
            public Duration minimumInterval() { return Duration.ZERO; }
            public Duration timeout() { return Duration.ofSeconds(1); }
            public java.util.Set<ResearchMaterialType> materialTypes() {
                return Collections.singleton(ResearchMaterialType.NEWS_FLASH);
            }
            public ProviderResult<java.util.List<ResearchMaterial>> fetch(
                    ResearchMaterialType type, ResearchMaterialRequest request) {
                started.countDown();
                try {
                    release.await(1, TimeUnit.SECONDS);
                } catch (InterruptedException error) {
                    Thread.currentThread().interrupt();
                    throw new IllegalStateException(error);
                }
                ResearchMaterial material = material(code + "-item", code + "资讯");
                material.setProviderCode(code);
                material.setProviderFamily(code);
                return ProviderResult.of(Collections.singletonList(material), LocalDateTime.now(), "hash",
                        Collections.emptyList());
            }
        };
    }
}
