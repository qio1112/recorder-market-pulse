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
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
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
        Map<String, List<StockDailyHistory>> normalizedApiHistory = normalizeApiHistory(stockHistoryBySymbolFromApi);
        List<String> symbols = normalizedApiHistory.keySet().stream().sorted().toList();
        Map<String, List<StockDailyHistory>> stockHistoryToAddBySymbol = new HashMap<>();
        List<StockDailyHistory> stockHistoryToBeDeletedFromDB = new ArrayList<>();
        Map<String, String> actionBySymbol = new HashMap<>();
        Map<String, List<StockDailyHistory>> latestHistoryForEachSymbolFromDB = new HashMap<>();
        List<String> symbolsNeedFullRewrite = new ArrayList<>();

        Set<String> existingSymbolsFromDB = new HashSet<>(this.stockDailyHistoryRepository.findAllSymbols());
        for (String symbol : symbols) {
            List<StockDailyHistory> apiHistory = normalizedApiHistory.get(symbol);
            if (apiHistory.isEmpty()) {
                actionBySymbol.put(symbol, EMPTY_API_NO_CHANGE);
                continue;
            }

            if (!existingSymbolsFromDB.contains(symbol)) {
                actionBySymbol.put(symbol, NEW_SYMBOL_FULL_INSERT);
                stockHistoryToAddBySymbol.put(symbol, apiHistory);
                continue;
            }

            List<StockDailyHistory> databaseHistory =
                    this.stockDailyHistoryRepository.findTop2BySymbolOrderByTradeDateDesc(symbol);
            latestHistoryForEachSymbolFromDB.put(symbol, databaseHistory);
            if (databaseHistory.isEmpty()) {
                actionBySymbol.put(symbol, FULL_REWRITE);
                symbolsNeedFullRewrite.add(symbol);
                stockHistoryToAddBySymbol.put(symbol, apiHistory);
                continue;
            }

            String action = determineUpdateAction(databaseHistory, apiHistory);
            actionBySymbol.put(symbol, action);
            StockDailyHistory latestDatabaseHistory = databaseHistory.get(0);
            if (APPEND_LATEST.equals(action)) {
                List<StockDailyHistory> newerApiHistory = apiHistory.stream()
                        .filter(history -> history.getTradeDate().isAfter(latestDatabaseHistory.getTradeDate()))
                        .toList();
                stockHistoryToAddBySymbol.put(symbol, newerApiHistory);
            } else if (REPLACE_LATEST.equals(action)) {
                StockDailyHistory replacement = historyByDate(apiHistory).get(latestDatabaseHistory.getTradeDate());
                stockHistoryToBeDeletedFromDB.add(latestDatabaseHistory);
                stockHistoryToAddBySymbol.put(symbol, List.of(replacement));
            } else if (REFRESH_RECENT.equals(action)) {
                Map<LocalDate, StockDailyHistory> apiHistoryByDate = historyByDate(apiHistory);
                TreeMap<LocalDate, StockDailyHistory> recentAndNewerApiHistory = new TreeMap<>();
                databaseHistory.stream()
                        .filter(databaseRow -> {
                            StockDailyHistory apiRow = apiHistoryByDate.get(databaseRow.getTradeDate());
                            return apiRow != null && !databaseRow.equalsByValue(apiRow);
                        })
                        .forEach(databaseRow -> {
                            stockHistoryToBeDeletedFromDB.add(databaseRow);
                            recentAndNewerApiHistory.put(
                                    databaseRow.getTradeDate(),
                                    apiHistoryByDate.get(databaseRow.getTradeDate())
                            );
                        });
                apiHistory.stream()
                        .filter(history -> history.getTradeDate().isAfter(latestDatabaseHistory.getTradeDate()))
                        .forEach(history -> recentAndNewerApiHistory.put(history.getTradeDate(), history));
                stockHistoryToAddBySymbol.put(symbol, new ArrayList<>(recentAndNewerApiHistory.values()));
            } else if (FULL_REWRITE.equals(action)) {
                symbolsNeedFullRewrite.add(symbol);
                stockHistoryToAddBySymbol.put(symbol, apiHistory);
            }
        }

        List<SymbolUpdateDetail> symbolUpdates = symbols.stream()
                .map(symbol -> buildSymbolUpdateDetail(
                        symbol,
                        actionBySymbol.get(symbol),
                        latestHistoryForEachSymbolFromDB.getOrDefault(symbol, List.of()),
                        normalizedApiHistory.get(symbol),
                        existingSymbolsFromDB.contains(symbol),
                        stockHistoryToAddBySymbol.getOrDefault(symbol, List.of()).size()
                ))
                .toList();
        symbolUpdates.forEach(this::logSymbolUpdate);

        List<StockDailyHistory> stockHistoryToAdd = stockHistoryToAddBySymbol.values().stream()
                .flatMap(List::stream)
                .toList();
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

    private String determineUpdateAction(
            List<StockDailyHistory> databaseHistory,
            List<StockDailyHistory> apiHistory
    ) {
        StockDailyHistory latestDatabaseHistory = databaseHistory.get(0);
        StockDailyHistory previousDatabaseHistory = databaseHistory.size() > 1 ? databaseHistory.get(1) : null;
        StockDailyHistory latestApiHistory = apiHistory.get(apiHistory.size() - 1);

        if (latestApiHistory.getTradeDate().isBefore(latestDatabaseHistory.getTradeDate())) {
            return STALE_API_NO_CHANGE;
        }

        Map<LocalDate, StockDailyHistory> apiHistoryByDate = historyByDate(apiHistory);
        StockDailyHistory apiOnDatabaseLatestDate = apiHistoryByDate.get(latestDatabaseHistory.getTradeDate());
        StockDailyHistory apiOnDatabasePreviousDate = previousDatabaseHistory == null
                ? null
                : apiHistoryByDate.get(previousDatabaseHistory.getTradeDate());
        if (apiOnDatabaseLatestDate == null
                || (previousDatabaseHistory != null && apiOnDatabasePreviousDate == null)) {
            return INCOMPLETE_API_NO_CHANGE;
        }

        boolean latestMatches = latestDatabaseHistory.equalsByValue(apiOnDatabaseLatestDate);
        boolean previousMatches = previousDatabaseHistory == null
                || previousDatabaseHistory.equalsByValue(apiOnDatabasePreviousDate);

        if (latestApiHistory.getTradeDate().isAfter(latestDatabaseHistory.getTradeDate())) {
            if (latestMatches && previousMatches) {
                return APPEND_LATEST;
            }
            return mismatchedRecentPricesWithinTolerance(
                    latestDatabaseHistory,
                    apiOnDatabaseLatestDate,
                    latestMatches,
                    previousDatabaseHistory,
                    apiOnDatabasePreviousDate,
                    previousMatches
            ) ? REFRESH_RECENT : FULL_REWRITE;
        }
        if (latestMatches && previousMatches) {
            return NO_CHANGE;
        }
        if (!latestMatches && previousMatches) {
            return REPLACE_LATEST;
        }
        return mismatchedRecentPricesWithinTolerance(
                latestDatabaseHistory,
                apiOnDatabaseLatestDate,
                latestMatches,
                previousDatabaseHistory,
                apiOnDatabasePreviousDate,
                previousMatches
        ) ? REFRESH_RECENT : FULL_REWRITE;
    }

    private boolean mismatchedRecentPricesWithinTolerance(
            StockDailyHistory latestDatabaseHistory,
            StockDailyHistory apiOnDatabaseLatestDate,
            boolean latestMatches,
            StockDailyHistory previousDatabaseHistory,
            StockDailyHistory apiOnDatabasePreviousDate,
            boolean previousMatches
    ) {
        return (latestMatches || pricesWithinRecentTolerance(latestDatabaseHistory, apiOnDatabaseLatestDate))
                && (previousMatches
                        || pricesWithinRecentTolerance(previousDatabaseHistory, apiOnDatabasePreviousDate));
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

    private Map<String, List<StockDailyHistory>> normalizeApiHistory(
            Map<String, List<StockDailyHistory>> stockHistoryBySymbolFromApi
    ) {
        Map<String, List<StockDailyHistory>> normalized = new LinkedHashMap<>();
        stockHistoryBySymbolFromApi.entrySet().stream()
                .sorted(Map.Entry.comparingByKey())
                .forEach(entry -> {
                    TreeMap<LocalDate, StockDailyHistory> historyByDate = new TreeMap<>();
                    List<StockDailyHistory> history = entry.getValue() == null ? List.of() : entry.getValue();
                    history.stream()
                            .filter(item -> item != null && item.getTradeDate() != null)
                            .forEach(item -> historyByDate.put(item.getTradeDate(), item));
                    if (historyByDate.size() != history.size()) {
                        logger.warn(
                                "Normalized stock daily history for symbol={}: inputRows={}, usableUniqueDateRows={}",
                                entry.getKey(),
                                history.size(),
                                historyByDate.size()
                        );
                    }
                    normalized.put(entry.getKey(), new ArrayList<>(historyByDate.values()));
                });
        return normalized;
    }

    private Map<LocalDate, StockDailyHistory> historyByDate(List<StockDailyHistory> history) {
        return history.stream().collect(Collectors.toMap(
                StockDailyHistory::getTradeDate,
                item -> item,
                (first, second) -> second,
                TreeMap::new
        ));
    }

    private SymbolUpdateDetail buildSymbolUpdateDetail(
            String symbol,
            String action,
            List<StockDailyHistory> latestHistoryFromDB,
            List<StockDailyHistory> historyFromApi,
            boolean existedInDatabase,
            int rowsAdded
    ) {
        StockDailyHistory latestFromDB = latestHistoryFromDB.isEmpty() ? null : latestHistoryFromDB.get(0);
        StockDailyHistory previousFromDB = latestHistoryFromDB.size() > 1 ? latestHistoryFromDB.get(1) : null;
        StockDailyHistory latestFromApi = historyFromApi.isEmpty() ? null : historyFromApi.get(historyFromApi.size() - 1);
        StockDailyHistory previousFromApi = historyFromApi.size() > 1 ? historyFromApi.get(historyFromApi.size() - 2) : null;
        long databaseRowCount = existedInDatabase ? stockDailyHistoryRepository.countBySymbol(symbol) : 0;
        Map<LocalDate, StockDailyHistory> apiHistoryByDate = historyByDate(historyFromApi);
        long rowsDeleted = switch (action) {
            case REPLACE_LATEST -> 1;
            case REFRESH_RECENT -> latestHistoryFromDB.stream()
                    .filter(databaseRow -> {
                        StockDailyHistory apiRow = apiHistoryByDate.get(databaseRow.getTradeDate());
                        return apiRow != null && !databaseRow.equalsByValue(apiRow);
                    })
                    .count();
            case FULL_REWRITE -> databaseRowCount;
            default -> 0;
        };
        return new SymbolUpdateDetail(
                symbol,
                action,
                tradeDate(latestFromDB),
                tradeDate(latestFromApi),
                tradeDate(previousFromDB),
                tradeDate(previousFromApi),
                databaseRowCount,
                historyFromApi.size(),
                rowsDeleted,
                rowsAdded,
                compareDatabaseDate(latestFromDB, apiHistoryByDate),
                compareDatabaseDate(previousFromDB, apiHistoryByDate),
                describeValueDifference(latestFromDB, apiHistoryByDate),
                describeValueDifference(previousFromDB, apiHistoryByDate)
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
            String databasePreviousValueDifference
    ) {
    }
}
