package com.yipeng.recorder.service;

import com.yipeng.recorder.model.StockDailyHistory;
import com.yipeng.recorder.repository.StockDailyHistoryRepository;
import com.yipeng.recorder.utils.StockDataConstants;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.mockito.ArgumentCaptor;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.function.Function;
import java.util.stream.Collectors;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class StockDailyHistoryServiceTests {

    private static final LocalDate DAY_0 = LocalDate.of(2026, 10, 1);
    private static final LocalDate DAY_1 = LocalDate.of(2026, 10, 2);
    private static final LocalDate DAY_2 = LocalDate.of(2026, 10, 5);
    private static final LocalDate DAY_3 = LocalDate.of(2026, 10, 6);

    @Test
    void reportsPerSymbolUpdateActionsAndRowCounts() {
        StockDailyHistoryRepository repository = mock(StockDailyHistoryRepository.class);
        DatabaseLockService databaseLockService = mock(DatabaseLockService.class);
        StockDailyHistoryService service = new StockDailyHistoryService(repository, databaseLockService);
        when(repository.findAllSymbols()).thenReturn(List.of("APPEND", "REPLACE", "REWRITE", "SAME"));
        when(repository.countBySymbol(org.mockito.ArgumentMatchers.anyString())).thenReturn(2L);

        StockDailyHistory samePrevious = history("SAME", DAY_1, "99");
        StockDailyHistory sameLatest = history("SAME", DAY_2, "100");
        StockDailyHistory appendPrevious = history("APPEND", DAY_0, "98");
        StockDailyHistory appendLatest = history("APPEND", DAY_1, "99");
        StockDailyHistory replacePrevious = history("REPLACE", DAY_0, "98");
        StockDailyHistory replaceOldLatest = history("REPLACE", DAY_2, "100");
        StockDailyHistory rewriteEarlier = history("REWRITE", DAY_0, "89");
        StockDailyHistory rewritePrevious = history("REWRITE", DAY_1, "90");
        StockDailyHistory rewriteLatest = history("REWRITE", DAY_2, "91");

        when(repository.findTop3BySymbolOrderByTradeDateDesc("SAME"))
                .thenReturn(List.of(sameLatest, samePrevious));
        when(repository.findTop3BySymbolOrderByTradeDateDesc("APPEND"))
                .thenReturn(List.of(appendLatest, appendPrevious));
        when(repository.findTop3BySymbolOrderByTradeDateDesc("REPLACE"))
                .thenReturn(List.of(replaceOldLatest, replacePrevious));
        when(repository.findTop3BySymbolOrderByTradeDateDesc("REWRITE"))
                .thenReturn(List.of(rewriteLatest, rewritePrevious, rewriteEarlier));
        when(repository.countBySymbol("REWRITE")).thenReturn(3L);
        when(repository.deleteBySymbols(List.of("REWRITE"))).thenReturn(3);

        Map<String, List<StockDailyHistory>> apiHistory = Map.of(
                "SAME", List.of(samePrevious, sameLatest),
                "APPEND", List.of(
                        appendPrevious,
                        appendLatest,
                        history("APPEND", DAY_2, "100"),
                        history("APPEND", DAY_3, "101")
                ),
                "REPLACE", List.of(
                        replacePrevious,
                        history("REPLACE", DAY_1, "99"),
                        history("REPLACE", DAY_2, "101")
                ),
                "REWRITE", List.of(
                        history("REWRITE", DAY_0, "94"),
                        history("REWRITE", DAY_1, "95"),
                        history("REWRITE", DAY_2, "96")
                ),
                "NEW", List.of(history("NEW", DAY_1, "50"), history("NEW", DAY_2, "51"))
        );

        StockDailyHistoryService.StockDailyHistoryUpdateResult result =
                service.updateStockDailyHistoryDatabase(apiHistory);

        org.mockito.InOrder lockOrder = inOrder(databaseLockService, repository);
        lockOrder.verify(databaseLockService).acquireLock(StockDataConstants.DAILY_HISTORY_UPDATE_LOCK);
        lockOrder.verify(repository).findAllSymbols();

        Map<String, StockDailyHistoryService.SymbolUpdateDetail> bySymbol = result.symbols().stream()
                .collect(Collectors.toMap(StockDailyHistoryService.SymbolUpdateDetail::symbol, Function.identity()));
        assertEquals("NO_CHANGE", bySymbol.get("SAME").action());
        assertEquals("APPEND_LATEST", bySymbol.get("APPEND").action());
        assertEquals("REPLACE_LATEST", bySymbol.get("REPLACE").action());
        assertEquals("FULL_REWRITE", bySymbol.get("REWRITE").action());
        assertEquals("NEW_SYMBOL_FULL_INSERT", bySymbol.get("NEW").action());
        assertEquals(1, bySymbol.get("APPEND").rowsDeleted());
        assertEquals(3, bySymbol.get("APPEND").rowsAdded());
        assertEquals("MATCH", bySymbol.get("REPLACE").databasePreviousComparison());
        assertEquals(
                "O 100->101, H 100->101, L 100->101, C 100->101",
                bySymbol.get("REPLACE").databaseLatestValueDifference()
        );
        assertNull(bySymbol.get("REPLACE").databasePreviousValueDifference());
        assertEquals(3, bySymbol.get("REWRITE").rowsDeleted());
        assertEquals(3, bySymbol.get("REWRITE").rowsAdded());
        assertEquals(
                "O 90->95, H 90->95, L 90->95, C 90->95",
                bySymbol.get("REWRITE").databasePreviousValueDifference()
        );
        assertEquals(0, bySymbol.get("NEW").databaseRowCount());
        assertEquals(DAY_3, bySymbol.get("APPEND").apiLatestDate());
        assertEquals(5, result.deletedRows());
        assertEquals(9, result.addedRows());

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Collection<StockDailyHistory>> savedHistory = ArgumentCaptor.forClass(Collection.class);
        verify(repository).saveAll(savedHistory.capture());
        assertEquals(9, savedHistory.getValue().size());
        org.mockito.InOrder writeOrder = inOrder(repository);
        writeOrder.verify(repository).deleteAll(anyList());
        writeOrder.verify(repository).deleteBySymbols(anyList());
        writeOrder.verify(repository).flush();
        writeOrder.verify(repository).saveAll(anyList());
    }

    @Test
    void skipsSymbolWhenApiLatestDateIsOlderThanDatabase() {
        StockDailyHistoryRepository repository = mock(StockDailyHistoryRepository.class);
        StockDailyHistoryService service = createService(repository);
        when(repository.findAllSymbols()).thenReturn(List.of("STALE"));
        when(repository.findTop3BySymbolOrderByTradeDateDesc("STALE")).thenReturn(List.of(
                history("STALE", DAY_3, "103"),
                history("STALE", DAY_2, "102")
        ));
        when(repository.countBySymbol("STALE")).thenReturn(100L);

        StockDailyHistoryService.StockDailyHistoryUpdateResult result =
                service.updateStockDailyHistoryDatabase(Map.of(
                        "STALE", List.of(history("STALE", DAY_1, "101"), history("STALE", DAY_2, "102"))
                ));

        assertEquals("STALE_API_NO_CHANGE", result.symbols().get(0).action());
        assertEquals(DAY_3, result.symbols().get(0).databaseLatestDate());
        assertEquals(DAY_2, result.symbols().get(0).apiLatestDate());
        assertEquals(0, result.deletedRows());
        assertEquals(0, result.addedRows());
        verify(repository, never()).deleteAll(anyList());
        verify(repository, never()).deleteBySymbols(anyList());
        verify(repository, never()).saveAll(anyList());
    }

    @Test
    void skipsSymbolWhenApiOmitsDatabaseComparisonDate() {
        StockDailyHistoryRepository repository = mock(StockDailyHistoryRepository.class);
        StockDailyHistoryService service = createService(repository);
        when(repository.findAllSymbols()).thenReturn(List.of("INCOMPLETE"));
        when(repository.findTop3BySymbolOrderByTradeDateDesc("INCOMPLETE")).thenReturn(List.of(
                history("INCOMPLETE", DAY_2, "102"),
                history("INCOMPLETE", DAY_0, "100")
        ));
        when(repository.countBySymbol("INCOMPLETE")).thenReturn(100L);

        StockDailyHistoryService.StockDailyHistoryUpdateResult result =
                service.updateStockDailyHistoryDatabase(Map.of(
                        "INCOMPLETE", List.of(
                                history("INCOMPLETE", DAY_1, "101"),
                                history("INCOMPLETE", DAY_2, "102"),
                                history("INCOMPLETE", DAY_3, "103")
                        )
                ));

        assertEquals("INCOMPLETE_API_NO_CHANGE", result.symbols().get(0).action());
        assertEquals("DATE_NOT_RETURNED", result.symbols().get(0).databasePreviousComparison());
        assertEquals(0, result.deletedRows());
        assertEquals(0, result.addedRows());
        verify(repository, never()).deleteAll(anyList());
        verify(repository, never()).deleteBySymbols(anyList());
        verify(repository, never()).saveAll(anyList());
    }

    @Test
    void skipsWhenTheOlderComparisonDateIsMissingEvenIfBothNewerRowsMatch() {
        StockDailyHistoryRepository repository = mock(StockDailyHistoryRepository.class);
        StockDailyHistory earlier = history("SHORT", DAY_0, "98");
        StockDailyHistory previous = history("SHORT", DAY_1, "99");
        StockDailyHistory today = history("SHORT", DAY_2, "100");
        when(repository.findAllSymbols()).thenReturn(List.of("SHORT"));
        when(repository.findTop3BySymbolOrderByTradeDateDesc("SHORT")).thenReturn(List.of(today, previous, earlier));

        var result = createService(repository).updateStockDailyHistoryDatabase(Map.of("SHORT", List.of(
                previous, today, history("SHORT", DAY_3, "101")
        )));

        assertEquals("INCOMPLETE_API_NO_CHANGE", result.symbols().get(0).action());
        verify(repository, never()).deleteAll(anyList());
        verify(repository, never()).deleteBySymbols(anyList());
        verify(repository, never()).saveAll(anyList());
    }

    @Test
    void finalizesSingleSavedSessionAndAppendsMissedDaysInDateOrderOnce() {
        StockDailyHistoryRepository repository = mock(StockDailyHistoryRepository.class);
        StockDailyHistory saved = history("GAP", DAY_1, "95");
        StockDailyHistory corrected = history("GAP", DAY_1, "100");
        StockDailyHistory missed = history("GAP", DAY_2, "101");
        StockDailyHistory latest = history("GAP", DAY_3, "102");
        when(repository.findAllSymbols()).thenReturn(List.of("GAP"));
        when(repository.findTop3BySymbolOrderByTradeDateDesc("GAP")).thenReturn(List.of(saved));
        when(repository.countBySymbol("GAP")).thenReturn(1L);

        var result = createService(repository).updateStockDailyHistoryDatabase(Map.of("GAP", List.of(
                latest, history("GAP", DAY_1, "98"), missed, corrected
        )));

        assertEquals("REFRESH_RECENT", result.symbols().get(0).action());
        assertEquals(3, result.symbols().get(0).apiRowCount());
        verify(repository).deleteAll(List.of(saved));
        verify(repository).saveAll(List.of(corrected, missed, latest));
        verify(repository, never()).deleteBySymbols(anyList());
    }

    @Test
    void eveningRunReplacesIntradayBarAndAnIdenticalRerunDoesNotWriteAgain() {
        StockDailyHistoryRepository repository = mock(StockDailyHistoryRepository.class);
        StockDailyHistoryService service = createService(repository);
        StockDailyHistory earlier = history("REPLACE", DAY_0, "98");
        StockDailyHistory previous = history("REPLACE", DAY_1, "99");
        StockDailyHistory intraday = history("REPLACE", DAY_2, "100", "101", "99", "100", 12000L);
        StockDailyHistory evening = history("REPLACE", DAY_2, "100", "104", "98", "103", 35000L);
        when(repository.findAllSymbols()).thenReturn(List.of("REPLACE"));
        when(repository.findTop3BySymbolOrderByTradeDateDesc("REPLACE"))
                .thenReturn(List.of(intraday, previous, earlier))
                .thenReturn(List.of(evening, previous, earlier));
        when(repository.countBySymbol("REPLACE")).thenReturn(3L);
        var api = Map.of("REPLACE", List.of(earlier, previous, evening));

        var result = service.updateStockDailyHistoryDatabase(api);
        var repeat = service.updateStockDailyHistoryDatabase(api);

        assertEquals("REPLACE_LATEST", result.symbols().get(0).action());
        assertEquals(1, result.deletedRows());
        assertEquals(1, result.addedRows());
        assertEquals("NO_CHANGE", repeat.symbols().get(0).action());
        assertEquals(0, repeat.deletedRows());
        assertEquals(0, repeat.addedRows());
        org.mockito.InOrder writeOrder = inOrder(repository);
        writeOrder.verify(repository).deleteAll(List.of(intraday));
        writeOrder.verify(repository).flush();
        writeOrder.verify(repository).saveAll(List.of(evening));
        verify(repository, never()).deleteBySymbols(anyList());
    }

    @Test
    void refreshesRowsWhenOlderPriceDifferenceIsExactlyPointOnePercent() {
        StockDailyHistoryRepository repository = mock(StockDailyHistoryRepository.class);
        StockDailyHistoryService service = createService(repository);
        StockDailyHistory previous = history("TOLERANT", DAY_1, "100");
        StockDailyHistory latest = history("TOLERANT", DAY_2, "200");
        when(repository.findAllSymbols()).thenReturn(List.of("TOLERANT"));
        when(repository.findTop3BySymbolOrderByTradeDateDesc("TOLERANT"))
                .thenReturn(List.of(latest, previous));
        when(repository.countBySymbol("TOLERANT")).thenReturn(100L);

        StockDailyHistoryService.StockDailyHistoryUpdateResult result =
                service.updateStockDailyHistoryDatabase(Map.of(
                        "TOLERANT",
                        List.of(
                                history("TOLERANT", DAY_1, "100.1", 150L),
                                history("TOLERANT", DAY_2, "205", 150L),
                                history("TOLERANT", DAY_3, "203")
                        )
                ));

        assertEquals("REFRESH_RECENT", result.symbols().get(0).action());
        assertEquals(2, result.deletedRows());
        assertEquals(3, result.addedRows());
        verify(repository).deleteAll(anyList());
        verify(repository).flush();
        verify(repository).saveAll(anyList());
        verify(repository, never()).deleteBySymbols(anyList());
    }

    @Test
    void performsFullRewriteWhenOneOlderPriceMovesJustOverPointOnePercent() {
        StockDailyHistoryRepository repository = mock(StockDailyHistoryRepository.class);
        StockDailyHistoryService service = createService(repository);
        StockDailyHistory previous = history("LARGE", DAY_1, "100", "101", "99", "100", 100L);
        StockDailyHistory latest = history("LARGE", DAY_2, "100");
        when(repository.findAllSymbols()).thenReturn(List.of("LARGE"));
        when(repository.findTop3BySymbolOrderByTradeDateDesc("LARGE"))
                .thenReturn(List.of(latest, previous));
        when(repository.countBySymbol("LARGE")).thenReturn(100L);
        when(repository.deleteBySymbols(List.of("LARGE"))).thenReturn(100);

        StockDailyHistoryService.StockDailyHistoryUpdateResult result =
                service.updateStockDailyHistoryDatabase(Map.of(
                        "LARGE",
                        List.of(
                                history("LARGE", DAY_1, "100", "101", "99", "100.1001", 100L),
                                latest,
                                history("LARGE", DAY_3, "102")
                        )
                ));

        assertEquals("FULL_REWRITE", result.symbols().get(0).action());
        assertEquals(100, result.deletedRows());
        verify(repository).deleteBySymbols(List.of("LARGE"));
        verify(repository, never()).deleteAll(anyList());
    }

    @ParameterizedTest
    @CsvSource({
            "AMD, 410.95, 426.25, 403.6879, 412.3485, 23622400, 410.59, 403.69, 415.79, 23890700",
            "AVGO, 351.97, 359.22, 345.0643, 347.6607, 31255350, 352.44, 349.71, 349.95, 32860700"
    })
    void correctsProvisionalSessionOnNextTradingDayOrRepeatRun(
            String symbol, String open, String high, String low, String close, long volume,
            String finalOpen, String finalLow, String finalClose, long finalVolume
    ) {
        StockDailyHistory older = history(symbol, DAY_0, "400");
        StockDailyHistory provisional = history(symbol, DAY_1, open, high, low, close, volume);
        StockDailyHistory finalized = history(symbol, DAY_1, finalOpen, high, finalLow, finalClose, finalVolume);
        StockDailyHistory today = history(symbol, DAY_2, finalClose);
        Map<String, List<StockDailyHistory>> api = Map.of(symbol, List.of(older, finalized, today));

        // First run after the weekend. Friday's correction and Monday's new row are both written.
        StockDailyHistoryRepository firstRun = mock(StockDailyHistoryRepository.class);
        when(firstRun.findAllSymbols()).thenReturn(List.of(symbol));
        when(firstRun.countBySymbol(symbol)).thenReturn(2L);
        when(firstRun.findTop3BySymbolOrderByTradeDateDesc(symbol)).thenReturn(List.of(provisional, older));
        var first = createService(firstRun).updateStockDailyHistoryDatabase(api);
        assertEquals("REFRESH_RECENT", first.symbols().get(0).action());
        assertNull(first.symbols().get(0).fullRewriteReason());
        assertEquals(1, first.deletedRows());
        assertEquals(2, first.addedRows());
        verify(firstRun).deleteAll(List.of(provisional));
        verify(firstRun).saveAll(List.of(finalized, today));
        verify(firstRun, never()).deleteBySymbols(anyList());

        // If Friday's correction only arrives on the second run, Monday already exists.
        StockDailyHistoryRepository repeatRun = mock(StockDailyHistoryRepository.class);
        when(repeatRun.findAllSymbols()).thenReturn(List.of(symbol));
        when(repeatRun.countBySymbol(symbol)).thenReturn(3L);
        when(repeatRun.findTop3BySymbolOrderByTradeDateDesc(symbol)).thenReturn(List.of(today, provisional, older));
        var repeat = createService(repeatRun).updateStockDailyHistoryDatabase(api);
        assertEquals("REFRESH_RECENT", repeat.symbols().get(0).action());
        assertEquals(1, repeat.deletedRows());
        assertEquals(1, repeat.addedRows());
        verify(repeatRun).deleteAll(List.of(provisional));
        verify(repeatRun).saveAll(List.of(finalized));
        verify(repeatRun, never()).deleteBySymbols(anyList());
    }

    @Test
    void detectsDividendOnEarlierSessionEvenWhenBothLatestSessionsMatch() {
        StockDailyHistoryRepository repository = mock(StockDailyHistoryRepository.class);
        StockDailyHistory earlier = history("TLT", DAY_0, "82.37", "82.81", "82.17", "82.24", 48998300L);
        StockDailyHistory adjusted = history("TLT", DAY_0, "82.0416", "82.4798", "81.8424", "81.9121", 48998300L);
        StockDailyHistory previous = history("TLT", DAY_1, "81.4938", "81.6133", "80.9061", "80.946", 37456600L);
        StockDailyHistory today = history("TLT", DAY_2, "81.03");
        when(repository.findAllSymbols()).thenReturn(List.of("TLT"));
        when(repository.findTop3BySymbolOrderByTradeDateDesc("TLT")).thenReturn(List.of(today, previous, earlier));
        when(repository.countBySymbol("TLT")).thenReturn(3L);
        when(repository.deleteBySymbols(List.of("TLT"))).thenReturn(3);

        var result = createService(repository).updateStockDailyHistoryDatabase(
                Map.of("TLT", List.of(adjusted, previous, today))
        );

        assertEquals("FULL_REWRITE", result.symbols().get(0).action());
        assertEquals(
                DAY_0 + " · O 82.37->82.0416, H 82.81->82.4798, L 82.17->81.8424, C 82.24->81.9121",
                result.symbols().get(0).fullRewriteReason()
        );
        assertEquals(3, result.deletedRows());
        verify(repository).deleteBySymbols(List.of("TLT"));
        verify(repository, never()).deleteAll(anyList());
        verify(repository).saveAll(List.of(adjusted, previous, today));
    }

    @Test
    void olderVolumeOnlyCorrectionKeepsHistoryAndReplacesOnlyTheChangedRow() {
        StockDailyHistoryRepository repository = mock(StockDailyHistoryRepository.class);
        StockDailyHistory earlier = history("VOLUME", DAY_0, "100", 100L);
        StockDailyHistory revised = history("VOLUME", DAY_0, "100", 200L);
        StockDailyHistory previous = history("VOLUME", DAY_1, "101");
        StockDailyHistory today = history("VOLUME", DAY_2, "102");
        when(repository.findAllSymbols()).thenReturn(List.of("VOLUME"));
        when(repository.findTop3BySymbolOrderByTradeDateDesc("VOLUME")).thenReturn(List.of(today, previous, earlier));

        var result = createService(repository).updateStockDailyHistoryDatabase(
                Map.of("VOLUME", List.of(revised, previous, today))
        );

        assertEquals("REFRESH_RECENT", result.symbols().get(0).action());
        verify(repository).deleteAll(List.of(earlier));
        verify(repository).saveAll(List.of(revised));
        verify(repository, never()).deleteBySymbols(anyList());
    }

    private StockDailyHistory history(String symbol, LocalDate date, String close) {
        return history(symbol, date, close, 100L);
    }

    private StockDailyHistoryService createService(StockDailyHistoryRepository repository) {
        return new StockDailyHistoryService(repository, mock(DatabaseLockService.class));
    }

    private StockDailyHistory history(String symbol, LocalDate date, String close, Long volume) {
        return history(symbol, date, close, close, close, close, volume);
    }

    private StockDailyHistory history(
            String symbol,
            LocalDate date,
            String open,
            String high,
            String low,
            String close,
            Long volume
    ) {
        return new StockDailyHistory(
                symbol,
                date,
                new BigDecimal(high),
                new BigDecimal(low),
                new BigDecimal(open),
                new BigDecimal(close),
                volume
        );
    }
}
