package com.yipeng.recorder.utils;

import java.math.BigDecimal;

public final class StockDataConstants {

    public static final String DAILY_HISTORY_UPDATE_LOCK = "stock-daily-history-update";
    public static final BigDecimal RECENT_PRICE_TOLERANCE_RATIO = new BigDecimal("0.001"); // 0.1%

    private StockDataConstants() {
    }
}
