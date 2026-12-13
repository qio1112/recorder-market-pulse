package com.yipeng.recorder.service;

import com.yipeng.recorder.exception.InvalidRequestException;
import com.yipeng.recorder.model.LlmPreference;
import com.yipeng.recorder.model.LlmPreference.Route;
import com.yipeng.recorder.model.User;
import com.yipeng.recorder.repository.LlmPreferenceRepository;
import com.yipeng.recorder.request.LlmChatRequest;
import org.junit.jupiter.api.Test;
import org.springframework.boot.web.client.RestTemplateBuilder;
import org.springframework.http.MediaType;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.RestTemplate;

import java.io.ByteArrayOutputStream;
import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Map;
import java.util.Optional;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.*;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;

class LlmPreferenceTests {
    private final LlmPreferenceRepository repo = mock(LlmPreferenceRepository.class);
    private final LlmPreferenceService service = new LlmPreferenceService(repo);
    private final Set<String> ids = Set.of("local", "cloud", "gpt-6-luna", "gpt-6.2-sol");

    @Test
    void defaultsToLocalSearchAndMigratesOldOpenAiPreferences() {
        assertEquals(Route.NEWS, service.get("stock_news"));
        when(repo.findById("stock_news")).thenReturn(Optional.of(new LlmPreference("stock_news", Route.DEFAULT)));
        assertEquals(Route.NEWS, service.get("stock_news"));
        when(repo.findById("stock_news")).thenReturn(Optional.of(
                new LlmPreference("stock_news", new Route("local", "none"))));
        assertEquals(new Route("local", "none", "searxng", BigDecimal.TEN), service.get("stock_news"));
        var legacy = new Route("gpt-6.2-sol", "none", "openai", BigDecimal.ONE);
        when(repo.findById("stock_news")).thenReturn(Optional.of(new LlmPreference("stock_news", legacy)));
        assertEquals(new Route("local", "none", "combined", BigDecimal.ONE, "gpt-6.2-sol"),
                service.get("stock_news"));
    }

    @Test
    void validatesCombinedSearchAndBudget() {
        var settings = service.settings();
        for (var route : new Route[]{
                new Route("local", "none", "openai", BigDecimal.TEN),
                new Route("gpt-6-luna", "auto", "openai", BigDecimal.TEN),
                new Route("gpt-6-luna", "none", "unknown", BigDecimal.TEN),
                new Route("local", "none", "combined", BigDecimal.TEN),
                new Route("local", "none", "combined", BigDecimal.TEN, "local"),
                new Route("local", "none", "searxng", BigDecimal.TEN, "gpt-6-luna"),
                new Route("gpt-6-luna", "none", "searxng", BigDecimal.valueOf(-1)),
                new Route("gpt-6-luna", "none", "searxng", new BigDecimal("0.001"))}) {
            settings.put("stock_news", route);
            assertThrows(InvalidRequestException.class, () -> service.save(settings, ids));
        }
        verify(repo, never()).saveAll(any());
        var sol = new Route("local", "none", "combined", BigDecimal.ZERO, "gpt-6.2-sol");
        settings.put("stock_news", sol);
        assertEquals(sol, service.save(settings, ids).get("stock_news"));
        assertEquals(sol, new LlmPreference("stock_news", sol).route());
    }

    @Test
    void savedModelsOverrideDefaultsPerService() {
        var cloud = new Route("cloud", "none", "searxng", BigDecimal.TEN);
        when(repo.findById("stock_news")).thenReturn(Optional.of(new LlmPreference("stock_news", cloud)));
        var settings = service.settings();
        assertEquals(Map.of("stock_news", cloud, "record_labels", Route.DEFAULT, "chat_record", Route.DEFAULT, "health", Route.ALL_PROBES), settings);
        assertEquals(settings, service.save(settings, ids));
        verify(repo).saveAll(argThat(items -> {
            var iterator = items.iterator();
            return iterator.next().route().equals(cloud) && iterator.next().route().equals(Route.DEFAULT)
                    && iterator.next().route().equals(Route.DEFAULT) && iterator.next().route().equals(Route.ALL_PROBES) && !iterator.hasNext();
        }));
    }

    @Test
    void invalidSettingsAreRejectedTogether() {
        var settings = service.settings();
        for (var route : new Route[]{new Route("cloud", "cloud"), new Route("other","auto"),
                new Route("cloud","other"), null}) {
            settings.put("chat_record", route);
            assertThrows(InvalidRequestException.class, () -> service.save(settings, ids));
        }
        assertThrows(InvalidRequestException.class, () -> service.save(Map.of(), ids));
        verify(repo, never()).saveAll(any());
    }

    @Test
    void healthUsesDedicatedTimeoutsAndTheSelectedModel() {
        var http = new RestTemplate();
        var server = MockRestServiceServer.bindTo(http).build();
        var builder = mock(RestTemplateBuilder.class, RETURNS_SELF);
        when(builder.build()).thenReturn(http);
        var auth = mock(MarketPulseAuthTokenService.class);
        when(auth.issueSystemToken("llm")).thenReturn("signed");
        when(repo.findById("health")).thenReturn(Optional.of(
                new LlmPreference("health", new Route("local", "none"))));
        var gateway = new MarketPulseApiService(null, builder, null, auth, service);
        ReflectionTestUtils.setField(gateway, "marketPulseBaseUrl", "http://fixture");
        server.expect(requestTo("http://fixture/llm/health?model=local"))
                .andExpect(header("Authorization", "Bearer signed"))
                .andRespond(withSuccess("{\"available\":true}", MediaType.APPLICATION_JSON));

        assertEquals(true, gateway.getLlmHealth().get("available"));
        verify(builder).setConnectTimeout(Duration.ofSeconds(5));
        verify(builder).setReadTimeout(Duration.ofSeconds(60));
        server.verify();
    }

    @Test
    void streamingProxyForwardsUserTokenAndModelAndPreservesUtf8() {
        var http = new RestTemplate();
        var server = MockRestServiceServer.bindTo(http).build();
        var builder = mock(RestTemplateBuilder.class, RETURNS_SELF);
        when(builder.build()).thenReturn(http);
        var auth = mock(MarketPulseAuthTokenService.class);
        User admin = new User();
        when(auth.issueForUser(admin, "llm")).thenReturn("signed");
        var gateway = new MarketPulseApiService(http, builder, null, auth, service);
        ReflectionTestUtils.setField(gateway, "marketPulseBaseUrl", "http://fixture");
        var request = new LlmChatRequest();
        request.setModel("local");
        var out = new ByteArrayOutputStream();
        String events = "{\"type\":\"delta\",\"text\":\"東京\"}\n\n{\"type\":\"done\",\"reply\":\"東京\"}\n";
        server.expect(requestTo("http://fixture/llm/chat/stream"))
                .andExpect(header("Authorization", "Bearer signed"))
                .andExpect(jsonPath("$.model").value("local"))
                .andRespond(withSuccess(events.getBytes(StandardCharsets.UTF_8),
                        MediaType.valueOf("application/x-ndjson")));
        gateway.streamChat(request, admin, out);
        server.verify();
        assertEquals(events, out.toString(StandardCharsets.UTF_8));
    }
}
