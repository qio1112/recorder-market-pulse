package com.yipeng.recorder.job;

import com.yipeng.recorder.model.FearGreedReading.MarketPeriod;
import com.yipeng.recorder.response.MarketStatusResponse.FearGreedPoint;
import com.yipeng.recorder.service.CronService.StockJobResult;
import com.yipeng.recorder.service.MarketStatusService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

import java.math.RoundingMode;
import java.time.LocalDate;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.util.Map;

@Component
public class FearGreedStockJobStep {

    private static final Logger logger = LoggerFactory.getLogger(FearGreedStockJobStep.class);
    private static final ZoneId MARKET_ZONE = ZoneId.of(BuiltInJobDefinitions.DEFAULT_TIMEZONE);
    private static final int MAX_ATTEMPTS = 3;
    private static final long RETRY_DELAY_MS = 1000L;
    private static final String NAME = "CNN Fear & Greed Index";

    private final MarketStatusService marketStatusService;

    public FearGreedStockJobStep(MarketStatusService marketStatusService) {
        this.marketStatusService = marketStatusService;
    }

    public StockJobResult run(JobContext context) {
        Object configuredPeriod = context.parameters().get("fearGreedPeriod");
        if (configuredPeriod == null) {
            return null;
        }
        MarketPeriod period;
        try {
            period = MarketPeriod.valueOf(configuredPeriod.toString());
        } catch (IllegalArgumentException exc) {
            logger.warn("Invalid fearGreedPeriod for stock job: {}", configuredPeriod);
            return failed(configuredPeriod.toString(), 0, "Invalid market period. Use OPEN, NOON, or CLOSE.");
        }
        ZonedDateTime createdAt = context.execution().getCreatedAt();
        LocalDate tradeDate = createdAt.withZoneSameInstant(MARKET_ZONE).toLocalDate();

        for (int attempt = 1; attempt <= MAX_ATTEMPTS; attempt++) {
            if (attempt > 1) {
                try {
                    Thread.sleep(RETRY_DELAY_MS);
                } catch (InterruptedException exc) {
                    Thread.currentThread().interrupt();
                    return failed(period.name(), attempt - 1, "Refresh was interrupted.");
                }
            }
            try {
                FearGreedPoint reading = marketStatusService.refreshFearGreed(period, tradeDate);
                return new StockJobResult(NAME,
                        "Updated %s reading for %s to %s.".formatted(
                                period, reading.date(), reading.value().setScale(2, RoundingMode.HALF_UP).toPlainString()),
                        Map.of("status", "SUCCESS", "period", period.name(), "tradeDate", reading.date().toString(),
                                "value", reading.value(), "attempts", attempt));
            } catch (RuntimeException exc) {
                logger.warn("Fear & Greed capture for {} ({}) failed on attempt {}/{}",
                        tradeDate, period, attempt, MAX_ATTEMPTS, exc);
            }
        }
        return failed(period.name(), MAX_ATTEMPTS, "No reading was saved after %d attempts.".formatted(MAX_ATTEMPTS));
    }

    private StockJobResult failed(String period, int attempts, String message) {
        return new StockJobResult(NAME, "%s reading: %s".formatted(period, message),
                Map.of("status", "FAILED", "period", period, "attempts", attempts, "message", message));
    }
}
