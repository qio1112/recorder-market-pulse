package com.yipeng.recorder.service;

import com.yipeng.recorder.model.FearGreedReading.MarketPeriod;
import com.yipeng.recorder.model.StockDailyHistory;
import com.yipeng.recorder.repository.FearGreedReadingRepository;
import com.yipeng.recorder.response.FearGreedIndexResponse;
import com.yipeng.recorder.response.MarketStatusResponse;
import com.yipeng.recorder.response.MarketStatusResponse.ClosePoint;
import com.yipeng.recorder.response.MarketStatusResponse.FearGreedPoint;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;

@Service
public class MarketStatusService {

    private static final String SPX = "^SPX";
    private static final String DOLLAR_INDEX = "DX-Y.NYB";
    private static final String VIX = "^VIX";
    private static final String TREASURY_YIELD = "^TNX";

    private final StockDailyHistoryService stockDailyHistoryService;
    private final MarketPulseApiService marketPulseApiService;
    private final FearGreedReadingRepository fearGreedReadingRepository;

    public MarketStatusService(StockDailyHistoryService stockDailyHistoryService,
                               MarketPulseApiService marketPulseApiService,
                               FearGreedReadingRepository fearGreedReadingRepository) {
        this.stockDailyHistoryService = stockDailyHistoryService;
        this.marketPulseApiService = marketPulseApiService;
        this.fearGreedReadingRepository = fearGreedReadingRepository;
    }

    public MarketStatusResponse getMarketStatus() {
        Map<String, List<StockDailyHistory>> stockHistory = stockDailyHistoryService.getHistoryBySymbols(
                List.of(SPX, DOLLAR_INDEX, VIX, TREASURY_YIELD));
        List<FearGreedPoint> fearGreed = fearGreedReadingRepository
                .findByMarketPeriodOrderByTradeDateAsc(MarketPeriod.CLOSE).stream()
                .map(row -> new FearGreedPoint(row.getTradeDate(), row.getScore()))
                .toList();
        return new MarketStatusResponse(
                closeSeries(stockHistory, SPX),
                fearGreed,
                closeSeries(stockHistory, DOLLAR_INDEX),
                closeSeries(stockHistory, VIX),
                closeSeries(stockHistory, TREASURY_YIELD)
        );
    }

    private List<ClosePoint> closeSeries(Map<String, List<StockDailyHistory>> stockHistory, String symbol) {
        return stockHistory.getOrDefault(symbol, List.of()).stream()
                .map(row -> new ClosePoint(row.getTradeDate(), row.getClose()))
                .toList();
    }

    public FearGreedPoint refreshFearGreedClose() {
        return saveReading(marketPulseApiService.getFearGreedIndex(), MarketPeriod.CLOSE);
    }

    public FearGreedPoint refreshFearGreed(MarketPeriod period, LocalDate expectedDate) {
        FearGreedIndexResponse reading = marketPulseApiService.getFearGreedIndex(true);
        if (!expectedDate.equals(reading.tradeDate())) {
            throw new IllegalStateException(
                    "CNN returned a Fear & Greed reading for %s, expected %s."
                            .formatted(reading.tradeDate(), expectedDate));
        }
        return saveReading(reading, period);
    }

    private FearGreedPoint saveReading(FearGreedIndexResponse reading, MarketPeriod period) {
        BigDecimal score = reading.score().setScale(8, RoundingMode.HALF_UP);
        fearGreedReadingRepository.upsert(reading.tradeDate(), period.name(), score);
        return new FearGreedPoint(reading.tradeDate(), score);
    }
}
