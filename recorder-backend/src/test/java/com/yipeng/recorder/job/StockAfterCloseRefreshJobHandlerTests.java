package com.yipeng.recorder.job;

import com.yipeng.recorder.service.CronService;
import com.yipeng.recorder.service.StockDailyHistoryService;
import org.junit.jupiter.api.Test;

import java.time.LocalDate;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class StockAfterCloseRefreshJobHandlerTests {

    @Test
    void includesDailyHistoryPerSymbolDetailsInJobResult() {
        CronService cronService = mock(CronService.class);
        StockDailyHistoryService.SymbolUpdateDetail symbolDetail =
                new StockDailyHistoryService.SymbolUpdateDetail(
                        "AAPL",
                        "APPEND_LATEST",
                        LocalDate.of(2026, 10, 2),
                        LocalDate.of(2026, 10, 5),
                        LocalDate.of(2026, 10, 1),
                        LocalDate.of(2026, 10, 2),
                        100,
                        101,
                        0,
                        1,
                        "MATCH",
                        "MATCH",
                        null,
                        null,
                        null
                );
        Map<String, Object> dailyHistoryDetails = Map.of(
                "deletedRows", 0L,
                "addedRows", 1,
                "symbols", List.of(symbolDetail)
        );
        when(cronService.updateStockOptionDataJob("16:30", null))
                .thenReturn(new CronService.StockJobResult("Update stock option data", "done"));
        when(cronService.updateStockDailyHistory("16:30", null))
                .thenReturn(new CronService.StockJobResult(
                        "Update stock daily history",
                        "Updated 1 symbol.",
                        dailyHistoryDetails
                ));
        JobContext context = new JobContext(null, null, Map.of("timeName", "16:30"), null, null);

        JobResult result = new StockAfterCloseRefreshJobHandler(
                cronService, mock(FearGreedStockJobStep.class)
        ).run(context);

        assertEquals("Stock after-close refresh completed. Updated 1 symbol.", result.summary());
        assertSame(dailyHistoryDetails, result.details().get("dailyHistory"));
        assertEquals("Updated 1 symbol.", result.details().get("dailyHistoryDetail"));
    }
}
