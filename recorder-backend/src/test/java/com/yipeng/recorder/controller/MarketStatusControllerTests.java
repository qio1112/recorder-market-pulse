package com.yipeng.recorder.controller;

import com.fasterxml.jackson.databind.SerializationFeature;
import com.yipeng.recorder.exception.GlobalExceptionHandler;
import com.yipeng.recorder.model.FearGreedReading;
import com.yipeng.recorder.model.FearGreedReading.MarketPeriod;
import com.yipeng.recorder.model.StockDailyHistory;
import com.yipeng.recorder.model.User;
import com.yipeng.recorder.repository.FearGreedReadingRepository;
import com.yipeng.recorder.service.MarketPulseApiService;
import com.yipeng.recorder.service.MarketStatusService;
import com.yipeng.recorder.service.StockDailyHistoryService;
import com.yipeng.recorder.service.UserService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.EnumSource;
import org.springframework.boot.web.client.RestTemplateBuilder;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.Jackson2ObjectMapperBuilder;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.client.RestTemplate;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

class MarketStatusControllerTests {

    private static final String MARKET_PULSE_URL = "http://market-pulse";
    private static final String REFRESH_PATH = "/api/market-status/fear-greed/refresh";
    private static final LocalDate TRADE_DATE = LocalDate.of(2026, 11, 27);
    private static final List<String> MARKET_SYMBOLS = List.of("^SPX", "DX-Y.NYB", "^VIX", "^TNX");

    private final FearGreedReadingRepository readings = mock(FearGreedReadingRepository.class);
    private final StockDailyHistoryService stockHistory = mock(StockDailyHistoryService.class);
    private final UserService users = mock(UserService.class);
    private final RestTemplate restTemplate = new RestTemplate();
    private final MockRestServiceServer marketPulse = MockRestServiceServer.bindTo(restTemplate).build();
    private MarketStatusService marketStatus;
    private MockMvc mvc;

    @BeforeEach
    void setUp() {
        RestTemplateBuilder builder = new RestTemplateBuilder()
                .additionalCustomizers(template -> template.setRequestFactory(restTemplate.getRequestFactory()));
        MarketPulseApiService gateway = new MarketPulseApiService(restTemplate, builder, null, null, null);
        ReflectionTestUtils.setField(gateway, "marketPulseBaseUrl", MARKET_PULSE_URL);
        marketStatus = new MarketStatusService(stockHistory, gateway, readings);
        mvc = MockMvcBuilders.standaloneSetup(new MarketStatusController(marketStatus, users))
                .setControllerAdvice(new GlobalExceptionHandler())
                .setMessageConverters(new MappingJackson2HttpMessageConverter(
                        Jackson2ObjectMapperBuilder.json()
                                .featuresToDisable(SerializationFeature.WRITE_DATES_AS_TIMESTAMPS)
                                .build()))
                .build();
    }

    @Test
    void getReturnsDailyMarketClosesAndFearGreedCloses() throws Exception {
        when(stockHistory.getHistoryBySymbols(MARKET_SYMBOLS)).thenReturn(Map.of(
                "^SPX", List.of(stockClose("6150.50")),
                "DX-Y.NYB", List.of(stockClose("101.85")),
                "^VIX", List.of(stockClose("18.25")),
                "^TNX", List.of(stockClose("4.12"))
        ));
        FearGreedReading reading = mock(FearGreedReading.class);
        when(reading.getTradeDate()).thenReturn(TRADE_DATE);
        when(reading.getScore()).thenReturn(new BigDecimal("24.89"));
        when(readings.findByMarketPeriodOrderByTradeDateAsc(MarketPeriod.CLOSE)).thenReturn(List.of(reading));

        mvc.perform(get("/api/market-status"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.spx[0].date").value("2026-11-27"))
                .andExpect(jsonPath("$.spx[0].close").value(6150.50))
                .andExpect(jsonPath("$.dollarIndex[0].date").value("2026-11-27"))
                .andExpect(jsonPath("$.dollarIndex[0].close").value(101.85))
                .andExpect(jsonPath("$.vix[0].close").value(18.25))
                .andExpect(jsonPath("$.treasuryYield[0].close").value(4.12))
                .andExpect(jsonPath("$.fearGreed[0].date").value("2026-11-27"))
                .andExpect(jsonPath("$.fearGreed[0].value").value(24.89));
        verify(readings).findByMarketPeriodOrderByTradeDateAsc(MarketPeriod.CLOSE);
    }

    @Test
    void getReturnsEmptySeriesForMissingSymbols() throws Exception {
        when(stockHistory.getHistoryBySymbols(MARKET_SYMBOLS))
                .thenReturn(Map.of("^VIX", List.of(stockClose("18.25"))));

        mvc.perform(get("/api/market-status"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.spx").isEmpty())
                .andExpect(jsonPath("$.dollarIndex").isEmpty())
                .andExpect(jsonPath("$.vix[0].close").value(18.25))
                .andExpect(jsonPath("$.treasuryYield").isEmpty())
                .andExpect(jsonPath("$.fearGreed").isEmpty());
    }

    @Test
    void refreshUsesCnnTradeDateAndSavesCloseThroughTheBackend() throws Exception {
        mockAdmin();
        expectMarketPulse("""
                {"trade_date":"2026-11-27","score":24.89,"value":"2026-11-27 18:59:59, 24.89","file_updated":false}
                """);

        mvc.perform(post(REFRESH_PATH))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.date").value("2026-11-27"))
                .andExpect(jsonPath("$.value").value(24.89));
        marketPulse.verify();
        verify(readings).upsert(TRADE_DATE, "CLOSE", new BigDecimal("24.89000000"));
    }

    @Test
    void rejectsInvalidUpstreamScoresWithoutWriting() throws Exception {
        mockAdmin();
        expectMarketPulse("""
                {"trade_date":"2026-11-27","score":101}
                """);

        mvc.perform(post(REFRESH_PATH)).andExpect(status().isBadGateway());
        marketPulse.verify();
        verifyNoInteractions(readings);
    }

    @Test
    void rejectsRefreshFromNonAdminWithoutWriting() throws Exception {
        when(users.findUserFromAuthentication()).thenReturn(new User());

        mvc.perform(post(REFRESH_PATH)).andExpect(status().isForbidden());
        verifyNoInteractions(readings);
    }

    @ParameterizedTest
    @EnumSource(MarketPeriod.class)
    void scheduledRefreshUsesCurrentReadingAndSavesTheRequestedPeriod(MarketPeriod period) {
        expectMarketPulse("/fear-greed-index?update_file=false&current=true", """
                {"trade_date":"2026-11-27","score":24.89}
                """);

        var result = marketStatus.refreshFearGreed(period, TRADE_DATE);

        marketPulse.verify();
        assertEquals(TRADE_DATE, result.date());
        assertEquals(new BigDecimal("24.89000000"), result.value());
        verify(readings).upsert(TRADE_DATE, period.name(), result.value());
    }

    @Test
    void scheduledRefreshRejectsAReadingFromThePreviousTradeDate() {
        expectMarketPulse("/fear-greed-index?update_file=false&current=true", """
                {"trade_date":"2026-11-25","score":24.89}
                """);

        assertThrows(IllegalStateException.class, () -> marketStatus.refreshFearGreed(MarketPeriod.OPEN, TRADE_DATE));

        marketPulse.verify();
        verifyNoInteractions(readings);
    }

    private void mockAdmin() {
        User admin = mock(User.class);
        when(admin.isAdmin()).thenReturn(true);
        when(users.findUserFromAuthentication()).thenReturn(admin);
    }

    private StockDailyHistory stockClose(String close) {
        StockDailyHistory row = new StockDailyHistory();
        row.setTradeDate(TRADE_DATE);
        row.setClose(new BigDecimal(close));
        return row;
    }

    private void expectMarketPulse(String json) {
        expectMarketPulse("/fear-greed-index?update_file=false", json);
    }

    private void expectMarketPulse(String path, String json) {
        marketPulse.expect(requestTo(MARKET_PULSE_URL + path))
                .andRespond(withSuccess(json, MediaType.APPLICATION_JSON));
    }
}
