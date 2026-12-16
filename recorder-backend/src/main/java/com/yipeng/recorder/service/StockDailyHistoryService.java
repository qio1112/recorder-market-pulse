package com.yipeng.recorder.service;

import com.yipeng.recorder.model.StockDailyHistory;
import com.yipeng.recorder.repository.StockDailyHistoryRepository;
import com.yipeng.recorder.utils.StockDataConstants;
import jakarta.transaction.Transactional;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.NavigableMap;
import java.util.Objects;
import java.util.Set;
import java.util.TreeMap;
import java.util.stream.Collectors;

@Service
public class StockDailyHistoryService {

    private static final Logger logger = LoggerFactory.getLogger(StockDailyHistoryService.class);
    private static final String NO_CHANGE = "NO_CHANGE";
    private static final String STALE_API_NO_CHANGE = "STALE_API_NO_CHANGE";
    private static final String INCOMPLETE_API_NO_CHANGE = "INCOMPLETE_API_NO_CHANGE";
    private static final String EMPTY_API_NO_CHANGE = "EMPTY_API_NO_CHANGE";
    private static final String APPEND_LATEST = "APPEND_LATEST";
    private static final String REPLACE_LATEST = "REPLACE_LATEST";
    private static final String REFRESH_RECENT = "REFRESH_RECENT";
    private static final String FULL_REWRITE = "FULL_REWRITE";
    private static final String NEW_SYMBOL_FULL_INSERT = "NEW_SYMBOL_FULL_INSERT";
    private final StockDailyHistoryRepository stockDailyHistoryRepository;
    private final DatabaseLockService databaseLockService;

    @Autowired
    public StockDailyHistoryService(
            StockDailyHistoryRepository stockDailyHistoryRepository,
            DatabaseLockService databaseLockService
    ) {
        this.stockDailyHistoryRepository = stockDailyHistoryRepository;
        this.databaseLockService = databaseLockService;
    }

    public List<String> getExistingSymbols() {
        return this.stockDailyHistoryRepository.findAllSymbols();
    }

    public StockDailyHistory getLatestExistingRecordBySymbol(String symbol) {
        return this.stockDailyHistoryRepository.findTopBySymbolOrderByTradeDateDesc(symbol);
    }

    public List<StockDailyHistory> getLatestTwoDaysRecordBySymbol(String symbol) {
        return this.stockDailyHistoryRepository.findTop2BySymbolOrderByTradeDateDesc(symbol);
    }

    public LocalDate getEarliestDateBySymbol(String symbol) {
        return this.stockDailyHistoryRepository.findEarliestDate(symbol);
    }

    public LocalDate getLatestDateBySymbol(String symbol) {
        return this.stockDailyHistoryRepository.findLatestDate(symbol);
    }

    public List<StockDailyHistory> getHistoryBySymbol(String symbol) {
        return this.stockDailyHistoryRepository.findBySymbolOrderByTradeDateAsc(symbol);
    }

    public List<StockDailyHistory> getHistoryBySymbolsOnDate(List<String> symbols, LocalDate date) {
        return this.stockDailyHistoryRepository.findBySymbolInAndTradeDate(symbols, date);
    }

    public Map<String, List<StockDailyHistory>> getHistoryBySymbols(List<String> symbols) {
        List<StockDailyHistory> stockHistory = this.stockDailyHistoryRepository.findBySymbolInOrderBySymbolAscTradeDateAsc(symbols);
        return stockHistory.stream().collect(Collectors.groupingBy(StockDailyHistory::getSymbol));
    }

    public Map<String, List<StockDailyHistory>> getHistoryBySymbolsAndDateRange(List<String> symbols, LocalDate start, LocalDate end) {
        List<StockDailyHistory> stockHistory = this.stockDailyHistoryRepository.findBySymbolInAndTradeDateBetweenOrderBySymbolAscTradeDateAsc(symbols, start, end);
        return stockHistory.stream().collect(Collectors.groupingBy(StockDailyHistory::getSymbol));
    }

    public Map<String, List<StockDailyHistory>> getHistoryBySymbolsAfterDate(List<String> symbols, LocalDate start) {
        List<StockDailyHistory> stockHistory = this.stockDailyHistoryRepository.findBySymbolInAndTradeDateGreaterThanEqualOrderBySymbolAscTradeDateAsc(symbols, start);
        return stockHistory.stream().collect(Collectors.groupingBy(StockDailyHistory::getSymbol));
    }

    @Transactional
    public long deleteBySymbolOnDate(String symbol, LocalDate date) {
        return this.stockDailyHistoryRepository.deleteBySymbolAndTradeDate(symbol, date);
    }

    @Transactional
    public void deleteBySymbol(String symbol) {
        this.stockDailyHistoryRepository.deleteBySymbol(symbol);
    }

    @Transactional
    public long deleteBySymbols(List<String> symbols) {
        return this.stockDailyHistoryRepository.deleteBySymbols(symbols);
    }

    @Transactional
    public StockDailyHistoryUpdateResult updateStockDailyHistoryDatabase(
            Map<String, List<StockDailyHistory>> stockHistoryBySymbolFromApi
    ) {
        databaseLockService.acquireLock(StockDataConstants.DAILY_HISTORY_UPDATE_LOCK);
        List<StockDailyHistory> stockHistoryToAdd = new ArrayList<>();
        List<StockDailyHistory> stockHistoryToBeDeletedFromDB = new ArrayList<>();
        List<String> symbolsNeedFullRewrite = new ArrayList<>();
        List<SymbolUpdateDetail> symbolUpdates = new ArrayList<>();

        Set<String> existingSymbols = new HashSet<>(stockDailyHistoryRepository.findAllSymbols());
        for (String symbol : stockHistoryBySymbolFromApi.keySet().stream().sorted().toList()) {
            NavigableMap<LocalDate, StockDailyHistory> apiHistory =
                    normalizeApiHistory(symbol, stockHistoryBySymbolFromApi.get(symbol));
            boolean existing = existingSymbols.contains(symbol);
            List<StockDailyHistory> databaseHistory = existing && !apiHistory.isEmpty()
                    ? stockDailyHistoryRepository.findTop3BySymbolOrderByTradeDateDesc(symbol)
                    : List.of();
            HistoryUpdate update = planUpdate(databaseHistory, apiHistory);
            if (FULL_REWRITE.equals(update.action())) {
                symbolsNeedFullRewrite.add(symbol);
            }
            stockHistoryToBeDeletedFromDB.addAll(update.rowsToReplace());
            stockHistoryToAdd.addAll(update.rowsToSave());
            long databaseRowCount = existing ? stockDailyHistoryRepository.countBySymbol(symbol) : 0;
            SymbolUpdateDetail detail = buildSymbolUpdateDetail(
                    symbol, update, databaseHistory, apiHistory, databaseRowCount
            );
            symbolUpdates.add(detail);
            logSymbolUpdate(detail);
        }

        long numDeletedRecords = stockHistoryToBeDeletedFromDB.size();
        if (!stockHistoryToBeDeletedFromDB.isEmpty()) {
            this.stockDailyHistoryRepository.deleteAll(stockHistoryToBeDeletedFromDB);
        }
        long numDeletedBySymbols = symbolsNeedFullRewrite.isEmpty()
                ? 0
                : this.stockDailyHistoryRepository.deleteBySymbols(symbolsNeedFullRewrite);
        numDeletedRecords += numDeletedBySymbols;
        if (numDeletedRecords > 0) {
            // Hibernate can execute inserts before queued entity deletes during a flush. Persist the
            // delete phase first so replacement rows cannot violate the symbol/date unique key.
            this.stockDailyHistoryRepository.flush();
        }
        if (!stockHistoryToAdd.isEmpty()) {
            this.stockDailyHistoryRepository.saveAll(stockHistoryToAdd);
        }
        logger.info(
                "Stock daily history update completed: symbols={}, rowsDeleted={}, rowsAdded={}, fullRewriteRowsDeleted={}",
                symbolUpdates.size(),
                numDeletedRecords,
                stockHistoryToAdd.size(),
                numDeletedBySymbols
        );
        return new StockDailyHistoryUpdateResult(numDeletedRecords, stockHistoryToAdd.size(), symbolUpdates);
    }

    private record HistoryUpdate(
            String action,
            List<StockDailyHistory> rowsToReplace,
            List<StockDailyHistory> rowsToSave,
            String fullRewriteReason
    ) {
        HistoryUpdate(String action, List<StockDailyHistory> rowsToReplace, List<StockDailyHistory> rowsToSave) {
            this(action, rowsToReplace, rowsToSave, null);
        }

        static HistoryUpdate skip(String action) {
            return new HistoryUpdate(action, List.of(), List.of());
        }
    }

    private HistoryUpdate planUpdate(
            List<StockDailyHistory> databaseHistory,
            NavigableMap<LocalDate, StockDailyHistory> apiHistory
    ) {
        if (apiHistory.isEmpty()) {
            return HistoryUpdate.skip(EMPTY_API_NO_CHANGE);
        }
        if (databaseHistory.isEmpty()) {
            return new HistoryUpdate(NEW_SYMBOL_FULL_INSERT, List.of(), List.copyOf(apiHistory.values()));
        }

        LocalDate latestSaved = databaseHistory.get(0).getTradeDate();
        if (apiHistory.lastKey().isBefore(latestSaved)) {
            return HistoryUpdate.skip(STALE_API_NO_CHANGE);
        }
        if (databaseHistory.stream().anyMatch(row -> !apiHistory.containsKey(row.getTradeDate()))) {
            return HistoryUpdate.skip(INCOMPLETE_API_NO_CHANGE);
        }

        // The evening run can correct an intraday snapshot. On a repeat run the
        // previous session is one row further back than on the first run of the day.
        boolean advancing = apiHistory.lastKey().isAfter(latestSaved);
        LocalDate previousSession = advancing || databaseHistory.size() == 1
                ? latestSaved
                : databaseHistory.get(1).getTradeDate();
        List<StockDailyHistory> replacements = new ArrayList<>();
        List<StockDailyHistory> rowsToSave = new ArrayList<>();
        boolean corrected = false;
        for (StockDailyHistory saved : databaseHistory) {
            LocalDate date = saved.getTradeDate();
            StockDailyHistory incoming = apiHistory.get(date);
            boolean changed = !saved.equalsByValue(incoming);
            if (changed && date.isBefore(previousSession) && !pricesWithinRecentTolerance(saved, incoming)) {
                String reason = date + " · " + describeValueDifference(saved, apiHistory);
                return new HistoryUpdate(FULL_REWRITE, List.of(), List.copyOf(apiHistory.values()), reason);
            }
            if (changed || (advancing && date.equals(latestSaved))) {
                corrected |= changed;
                replacements.add(saved);
                rowsToSave.add(incoming);
            }
        }

        // Database comparisons run newest first. Persist the replacements and new bars in date order.
        Collections.reverse(rowsToSave);
        rowsToSave.addAll(apiHistory.tailMap(latestSaved, false).values());
        if (advancing) {
            return new HistoryUpdate(corrected ? REFRESH_RECENT : APPEND_LATEST, replacements, rowsToSave);
        }
        if (replacements.isEmpty()) {
            return HistoryUpdate.skip(NO_CHANGE);
        }
        boolean latestOnly = replacements.size() == 1 && replacements.get(0).getTradeDate().equals(latestSaved);
        return new HistoryUpdate(latestOnly ? REPLACE_LATEST : REFRESH_RECENT, replacements, rowsToSave);
    }

    private boolean pricesWithinRecentTolerance(
            StockDailyHistory databaseHistory,
            StockDailyHistory apiHistory
    ) {
        return databaseHistory != null
                && apiHistory != null
                && priceWithinRecentTolerance(databaseHistory.getOpen(), apiHistory.getOpen())
                && priceWithinRecentTolerance(databaseHistory.getHigh(), apiHistory.getHigh())
                && priceWithinRecentTolerance(databaseHistory.getLow(), apiHistory.getLow())
                && priceWithinRecentTolerance(databaseHistory.getClose(), apiHistory.getClose());
    }

    private boolean priceWithinRecentTolerance(BigDecimal databaseValue, BigDecimal apiValue) {
        if (databaseValue == null || apiValue == null) {
            return databaseValue == null && apiValue == null;
        }
        if (databaseValue.compareTo(apiValue) == 0) {
            return true;
        }
        if (databaseValue.signum() == 0) {
            return false;
        }
        BigDecimal allowedDifference = databaseValue.abs()
                .multiply(StockDataConstants.RECENT_PRICE_TOLERANCE_RATIO);
        return databaseValue.subtract(apiValue).abs().compareTo(allowedDifference) <= 0;
    }

    private NavigableMap<LocalDate, StockDailyHistory> normalizeApiHistory(
            String symbol, List<StockDailyHistory> history
    ) {
        NavigableMap<LocalDate, StockDailyHistory> byDate = new TreeMap<>();
        if (history != null) {
            history.stream()
                    .filter(item -> item != null && item.getTradeDate() != null)
                    .forEach(item -> byDate.put(item.getTradeDate(), item));
            if (byDate.size() != history.size()) {
                logger.warn(
                        "Normalized stock daily history for symbol={}: inputRows={}, usableUniqueDateRows={}",
                        symbol, history.size(), byDate.size()
                );
            }
        }
        return byDate;
    }

    private SymbolUpdateDetail buildSymbolUpdateDetail(
            String symbol,
            HistoryUpdate update,
            List<StockDailyHistory> latestHistoryFromDB,
            NavigableMap<LocalDate, StockDailyHistory> apiHistory,
            long databaseRowCount
    ) {
        StockDailyHistory latestFromDB = latestHistoryFromDB.isEmpty() ? null : latestHistoryFromDB.get(0);
        StockDailyHistory previousFromDB = latestHistoryFromDB.size() > 1 ? latestHistoryFromDB.get(1) : null;
        LocalDate latestApiDate = apiHistory.isEmpty() ? null : apiHistory.lastKey();
        return new SymbolUpdateDetail(
                symbol,
                update.action(),
                tradeDate(latestFromDB),
                latestApiDate,
                tradeDate(previousFromDB),
                latestApiDate == null ? null : apiHistory.lowerKey(latestApiDate),
                databaseRowCount,
                apiHistory.size(),
                FULL_REWRITE.equals(update.action()) ? databaseRowCount : update.rowsToReplace().size(),
                update.rowsToSave().size(),
                compareDatabaseDate(latestFromDB, apiHistory),
                compareDatabaseDate(previousFromDB, apiHistory),
                describeValueDifference(latestFromDB, apiHistory),
                describeValueDifference(previousFromDB, apiHistory),
                update.fullRewriteReason()
        );
    }

    private String compareDatabaseDate(
            StockDailyHistory databaseHistory,
            Map<LocalDate, StockDailyHistory> apiHistoryByDate
    ) {
        if (databaseHistory == null) {
            return "NOT_AVAILABLE";
        }
        StockDailyHistory apiHistory = apiHistoryByDate.get(databaseHistory.getTradeDate());
        if (apiHistory == null) {
            return "DATE_NOT_RETURNED";
        }
        return databaseHistory.equalsByValue(apiHistory) ? "MATCH" : "VALUE_MISMATCH";
    }

    private String describeValueDifference(
            StockDailyHistory databaseHistory,
            Map<LocalDate, StockDailyHistory> apiHistoryByDate
    ) {
        if (databaseHistory == null) {
            return null;
        }
        StockDailyHistory apiHistory = apiHistoryByDate.get(databaseHistory.getTradeDate());
        if (apiHistory == null || databaseHistory.equalsByValue(apiHistory)) {
            return null;
        }

        List<String> differences = new ArrayList<>();
        addDecimalDifference(differences, "O", databaseHistory.getOpen(), apiHistory.getOpen());
        addDecimalDifference(differences, "H", databaseHistory.getHigh(), apiHistory.getHigh());
        addDecimalDifference(differences, "L", databaseHistory.getLow(), apiHistory.getLow());
        addDecimalDifference(differences, "C", databaseHistory.getClose(), apiHistory.getClose());
        if (!Objects.equals(databaseHistory.getVolume(), apiHistory.getVolume())) {
            differences.add("V %s->%s".formatted(databaseHistory.getVolume(), apiHistory.getVolume()));
        }
        return differences.isEmpty() ? "record values differ" : String.join(", ", differences);
    }

    private void addDecimalDifference(
            List<String> differences,
            String field,
            BigDecimal databaseValue,
            BigDecimal apiValue
    ) {
        boolean matches = databaseValue == null
                ? apiValue == null
                : apiValue != null && databaseValue.compareTo(apiValue) == 0;
        if (!matches) {
            differences.add("%s %s->%s".formatted(
                    field,
                    formatDecimal(databaseValue),
                    formatDecimal(apiValue)
            ));
        }
    }

    private String formatDecimal(BigDecimal value) {
        return value == null ? "null" : value.stripTrailingZeros().toPlainString();
    }

    private LocalDate tradeDate(StockDailyHistory history) {
        return history == null ? null : history.getTradeDate();
    }

    private void logSymbolUpdate(SymbolUpdateDetail detail) {
        if (detail.fullRewriteReason() != null) {
            logger.info("Stock daily history full rewrite: symbol={}, reason={}",
                    detail.symbol(), detail.fullRewriteReason());
        }
        logger.info(
                "Stock daily history symbol update: symbol={}, action={}, dbLatestDate={}, apiLatestDate={}, "
                        + "dbPreviousDate={}, apiPreviousDate={}, dbLatestComparison={}, dbPreviousComparison={}, "
                        + "dbRows={}, apiRows={}, rowsDeleted={}, rowsAdded={}",
                detail.symbol(),
                detail.action(),
                detail.databaseLatestDate(),
                detail.apiLatestDate(),
                detail.databasePreviousDate(),
                detail.apiPreviousDate(),
                detail.databaseLatestComparison(),
                detail.databasePreviousComparison(),
                detail.databaseRowCount(),
                detail.apiRowCount(),
                detail.rowsDeleted(),
                detail.rowsAdded()
        );
        logValueDifference(
                detail.symbol(),
                "latest",
                detail.databaseLatestDate(),
                detail.databaseLatestValueDifference()
        );
        logValueDifference(
                detail.symbol(),
                "previous",
                detail.databasePreviousDate(),
                detail.databasePreviousValueDifference()
        );
    }

    private void logValueDifference(String symbol, String position, LocalDate date, String difference) {
        if (difference != null) {
            logger.warn(
                    "Stock daily history value mismatch: symbol={}, position={}, date={}, dbToApi={}",
                    symbol,
                    position,
                    date,
                    difference
            );
        }
    }

    public record StockDailyHistoryUpdateResult(
            long deletedRows,
            int addedRows,
            List<SymbolUpdateDetail> symbols
    ) {
    }

    public record SymbolUpdateDetail(
            String symbol,
            String action,
            LocalDate databaseLatestDate,
            LocalDate apiLatestDate,
            LocalDate databasePreviousDate,
            LocalDate apiPreviousDate,
            long databaseRowCount,
            int apiRowCount,
            long rowsDeleted,
            int rowsAdded,
            String databaseLatestComparison,
            String databasePreviousComparison,
            String databaseLatestValueDifference,
            String databasePreviousValueDifference,
            String fullRewriteReason
    ) {
    }
}
