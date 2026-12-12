package com.yipeng.recorder.job;

import com.yipeng.recorder.model.FearGreedReading.MarketPeriod;
import com.yipeng.recorder.model.JobExecution;
import com.yipeng.recorder.response.MarketStatusResponse.FearGreedPoint;
import com.yipeng.recorder.service.CronService.StockJobResult;
import com.yipeng.recorder.service.MarketStatusService;
import com.yipeng.recorder.utils.JobTriggerType;
import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.ZonedDateTime;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class FearGreedStockJobStepTests {

    private static final LocalDate EXPECTED_DATE = LocalDate.of(2026, 11, 27);
    private final MarketStatusService marketStatus = mock(MarketStatusService.class);
    private final FearGreedStockJobStep step = new FearGreedStockJobStep(marketStatus);

    @Test
    void retriesOnlyTheCaptureAndReportsTheSavedScore() {
        BigDecimal value = new BigDecimal("24.88571429");
        when(marketStatus.refreshFearGreed(MarketPeriod.NOON, EXPECTED_DATE))
                .thenThrow(new IllegalStateException("Temporary failure"))
                .thenReturn(new FearGreedPoint(EXPECTED_DATE, value));

        StockJobResult result = step.run(context(Map.of("fearGreedPeriod", "NOON")));

        assertEquals("SUCCESS", result.details().get("status"));
        assertEquals(2, result.details().get("attempts"));
        assertEquals(value, result.details().get("value"));
        assertTrue(result.detail().contains("Updated NOON reading for 2026-11-27 to 24.89"));
        verify(marketStatus, times(2)).refreshFearGreed(MarketPeriod.NOON, EXPECTED_DATE);
    }

    @Test
    void returnsFailureToTheStockJobWhenAllAttemptsFail() {
        when(marketStatus.refreshFearGreed(MarketPeriod.CLOSE, EXPECTED_DATE))
                .thenThrow(new IllegalStateException("CNN unavailable"));

        StockJobResult result = step.run(context(Map.of("fearGreedPeriod", "CLOSE")));

        assertEquals("FAILED", result.details().get("status"));
        assertEquals(3, result.details().get("attempts"));
        assertTrue(result.detail().contains("No reading was saved after 3 attempts"));
        verify(marketStatus, times(3)).refreshFearGreed(MarketPeriod.CLOSE, EXPECTED_DATE);
    }

    @Test
    void stockJobsWithoutAPeriodSkipTheIndex() {
        assertNull(step.run(context(Map.of("timeName", "21:00"))));
        verifyNoInteractions(marketStatus);
    }

    private JobContext context(Map<String, Object> parameters) {
        JobExecution execution = new JobExecution();
        execution.setCreatedAt(ZonedDateTime.parse("2026-11-28T00:30:00Z"));
        return new JobContext(null, execution, parameters, JobTriggerType.SCHEDULED, null);
    }
}
