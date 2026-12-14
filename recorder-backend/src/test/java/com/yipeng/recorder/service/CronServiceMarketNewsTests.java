package com.yipeng.recorder.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.yipeng.recorder.job.JobCheckException;
import com.yipeng.recorder.job.JobContext;
import com.yipeng.recorder.job.MarketNewsSummaryRecordJobHandler;
import com.yipeng.recorder.model.JobExecution;
import com.yipeng.recorder.model.LlmPreference.Route;
import com.yipeng.recorder.model.Record;
import com.yipeng.recorder.model.ScheduledJobConfig;
import com.yipeng.recorder.model.User;
import com.yipeng.recorder.response.StockNewsSummaryResponse;
import com.yipeng.recorder.utils.DateTimeUtils;
import com.yipeng.recorder.utils.JobTriggerType;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.mockito.ArgumentCaptor;
import org.springframework.boot.web.client.RestTemplateBuilder;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.RestTemplate;

import java.time.ZonedDateTime;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicLong;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.*;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;

class CronServiceMarketNewsTests {

    private final MarketPulseApiService market = mock(MarketPulseApiService.class);
    private final RecordService records = mock(RecordService.class);
    private final UserService users = mock(UserService.class);
    private final DateTimeUtils clock = mock(DateTimeUtils.class);
    private final QdrantEmbeddingService embeddings = mock(QdrantEmbeddingService.class);
    private final CronService cron = new CronService(mock(SendEmailService.class), clock, market,
            mock(StockDailyHistoryService.class), users, records, embeddings);
    private final User admin = new User();

    CronServiceMarketNewsTests() {
        ReflectionTestUtils.setField(cron, "adminUsername", "admin");
        when(market.newsRoute()).thenReturn(Route.DEFAULT);
        when(users.findByUsername("admin")).thenReturn(admin);
        when(clock.getCurrentDateTime()).thenReturn(ZonedDateTime.parse("2026-12-11T21:30:00-05:00"));
    }

    @Test
    void mixedTopicsKeepTheirTypedKeysThroughRetriesAndRenderAsPhrases() throws Exception {
        var selected = List.of("topic:黄金价格", " msft ", "topic:Gold price");
        var group = List.of("MSFT", "topic:Gold price", "topic:黄金价格");
        when(market.getTrackedNewsSymbols()).thenReturn(selected);
        var plan = cron.planMarketNews(true, selected);
        assertEquals(List.of(group), plan.groups());
        assertEquals(plan.groups(), cron.planMarketNews(true, null).groups());
        var mapper = new ObjectMapper();
        var retry = mapper.readValue(mapper.writeValueAsBytes(plan), CronService.NewsPlan.class);
        when(market.getStockNewsSummary(group, plan.date(), plan.routing())).thenReturn(mapper.readValue("""
                {"summaries":[
                  {"symbol":"topic:黄金价格","article_count":0,"summary":"No verified news."},
                  {"symbol":"topic:Gold price","article_count":1,"articles":[
                    {"news_summary":"Gold climbed.","link":"https://example.org/story","search_sources":["SearXNG"]}]},
                  {"symbol":"msft","article_count":0,"summary":"No verified news."}
                ]}
                """, StockNewsSummaryResponse.class));
        when(records.createRecord(any(), anyList(), anyList(), anyList(), same(admin), isNull(),
                eq(true), anyMap())).thenAnswer(call -> {
            Record record = call.getArgument(0);
            record.setId(42L);
            return record;
        });
        var record = cron.createMarketNewsRecords(retry, 60).get(0);
        assertTrue(record.getContent().contains("**Topic · Gold price**\nGold climbed.\nhttps://example.org/story"));
        assertTrue(record.getContent().contains("**Topic · 黄金价格**\nNo verified news."));
        assertTrue(record.getTitle().contains("Gold price"));
        assertEquals(List.of("MSFT", "topic:黄金价格"), retry.executionDetails().get("noNewsSymbols"));
        verify(records).createRecord(any(), anyList(), anyList(),
                eq(List.of("MARKET_NEWS_SUMMARY", "MARKET_PULSE", plan.date(), "MSFT", "NEWS_TOPIC")),
                same(admin), isNull(), eq(true), eq(Map.of("source", "market_pulse", "summary_date", plan.date(),
                        "symbols", "MSFT", "topics", "Gold price,黄金价格")));
        assertTrue(cron.createMarketNewsRecords(retry, 60).isEmpty());
    }

    @Test
    void budgetFailureIsVisibleAndDoesNotCreateAnEmptyRecord() {
        var plan = cron.planMarketNews(false, List.of("AMD"));
        when(market.getStockNewsSummary(List.of("AMD"), plan.date(), plan.routing()))
                .thenThrow(new org.springframework.web.client.HttpClientErrorException(
                        org.springframework.http.HttpStatus.PAYMENT_REQUIRED));
        var failure = assertThrows(JobCheckException.class, () -> cron.createMarketNewsRecords(plan, 30));
        assertEquals(Map.of("AMD", "Insufficient monthly OpenAI news budget"),
                failure.getDetails().get("failureReasons"));
        assertEquals(List.of(), failure.getDetails().get("noNewsSymbols"));
        verifyNoInteractions(records);
    }

    @Test
    void groupRequestsUseScopedTokensAndCarryTheOriginalDate() {
        var auth = mock(MarketPulseAuthTokenService.class);
        when(auth.issueSystemToken("llm")).thenReturn("list-token", "group-token");
        var client = new RestTemplate();
        var builder = mock(RestTemplateBuilder.class, RETURNS_SELF);
        when(builder.build()).thenReturn(client);
        var gateway = new MarketPulseApiService(client, builder, mock(SendEmailService.class), auth, null);
        ReflectionTestUtils.setField(gateway, "marketPulseBaseUrl", "http://pulse");
        var server = MockRestServiceServer.bindTo(client).build();
        server.expect(requestTo("http://pulse/news/symbols")).andExpect(method(HttpMethod.GET))
                .andExpect(header("Authorization", "Bearer list-token"))
                .andRespond(withSuccess("[\"AMD\"]", MediaType.APPLICATION_JSON));
        server.expect(requestTo("http://pulse/news/stock-summary")).andExpect(method(HttpMethod.POST))
                .andExpect(header("Authorization", "Bearer group-token"))
                .andExpect(content().json("""
                        {"symbols":["AMD"],"reporting_date":"2026-12-11",
                         "routing":{"primary":"local","fallback":"none","searchProvider":"combined","monthlyBudgetUsd":10,
                                    "supplementalModel":"gpt-6-luna"}}
                        """))
                .andRespond(withSuccess("""
                        {"model":"local","summaries":[{"symbol":"AMD","articles":[
                          {"news_summary":"News.","link":"https://example.org/story"}]}]}
                        """, MediaType.APPLICATION_JSON));

        var response = gateway.getStockNewsSummary(gateway.getTrackedNewsSymbols(), "2026-12-11",
                new Route("gpt-6-luna", "none", "openai", java.math.BigDecimal.TEN));
        assertEquals("News.", response.getSummaries().get(0).getArticles().get(0).getNewsSummary());
        verify(builder).setReadTimeout(java.time.Duration.ofMinutes(46));
        server.verify();
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void savesOneSourcePerLineUnderItsSymbol(boolean manual) throws Exception {
        when(market.getTrackedNewsSymbols()).thenReturn(List.of("SPY", " amd ", "MSFT", "AMD"));
        when(market.getStockNewsSummary(List.of("AMD", "MSFT", "SPY"), "2026-12-11", Route.DEFAULT)).thenReturn(new ObjectMapper().readValue("""
                {
                  "generated_at": "2026-12-11T21:30:00-05:00",
                  "summaries": [
                    {"symbol":"SPY","summary":"Aggregate should be omitted.",
                     "searched_with":["SearXNG","OpenAI Web Search"],"articles":[
                      {"search_sources":["SearXNG (Bing News)"],"news_summary":"The index\\nrose.","link":"https://news.example/shared"},
                      {"search_sources":["OpenAI Web Search"],"news_summary":"Other news.","link":"http://news.example/index"}]},
                    {"symbol":"AMD","summary":"Results released.","searched_with":["SearXNG"],"articles":[
                      {"link":" https://news.example/results?a=1&b=2 ","search_sources":["SearXNG"]}, null, {}, {"link":" "},
                      {"link":"https://news.example/shared"}, {"link":"https://news.example/shared"},
                      {"link":"not a link"}, {"link":"https://news.example/bad\\nextra row"}]},
                    {"symbol":"MSFT","searched_with":["SearXNG"],"unavailable_searches":["OpenAI Web Search"],
                     "summary":"No verified news for 2026-12-11.","articles":null}
                  ]
                }
                """, StockNewsSummaryResponse.class));
        ArgumentCaptor<Record> saved = ArgumentCaptor.forClass(Record.class);
        when(records.createRecord(saved.capture(), anyList(), anyList(), anyList(),
                same(admin), isNull(), eq(true), anyMap())).thenAnswer(call -> call.getArgument(0));

        if (manual) {
            cron.createManualMarketNewsSummaryRecord();
        } else {
            cron.createMarketNewsSummaryRecord("21:30");
        }

        assertEquals("""
                Generated at: 2026-12-11T21:30:00-05:00

                **AMD**
                Results released.
                https://news.example/results?a=1&b=2
                *Via SearXNG*
                https://news.example/shared

                **MSFT**
                No verified news for 2026-12-11.

                **SPY**
                The index rose.
                https://news.example/shared
                *Via SearXNG (Bing News)*

                Other news.
                http://news.example/index
                *Via OpenAI Web Search*""", saved.getValue().getContent());
    }

    @Test
    void savesReadyGroupBeforeSlowerGroupFinishesAndResumesOnlyIncompleteGroup() throws Exception {
        List<String> slow = List.of("A", "B", "C");
        List<String> fast = List.of("D");
        when(market.getTrackedNewsSymbols()).thenReturn(List.of("D", "B", "C", "A"));
        ObjectMapper mapper = new ObjectMapper();
        var handler = new MarketNewsSummaryRecordJobHandler(cron, mapper);
        var config = new ScheduledJobConfig();
        config.setMaxRuntimeSeconds(5400L);
        var execution = new JobExecution();
        execution.setStartedAt(ZonedDateTime.now());

        CountDownLatch started = new CountDownLatch(1);
        AtomicBoolean indexedBeforeSlow = new AtomicBoolean();
        CountDownLatch indexed = new CountDownLatch(1);
        when(market.getStockNewsSummary(slow, "2026-12-11", Route.DEFAULT)).thenAnswer(call -> {
            started.countDown();
            indexedBeforeSlow.set(indexed.await(5, TimeUnit.SECONDS));
            return new StockNewsSummaryResponse(); // Missing group members must never be published.
        }).thenReturn(mapper.readValue("""
                {"summaries":[{"symbol":"B","article_count":0,"instrument_resolved":false},
                              {"symbol":"A","article_count":1},{"symbol":"C","article_count":0}]}
                """, StockNewsSummaryResponse.class));
        when(market.getStockNewsSummary(fast, "2026-12-11", Route.DEFAULT)).thenAnswer(call -> {
            assertTrue(started.await(5, TimeUnit.SECONDS));
            return mapper.readValue("""
                    {"summaries":[{"symbol":"D","article_count":0,"summary":"No verified news for 2026-12-11."}]}
                    """, StockNewsSummaryResponse.class);
        });
        AtomicLong ids = new AtomicLong();
        when(records.createRecord(any(), anyList(), anyList(), anyList(), same(admin), isNull(),
                eq(true), anyMap())).thenAnswer(call -> {
            Record record = call.getArgument(0);
            record.setId(ids.incrementAndGet());
            return record;
        });
        when(embeddings.upsertRecordAsync(any(), same(admin))).thenAnswer(call -> {
            indexed.countDown();
            return null;
        });

        JobCheckException failure = assertThrows(JobCheckException.class, () ->
                handler.run(new JobContext(config, execution, Map.of(), JobTriggerType.SCHEDULED, null)));
        assertEquals(List.of(1L), failure.getDetails().get("createdRecordIds"));
        assertEquals(List.of("A,B,C"), failure.getDetails().get("failedGroups"));
        assertEquals(List.of("D"), failure.getDetails().get("noNewsSymbols"));
        assertEquals(slow, failure.getDetails().get("failedSymbols"));
        assertTrue(indexedBeforeSlow.get());
        assertEquals(1, ids.get());
        var parameters = mapper.readValue(mapper.writeValueAsString(failure.getDetails()),
                new com.fasterxml.jackson.core.type.TypeReference<Map<String, Object>>() {});
        var result = handler.run(new JobContext(config, execution, parameters, JobTriggerType.RETRY, null));
        assertEquals(List.of(2L, 1L), result.details().get("createdRecordIds"));
        assertEquals(List.of("C", "D"), result.details().get("noNewsSymbols"));
        assertEquals(List.of(), result.details().get("failedSymbols"));
        verify(market).getTrackedNewsSymbols();
        verify(market).getStockNewsSummary(fast, "2026-12-11", Route.DEFAULT);
        verify(market, times(2)).getStockNewsSummary(slow, "2026-12-11", Route.DEFAULT);
        verify(embeddings, times(2)).upsertRecordAsync(any(), same(admin));
    }

    @Test
    void manualRunReportsUnsavedGroupAndRefreshesNoNewsResultsOnRetry() throws Exception {
        var mapper = new ObjectMapper();
        var handler = new MarketNewsSummaryRecordJobHandler(cron, mapper);
        var config = new ScheduledJobConfig();
        var execution = new JobExecution();
        execution.setStartedAt(ZonedDateTime.now());
        var group = List.of("AMD", "MSFT");
        when(market.getTrackedNewsSymbols()).thenReturn(group);
        when(market.getStockNewsSummary(group, "2026-12-11", Route.DEFAULT)).thenReturn(
                mapper.readValue("""
                        {"summaries":[{"symbol":"amd","article_count":0},{"symbol":"MSFT","article_count":1}]}
                        """, StockNewsSummaryResponse.class),
                mapper.readValue("""
                        {"summaries":[{"symbol":"AMD","article_count":1},{"symbol":"MSFT","article_count":1}]}
                        """, StockNewsSummaryResponse.class));
        when(records.createRecord(any(), anyList(), anyList(), anyList(), same(admin), isNull(),
                eq(true), anyMap())).thenThrow(new IllegalStateException("Save failed")).thenAnswer(call -> {
            Record record = call.getArgument(0);
            record.setId(42L);
            return record;
        });

        var failure = assertThrows(JobCheckException.class, () ->
                handler.run(new JobContext(config, execution, Map.of(), JobTriggerType.MANUAL, admin)));
        assertEquals(group, failure.getDetails().get("failedSymbols"));
        assertEquals(List.of("AMD"), failure.getDetails().get("noNewsSymbols"));
        var result = handler.run(new JobContext(config, execution, failure.getDetails(), JobTriggerType.RETRY, admin));
        assertEquals(Map.of("createdRecordIds", List.of(42L), "failedSymbols", List.of(),
                        "noNewsSymbols", List.of(), "rateLimitedSymbols", List.of()),
                result.details());
    }

    @Test
    void rateLimitsSaveTheGroupAndReportAffectedSymbolsSeparately() throws Exception {
        var group = List.of("AMD", "MSFT", "SPY");
        when(market.getTrackedNewsSymbols()).thenReturn(group);
        when(market.getStockNewsSummary(group, "2026-12-11", Route.DEFAULT)).thenReturn(
                new ObjectMapper().readValue("""
                    {"summaries":[
                        {"symbol":"AMD","article_count":0,"rate_limited":true,"summary":"Coverage incomplete."},
                        {"symbol":"MSFT","article_count":1,"rate_limited":true,"articles":[
                            {"news_summary":"Microsoft released a patch.","link":"https://news.example/msft",
                             "search_sources":["Yahoo Finance"]}]},
                        {"symbol":"SPY","article_count":0,"summary":"No verified news."}
                    ]}
                    """, StockNewsSummaryResponse.class));
        when(records.createRecord(any(), anyList(), anyList(), anyList(), same(admin), isNull(),
                eq(true), anyMap())).thenAnswer(call -> {
            Record record = call.getArgument(0);
            record.setId(42L);
            return record;
        });
        var plan = cron.planMarketNews(true, null);
        var saved = cron.createMarketNewsRecords(plan, 60);
        assertEquals(1, saved.size());
        assertTrue(saved.get(0).getContent().contains("**AMD**\nCoverage incomplete."));
        assertTrue(saved.get(0).getContent().contains("https://news.example/msft\n*Via Yahoo Finance*"));
        assertEquals(List.of("AMD", "MSFT"), plan.executionDetails().get("rateLimitedSymbols"));
        assertEquals(List.of("SPY"), plan.executionDetails().get("noNewsSymbols"));
        assertEquals(List.of(), plan.executionDetails().get("failedSymbols"));
    }

    @Test
    void exhaustedBudgetDoesNotPublishOrStartNewRequests() {
        when(market.getTrackedNewsSymbols()).thenReturn(List.of("AMD"));
        var plan = cron.planMarketNews(true, null);
        var failure = assertThrows(JobCheckException.class, () -> cron.createMarketNewsRecords(plan, 0));
        assertEquals(List.of("AMD"), failure.getDetails().get("failedSymbols"));
        assertEquals(List.of(), failure.getDetails().get("noNewsSymbols"));
        verify(market, never()).getStockNewsSummary(anyList(), anyString(), any());
        verifyNoInteractions(records, embeddings);
    }
}
