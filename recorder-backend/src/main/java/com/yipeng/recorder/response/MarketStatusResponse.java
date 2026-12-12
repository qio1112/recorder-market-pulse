package com.yipeng.recorder.response;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.List;

public record MarketStatusResponse(
        List<ClosePoint> spx,
        List<FearGreedPoint> fearGreed,
        List<ClosePoint> dollarIndex,
        List<ClosePoint> vix,
        List<ClosePoint> treasuryYield
) {

    public record ClosePoint(LocalDate date, BigDecimal close) {
    }

    public record FearGreedPoint(LocalDate date, BigDecimal value) {
    }
}
