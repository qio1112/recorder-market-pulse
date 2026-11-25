package com.yipeng.recorder.service;

import com.yipeng.recorder.model.StockDailyHistory;
import com.yipeng.recorder.repository.StockDailyHistoryRepository;
import com.yipeng.recorder.utils.StockDataConstants;
import org.junit.jupiter.api.Test;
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
        StockDailyHistory rewritePrevious = history("REWRITE", DAY_1, "90");
        StockDailyHistory rewriteLatest = history("REWRITE", DAY_2, "91");

        when(repository.findTop2BySymbolOrderByTradeDateDesc("SAME"))
                .thenReturn(List.of(sameLatest, samePrevious));
        when(repository.findTop2BySymbolOrderByTradeDateDesc("APPEND"))
                .thenReturn(List.of(appendLatest, appendPrevious));
        when(repository.findTop2BySymbolOrderByTradeDateDesc("REPLACE"))
                .thenReturn(List.of(replaceOldLatest, replacePrevious));
        when(repository.findTop2BySymbolOrderByTradeDateDesc("REWRITE"))
                .thenReturn(List.of(rewriteLatest, rewritePrevious));
        when(repository.deleteBySymbols(anyList())).thenReturn(2);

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
                "REWRITE", List.of(history("REWRITE", DAY_1, "95"), history("REWRITE", DAY_2, "96")),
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
        assertEquals(2, bySymbol.get("APPEND").rowsAdded());
        assertEquals("MATCH", bySymbol.get("REPLACE").databasePreviousComparison());
        assertEquals(
                "O 100->101, H 100->101, L 100->101, C 100->101",
                bySymbol.get("REPLACE").databaseLatestValueDifference()
        );
        assertNull(bySymbol.get("REPLACE").databasePreviousValueDifference());
        assertEquals(2, bySymbol.get("REWRITE").rowsDeleted());
        assertEquals(2, bySymbol.get("REWRITE").rowsAdded());
        assertEquals(
                "O 90->95, H 90->95, L 90->95, C 90->95",
                bySymbol.get("REWRITE").databasePreviousValueDifference()
        );
        assertEquals(0, bySymbol.get("NEW").databaseRowCount());
        assertEquals(DAY_3, bySymbol.get("APPEND").apiLatestDate());
        assertEquals(3, result.deletedRows());
        assertEquals(7, result.addedRows());

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Collection<StockDailyHistory>> savedHistory = ArgumentCaptor.forClass(Collection.class);
        verify(repository).saveAll(savedHistory.capture());
        assertEquals(7, savedHistory.getValue().size());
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
        when(repository.findTop2BySymbolOrderByTradeDateDesc("STALE")).thenReturn(List.of(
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
        when(repository.findTop2BySymbolOrderByTradeDateDesc("INCOMPLETE")).thenReturn(List.of(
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
    void flushesReplacementDeleteBeforeInsertingSameSymbolAndDate() {
        StockDailyHistoryRepository repository = mock(StockDailyHistoryRepository.class);
        StockDailyHistoryService service = createService(repository);
        StockDailyHistory previous = history("REPLACE", DAY_1, "99");
        StockDailyHistory existingLatest = history("REPLACE", DAY_2, "100");
        when(repository.findAllSymbols()).thenReturn(List.of("REPLACE"));
        when(repository.findTop2BySymbolOrderByTradeDateDesc("REPLACE"))
                .thenReturn(List.of(existingLatest, previous));
        when(repository.countBySymbol("REPLACE")).thenReturn(2L);

        StockDailyHistoryService.StockDailyHistoryUpdateResult result =
                service.updateStockDailyHistoryDatabase(Map.of(
                        "REPLACE",
                        List.of(previous, history("REPLACE", DAY_2, "101"))
                ));

        assertEquals("REPLACE_LATEST", result.symbols().get(0).action());
        org.mockito.InOrder writeOrder = inOrder(repository);
        writeOrder.verify(repository).deleteAll(anyList());
        writeOrder.verify(repository).flush();
        writeOrder.verify(repository).saveAll(anyList());
        verify(repository, never()).deleteBySymbols(anyList());
    }

    @Test
    void refreshesRecentRowsInsteadOfFullRewriteWhenPriceDifferencesAreWithinPointTwoPercent() {
        StockDailyHistoryRepository repository = mock(StockDailyHistoryRepository.class);
        StockDailyHistoryService service = createService(repository);
        StockDailyHistory previous = history("TOLERANT", DAY_1, "100");
        StockDailyHistory latest = history("TOLERANT", DAY_2, "200");
        when(repository.findAllSymbols()).thenReturn(List.of("TOLERANT"));
        when(repository.findTop2BySymbolOrderByTradeDateDesc("TOLERANT"))
                .thenReturn(List.of(latest, previous));
        when(repository.countBySymbol("TOLERANT")).thenReturn(100L);

        StockDailyHistoryService.StockDailyHistoryUpdateResult result =
                service.updateStockDailyHistoryDatabase(Map.of(
                        "TOLERANT",
                        List.of(
                                history("TOLERANT", DAY_1, "100.2", 150L),
                                history("TOLERANT", DAY_2, "200.4", 150L),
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
    void performsFullRewriteWhenAnyRecentPriceDifferenceExceedsPointTwoPercent() {
        StockDailyHistoryRepository repository = mock(StockDailyHistoryRepository.class);
        StockDailyHistoryService service = createService(repository);
        StockDailyHistory previous = history("LARGE", DAY_1, "99");
        StockDailyHistory latest = history("LARGE", DAY_2, "100");
        when(repository.findAllSymbols()).thenReturn(List.of("LARGE"));
        when(repository.findTop2BySymbolOrderByTradeDateDesc("LARGE"))
                .thenReturn(List.of(latest, previous));
        when(repository.countBySymbol("LARGE")).thenReturn(100L);
        when(repository.deleteBySymbols(List.of("LARGE"))).thenReturn(100);

        StockDailyHistoryService.StockDailyHistoryUpdateResult result =
                service.updateStockDailyHistoryDatabase(Map.of(
                        "LARGE",
                        List.of(
                                previous,
                                history("LARGE", DAY_2, "100.1", "100.1", "100.1", "100.21", 100L),
                                history("LARGE", DAY_3, "102")
                        )
                ));

        assertEquals("FULL_REWRITE", result.symbols().get(0).action());
        assertEquals(100, result.deletedRows());
        verify(repository).deleteBySymbols(List.of("LARGE"));
        verify(repository, never()).deleteAll(anyList());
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
