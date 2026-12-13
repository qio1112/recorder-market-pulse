package com.yipeng.recorder.job;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.yipeng.recorder.service.CronService;
import com.yipeng.recorder.service.SendEmailService;
import com.yipeng.recorder.utils.DateTimeUtils;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.mockito.ArgumentCaptor;
import org.springframework.test.util.ReflectionTestUtils;

import java.math.BigDecimal;
import java.util.HashMap;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.doReturn;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.spy;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class StockJobFearGreedTests {

    private final FearGreedStockJobStep fearGreed = mock(FearGreedStockJobStep.class);
    private final SendEmailService sendEmailService = mock(SendEmailService.class);

    @Test
    void capturesMarketPeriodsAtTheThreeRequestedSchedules() throws Exception {
        ObjectMapper mapper = new ObjectMapper();
        Map<String, String> captures = new HashMap<>();
        for (BuiltInJobDefinition job : BuiltInJobDefinitions.all()) {
            JsonNode parameters = mapper.readTree(job.parametersJson());
            if (parameters.has("fearGreedPeriod")) {
                captures.put(job.jobKey(),
                        String.join(" | ", job.jobType(), job.cronExpression(), parameters.get("fearGreedPeriod").asText()));
            }
        }

        assertEquals(Map.of(
                "stock-option-update-1005", "STOCK_OPTION_DATA_UPDATE | 0 5 10 * * MON-FRI | OPEN",
                "stock-option-update-1330", "STOCK_OPTION_DATA_UPDATE | 0 30 13 * * MON-FRI | NOON",
                "stock-after-close-refresh-1630", "STOCK_AFTER_CLOSE_REFRESH | 0 30 16 * * MON-FRI | CLOSE"
        ), captures);
    }

    @ParameterizedTest
    @CsvSource({"10:05, OPEN", "13:30, NOON"})
    void optionUpdateReportsTheSavedIndexScoreInTheAdminEmail(String time, String period) throws Exception {
        CronService cron = cronService();
        JobContext context = context(time, period);
        Map<String, Object> reading = Map.of("period", period, "score", new BigDecimal("24.89"));
        when(fearGreed.run(context)).thenReturn(new CronService.StockJobResult(
                "Fear & Greed Index", "Updated " + period + " reading to 24.89.", reading));
        doReturn(new CronService.StockJobResult("Update stock option data", "Option prices updated."))
                .when(cron).updateStockOptionDataJob(time, null);

        JobResult result = new StockOptionDataUpdateJobHandler(cron, fearGreed).run(context);

        assertEquals(reading, result.details().get("fearGreed"));
        String email = emailContent();
        assertTrue(email.contains("Option prices updated."));
        assertTrue(email.contains("Updated " + period + " reading to 24.89."));
    }

    @ParameterizedTest
    @CsvSource({
            "SUCCESS, Updated CLOSE reading to 24.89.",
            "FAILED, CLOSE reading unavailable after retries."
    })
    void afterCloseRefreshEmailsBothStockUpdatesAndTheIndexOutcome(String status, String indexDetail) throws Exception {
        CronService cron = cronService();
        JobContext context = context("16:30", "CLOSE");
        Map<String, Object> reading = Map.of("period", "CLOSE", "status", status);
        when(fearGreed.run(context)).thenReturn(new CronService.StockJobResult(
                "Fear & Greed Index", indexDetail, reading));
        doReturn(new CronService.StockJobResult("Update stock option data", "Option prices updated."))
                .when(cron).updateStockOptionDataJob("16:30", null);
        doReturn(new CronService.StockJobResult("Update stock daily history", "Daily history updated."))
                .when(cron).updateStockDailyHistory("16:30", null);

        JobResult result = new StockAfterCloseRefreshJobHandler(cron, fearGreed).run(context);

        assertEquals("Option prices updated.", result.details().get("optionDataDetail"));
        assertEquals("Daily history updated.", result.details().get("dailyHistoryDetail"));
        assertEquals(reading, result.details().get("fearGreed"));
        String email = emailContent();
        assertTrue(email.contains("Option prices updated."));
        assertTrue(email.contains("Daily history updated."));
        assertTrue(email.contains(indexDetail));
    }

    private CronService cronService() {
        DateTimeUtils dateTimeUtils = mock(DateTimeUtils.class);
        when(dateTimeUtils.getCurrentDateString()).thenReturn("2026-11-27");
        CronService cron = spy(new CronService(sendEmailService, dateTimeUtils, null, null, null, null, null));
        ReflectionTestUtils.setField(cron, "adminEmail", "admin@example.test");
        return cron;
    }

    private JobContext context(String time, String period) {
        return new JobContext(null, null, Map.of("timeName", time, "fearGreedPeriod", period), null, null);
    }

    private String emailContent() throws Exception {
        ArgumentCaptor<String> subject = ArgumentCaptor.forClass(String.class);
        ArgumentCaptor<String> content = ArgumentCaptor.forClass(String.class);
        verify(sendEmailService).sendEmail(eq("admin@example.test"), subject.capture(), content.capture(), isNull());
        assertTrue(subject.getValue().contains("Stock data jobs"));
        return content.getValue();
    }
}
