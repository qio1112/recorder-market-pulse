package com.yipeng.recorder.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.yipeng.recorder.controller.AdminToolsController;
import com.yipeng.recorder.exception.GlobalExceptionHandler;
import com.yipeng.recorder.job.*;
import com.yipeng.recorder.model.JobExecution;
import com.yipeng.recorder.model.ScheduledJobConfig;
import com.yipeng.recorder.model.User;
import com.yipeng.recorder.repository.JobExecutionRepository;
import com.yipeng.recorder.repository.ScheduledJobConfigRepository;
import com.yipeng.recorder.request.MarketPulseUpdateStockDataRequest;
import com.yipeng.recorder.utils.DateTimeUtils;
import com.yipeng.recorder.utils.JobTriggerType;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.client.RestTemplate;

import java.time.ZonedDateTime;
import java.util.List;
import java.util.Map;
import java.util.Optional;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.header;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.method;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

class JobSymbolTests {
    private static final String EDIT = "/api/admin-tools/jobs/configs/1/symbols";
    private static final String PULSE = "http://pulse/admin/job-symbols/STOCK_OPTION_DATA_UPDATE";
    private static final String BODY = """
            {"option":{"version":"abc","original":["SPY","AMD"],"symbols":["AMD","QQQ"],"selected":["QQQ"]}}
            """;
    private final JobSchedulerService scheduler = mock(JobSchedulerService.class);
    private final JobExecutionRepository repo = mock(JobExecutionRepository.class);
    private final ScheduledJobConfig config = new ScheduledJobConfig();
    private final User admin = mock(User.class);
    private MockMvc mvc;
    private MockRestServiceServer pulse;

    @BeforeEach
    void setup() {
        var users = mock(UserService.class);
        when(users.findUserFromAuthentication()).thenReturn(admin);
        when(admin.isAdmin()).thenReturn(true);
        var tokens = mock(MarketPulseAuthTokenService.class);
        when(tokens.issueForUser(admin, "symbols")).thenReturn("test-token");
        var client = new RestTemplate();
        pulse = MockRestServiceServer.bindTo(client).build();
        var gateway = new MarketPulseApiService(client, null, null, tokens, null);
        ReflectionTestUtils.setField(gateway, "marketPulseBaseUrl", "http://pulse");
        var configs = mock(ScheduledJobConfigRepository.class);
        config.setJobType(JobType.STOCK_OPTION_DATA_UPDATE);
        config.setJobKey("option");
        config.setRetryCount(1);
        config.setParametersJson("{\"timeName\":\"10:05\",\"fearGreedPeriod\":\"OPEN\"}");
        when(configs.findById(1L)).thenReturn(Optional.of(config));
        when(repo.save(any(JobExecution.class))).thenAnswer(call -> {
            JobExecution execution = call.getArgument(0);
            execution.setId(55L);
            return execution;
        });
        var executions = new JobExecutionService(configs, repo, null, null, null, new ObjectMapper());
        var jobs = new AdminJobService(configs, executions, null, scheduler, null, gateway);
        mvc = MockMvcBuilders.standaloneSetup(new AdminToolsController(users, null, jobs))
                .setControllerAdvice(new GlobalExceptionHandler()).build();
    }

    @Test
    void saveOnlyReturnsNewVersionWithoutCreatingAnExecution() throws Exception {
        config.setJobType(JobType.MARKET_NEWS_SUMMARY_RECORD);
        String body = """
                {"news":{"version":"abc","original":["GOLD","AMD"],
                  "symbols":["topic:GOLD","topic:黄金价格"],"selected":[]}}
                """;
        pulse.expect(requestTo("http://pulse/admin/job-symbols/MARKET_NEWS_SUMMARY_RECORD"))
                .andExpect(method(HttpMethod.PUT))
                .andExpect(header("Authorization", "Bearer test-token"))
                .andExpect(org.springframework.test.web.client.match.MockRestRequestMatchers.content().json(body))
                .andRespond(withSuccess("{\"saved\":true,\"versions\":{\"news\":\"def\"}}", MediaType.APPLICATION_JSON));
        mvc.perform(put(EDIT).contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isOk()).andExpect(jsonPath("$.versions.news").value("def"));
        mvc.perform(post(EDIT + "/run").contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isBadRequest());
        verifyNoInteractions(repo, scheduler);
        pulse.verify();
    }

    @Test
    void saveOnlyPassesThroughOptionFileConflicts() throws Exception {
        pulse.expect(requestTo(PULSE)).andExpect(method(HttpMethod.PUT))
                .andRespond(withStatus(HttpStatus.CONFLICT).contentType(MediaType.APPLICATION_JSON)
                        .body("{\"detail\":\"added TSLA\"}"));
        mvc.perform(put(EDIT).contentType(MediaType.APPLICATION_JSON).content(BODY))
                .andExpect(status().isConflict()).andExpect(jsonPath("$.detail").value("added TSLA"));
        verifyNoInteractions(repo, scheduler);
        pulse.verify();
    }

    @Test
    void manualNewsSelectionCarriesOnlyCheckedTypedKeys() throws Exception {
        config.setJobType(JobType.MARKET_NEWS_SUMMARY_RECORD);
        String body = """
                {"news":{"version":"abc","original":["MSFT"],
                  "symbols":["MSFT","topic:Gold price","topic:黄金价格"],
                  "selected":["MSFT","topic:黄金价格"]}}
                """;
        pulse.expect(requestTo("http://pulse/admin/job-symbols/MARKET_NEWS_SUMMARY_RECORD"))
                .andExpect(method(HttpMethod.PUT))
                .andExpect(org.springframework.test.web.client.match.MockRestRequestMatchers.content().json(body))
                .andRespond(withSuccess());
        mvc.perform(post(EDIT + "/run").contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isAccepted());
        var execution = ArgumentCaptor.forClass(JobExecution.class);
        verify(repo).save(execution.capture());
        var params = new ObjectMapper().readTree(execution.getValue().getParametersJson());
        assertEquals("[\"MSFT\",\"topic:黄金价格\"]", params.at("/runSymbols/news").toString());
        verify(scheduler).runExecutionAfterCommit(55L);
        pulse.verify();
    }

    @Test
    void savesTheListAndQueuesOnlyTheCheckedSymbols() throws Exception {
        pulse.expect(requestTo(PULSE)).andExpect(method(HttpMethod.GET))
                .andExpect(header("Authorization", "Bearer test-token"))
                .andRespond(withSuccess("{\"option\":{\"symbols\":[\"SPY\",\"AMD\"]}}", MediaType.APPLICATION_JSON));
        pulse.expect(requestTo(PULSE)).andExpect(method(HttpMethod.PUT))
                .andExpect(header("Authorization", "Bearer test-token"))
                .andExpect(org.springframework.test.web.client.match.MockRestRequestMatchers.content().json(BODY))
                .andRespond(withSuccess());
        mvc.perform(get(EDIT)).andExpect(status().isOk()).andExpect(jsonPath("$.files.option.symbols[0]").value("SPY"));
        mvc.perform(post(EDIT+"/run").contentType(MediaType.APPLICATION_JSON).content(BODY))
                .andExpect(status().isAccepted()).andExpect(jsonPath("$.id").value(55));
        var execution = ArgumentCaptor.forClass(JobExecution.class);
        verify(repo).save(execution.capture());
        var params = new ObjectMapper().readTree(execution.getValue().getParametersJson());
        assertEquals("[\"QQQ\"]", params.at("/runSymbols/option").toString());
        assertEquals("OPEN", params.get("fearGreedPeriod").asText());
        assertFalse(config.getParametersJson().contains("runSymbols"));
        verify(scheduler).runExecutionAfterCommit(55L);
        pulse.verify();
    }

    @Test
    void staleFileReturnsDiffAndDoesNotDispatch() throws Exception {
        pulse.expect(requestTo(PULSE)).andRespond(withStatus(HttpStatus.CONFLICT)
                .contentType(MediaType.APPLICATION_JSON).body("{\"detail\":\"added TSLA, removed SPY\"}"));
        mvc.perform(post(EDIT+"/run").contentType(MediaType.APPLICATION_JSON).content(BODY))
                .andExpect(status().isConflict()).andExpect(jsonPath("$.detail").value("added TSLA, removed SPY"));
        verifyNoInteractions(scheduler);
        pulse.verify();
    }

    @Test
    void nonAdminAndUnrelatedJobsCannotEdit() throws Exception {
        when(admin.isAdmin()).thenReturn(false);
        mvc.perform(get(EDIT)).andExpect(status().isForbidden());
        mvc.perform(put(EDIT).contentType(MediaType.APPLICATION_JSON).content(BODY)).andExpect(status().isForbidden());
        mvc.perform(post(EDIT+"/run").contentType(MediaType.APPLICATION_JSON).content(BODY)).andExpect(status().isForbidden());
        when(admin.isAdmin()).thenReturn(true);
        config.setJobType(JobType.SERVER_STATUS_EMAIL);
        mvc.perform(put(EDIT).contentType(MediaType.APPLICATION_JSON).content(BODY)).andExpect(status().isBadRequest());
        mvc.perform(post(EDIT+"/run").contentType(MediaType.APPLICATION_JSON).content(BODY)).andExpect(status().isBadRequest());
        verifyNoInteractions(scheduler, repo);
    }

    @Test
    void skippedRunLeavesSharedFileUntouched() throws Exception {
        when(repo.existsByJobKeyAndStatusIn(eq("option"), any())).thenReturn(true);
        mvc.perform(post(EDIT+"/run").contentType(MediaType.APPLICATION_JSON).content(BODY))
                .andExpect(status().isAccepted()).andExpect(jsonPath("$.status").value("SKIPPED"));
        verifyNoInteractions(scheduler);
    }

    @Test
    void selectedOptionsAndEmptyStocksDoNotFallBackToDefaultLists() {
        var market = mock(MarketPulseApiService.class);
        var clock = mock(DateTimeUtils.class);
        when(clock.getCurrentDateTime()).thenReturn(ZonedDateTime.now());
        var cron = new CronService(null, clock, market, null, null, null, null);
        var options = List.of("SPY");
        cron.updateStockOptionDataJob("manual", options);
        var request = ArgumentCaptor.forClass(MarketPulseUpdateStockDataRequest.class);
        verify(market).runUpdateStockOptionDataApi(request.capture());
        assertEquals(options, request.getValue().getOptionSymbols());
        assertTrue(cron.updateStockDailyHistory("manual", List.of()).detail().contains("Skipped"));
        assertTrue(cron.updateStockOptionDataJob("manual", List.of()).detail().contains("Skipped"));
        assertEquals(List.of(List.of("AMD")), cron.planMarketNews(true, List.of("AMD")).groups());
        var context = new JobContext(config, null, Map.of("runSymbols", Map.of("option", options)),
                JobTriggerType.MANUAL, admin);
        new CombineExpiredOptionParquetJobHandler(cron).run(context);
        verify(market).combineExpiredOptionParquetFiles(options);
        verify(market).newsRoute();
        verifyNoMoreInteractions(market);
    }
}
