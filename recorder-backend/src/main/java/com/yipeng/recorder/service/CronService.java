package com.yipeng.recorder.service;

import com.yipeng.recorder.job.BuiltInJobDefinitions;
import com.yipeng.recorder.job.JobCheckException;
import com.yipeng.recorder.model.LlmPreference.Route;
import com.yipeng.recorder.model.Record;
import com.yipeng.recorder.model.StockDailyHistory;
import com.yipeng.recorder.model.User;
import com.yipeng.recorder.request.MarketPulseUpdateStockDataRequest;
import com.yipeng.recorder.response.OptionParquetCombineResponse;
import com.yipeng.recorder.response.StockNewsArticleResponse;
import com.yipeng.recorder.response.StockNewsSummaryResponse;
import com.yipeng.recorder.response.StockNewsSymbolSummaryResponse;
import com.yipeng.recorder.utils.DateTimeUtils;
import com.yipeng.recorder.utils.IPUtil;
import jakarta.mail.MessagingException;
import org.apache.commons.lang3.StringUtils;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.Async;
import org.springframework.stereotype.Service;
import org.springframework.web.client.RestClientResponseException;

import java.time.Duration;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeSet;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorCompletionService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.stream.Collectors;

@Service
public class CronService {

    private static final Logger logger = LoggerFactory.getLogger(CronService.class);
    private static final int MARKET_NEWS_SUMMARY_SYMBOLS_PER_RECORD = 3;
    private static final String TOPIC_PREFIX = "topic:";

    @Value("${jobs.market-news.parallel-groups:3}")
    private int parallelGroups = 3;

    @Value("${admin.email}")
    private String adminEmail;

    @Value("${admin.username}")
    private String adminUsername;

    private final SendEmailService sendEmailService;
    private final DateTimeUtils dateTimeUtils;
    private final MarketPulseApiService marketPulseApiService;
    private final StockDailyHistoryService stockDailyHistoryService;
    private final UserService userService;
    private final RecordService recordService;
    private final QdrantEmbeddingService qdrantEmbeddingService;

    @Autowired
    public CronService(SendEmailService sendEmailService,
                       DateTimeUtils dateTimeUtils,
                       MarketPulseApiService marketPulseApiService,
                       StockDailyHistoryService stockDailyHistoryService,
                       UserService userService,
                       RecordService recordService,
                       QdrantEmbeddingService qdrantEmbeddingService) {
        this.sendEmailService = sendEmailService;
        this.dateTimeUtils = dateTimeUtils;
        this.marketPulseApiService = marketPulseApiService;
        this.stockDailyHistoryService = stockDailyHistoryService;
        this.userService = userService;
        this.recordService = recordService;
        this.qdrantEmbeddingService = qdrantEmbeddingService;
    }

    public StockJobResult updateStockDailyHistory(String timeName, List<String> symbols) {
        if (symbols != null && symbols.isEmpty()) {
            return new StockJobResult("Update stock daily history", "Skipped. No stocks selected.");
        }
        String today = dateTimeUtils.getCurrentDateString();
        String fullTimeName = today + " " + timeName;
        Map<String, List<StockDailyHistory>> stockDailyHistory = this.marketPulseApiService.getStockDailyHistory(symbols);
        StockDailyHistoryService.StockDailyHistoryUpdateResult updateResult =
                this.stockDailyHistoryService.updateStockDailyHistoryDatabase(stockDailyHistory);
        String detail = formatStockDailyHistoryUpdateSummary(updateResult);
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("deletedRows", updateResult.deletedRows());
        details.put("addedRows", updateResult.addedRows());
        details.put("symbols", updateResult.symbols());
        logger.info("Updated daily stock data: {}. {}", fullTimeName, detail);
        return new StockJobResult(
                "Update stock daily history",
                detail,
                details
        );
    }

    private String formatStockDailyHistoryUpdateSummary(
            StockDailyHistoryService.StockDailyHistoryUpdateResult updateResult
    ) {
        Map<String, Long> actionCounts = updateResult.symbols().stream()
                .collect(Collectors.groupingBy(
                        StockDailyHistoryService.SymbolUpdateDetail::action,
                        Collectors.counting()
                ));
        long staleApiCount = actionCounts.getOrDefault("STALE_API_NO_CHANGE", 0L);
        long incompleteApiCount = actionCounts.getOrDefault("INCOMPLETE_API_NO_CHANGE", 0L)
                + actionCounts.getOrDefault("EMPTY_API_NO_CHANGE", 0L);
        return ("Updated %d symbols: %d unchanged, %d appended, %d latest replaced, %d recent refreshed, "
                + "%d full rewrites, "
                + "%d new inserts, %d stale API skipped, %d incomplete API skipped, ")
                .formatted(
                        updateResult.symbols().size(),
                        actionCounts.getOrDefault("NO_CHANGE", 0L),
                        actionCounts.getOrDefault("APPEND_LATEST", 0L),
                        actionCounts.getOrDefault("REPLACE_LATEST", 0L),
                        actionCounts.getOrDefault("REFRESH_RECENT", 0L),
                        actionCounts.getOrDefault("FULL_REWRITE", 0L),
                        actionCounts.getOrDefault("NEW_SYMBOL_FULL_INSERT", 0L),
                        staleApiCount,
                        incompleteApiCount
                )
                + "rows deleted: %d, rows added: %d."
                .formatted(updateResult.deletedRows(), updateResult.addedRows());
    }


    public StockJobResult updateStockOptionDataJob(String timeName, List<String> symbols) {
        if (symbols != null && symbols.isEmpty()) {
            return new StockJobResult("Update stock option data", "Skipped. No options selected.");
        }
        String today = dateTimeUtils.getCurrentDateString();
        String fullTimeName = today + " " + timeName;
        var request = new MarketPulseUpdateStockDataRequest();
        request.setOptionSymbols(symbols);
        String response = this.marketPulseApiService.runUpdateStockOptionDataApi(request);
        logger.info("Updated option data: " + fullTimeName + "\n" + response);
        return new StockJobResult("Update stock option data", response);
    }

    public void sendStockJobEmail(String timeName, List<StockJobResult> results) {
        String today = dateTimeUtils.getCurrentDateString();
        String fullTimeName = today + " " + timeName;
        List<StockJobResult> nonNullResults = results.stream()
                .filter(result -> result != null)
                .toList();
        String jobNames = StringUtils.join(nonNullResults.stream().map(StockJobResult::name).toList(), ", ");
        String subject = nonNullResults.size() == 1
                ? nonNullResults.get(0).name() + " " + fullTimeName
                : "Stock data jobs " + fullTimeName + ": " + jobNames;
        String content = nonNullResults.stream()
                .map(result -> "%s\n%s".formatted(
                        result.name(),
                        StringUtils.isBlank(result.detail()) ? result.name() : result.detail()
                ))
                .reduce((left, right) -> left + "\n\n" + right)
                .orElse(StringUtils.isBlank(jobNames) ? "Stock data jobs completed." : jobNames);
        this.sendTaskEmail(subject, content);
    }

    public record StockJobResult(String name, String detail, Map<String, Object> details) {
        public StockJobResult(String name, String detail) {
            this(name, detail, Map.of());
        }
    }

    public void combineExpiredOptionParquetFilesJob(String timeName, List<String> symbols) {
        String today = dateTimeUtils.getCurrentDateString();
        String fullTimeName = today + " " + timeName;
        OptionParquetCombineResponse response = this.marketPulseApiService.combineExpiredOptionParquetFiles(symbols);
        logger.info("Combined expired option parquet files: {}. Combined count: {}",
                fullTimeName,
                response == null ? null : response.getCombinedCount());
    }

    public void createMarketNewsSummaryRecord(String timeName) {
        createMarketNewsRecords(planMarketNews(false, null), BuiltInJobDefinitions.MARKET_NEWS_RUNTIME_SECONDS);
    }

    public List<Record> createManualMarketNewsSummaryRecord() {
        return createMarketNewsRecords(planMarketNews(true, null), BuiltInJobDefinitions.MARKET_NEWS_RUNTIME_SECONDS);
    }

    @Async
    public CompletableFuture<Void> createManualMarketNewsSummaryRecordAsync() {
        try {
            createManualMarketNewsSummaryRecord();
            return CompletableFuture.completedFuture(null);
        } catch (Exception e) {
            logger.error("Failed to create manual market news summary record", e);
            CompletableFuture<Void> future = new CompletableFuture<>();
            future.completeExceptionally(e);
            return future;
        }
    }

    public record NewsPlan(String date, String titleBase, List<List<String>> groups,
                           Map<String, Long> completed, Set<String> noNewsSymbols,
                           Set<String> rateLimitedSymbols, Route routing) {
        public NewsPlan {
            // Retries may restore an older plan that predates per-symbol reporting.
            noNewsSymbols = noNewsSymbols == null ? new TreeSet<>() : new TreeSet<>(noNewsSymbols);
            rateLimitedSymbols = rateLimitedSymbols == null ? new TreeSet<>() : new TreeSet<>(rateLimitedSymbols);
        }

        public Map<String, Object> executionDetails() {
            List<Long> recordIds = new ArrayList<>();
            List<String> failedSymbols = new ArrayList<>();
            for (List<String> group : groups) {
                Long id = completed.get(String.join(",", group));
                if (id == null) {
                    failedSymbols.addAll(group);
                } else {
                    recordIds.add(id);
                }
            }
            Map<String, Object> details = new LinkedHashMap<>();
            details.put("createdRecordIds", recordIds);
            details.put("noNewsSymbols", List.copyOf(noNewsSymbols));
            details.put("rateLimitedSymbols", List.copyOf(rateLimitedSymbols));
            details.put("failedSymbols", failedSymbols);
            return details;
        }

        private JobCheckException failure(String message, List<String> failed, List<List<String>> unfinished) {
            Map<String, Object> details = executionDetails();
            details.put("failedGroups", failed);
            details.put("unfinishedGroups", unfinished);
            details.put("newsPlan", this);
            return new JobCheckException(message, details);
        }

        private List<List<String>> remainingGroups() {
            return groups.stream().filter(group -> !completed.containsKey(String.join(",", group))).toList();
        }
    }

    public NewsPlan planMarketNews(boolean includeTimestamp, List<String> selected) {
        var now = dateTimeUtils.getCurrentDateTime();
        String date = now.toLocalDate().toString();
        String title = "Market News Summary " + (includeTimestamp
                ? now.format(DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss")) : date);
        List<String> tracked = selected == null ? marketPulseApiService.getTrackedNewsSymbols() : selected;
        List<String> symbols = tracked.stream()
                .filter(StringUtils::isNotBlank)
                .map(CronService::newsKey)
                .distinct().sorted().toList();
        if (symbols.isEmpty()) {
            throw new IllegalStateException("No tracked news symbols or topics");
        }
        List<List<String>> groups = new ArrayList<>();
        for (int i = 0; i < symbols.size(); i += MARKET_NEWS_SUMMARY_SYMBOLS_PER_RECORD) {
            groups.add(symbols.subList(i, Math.min(i + MARKET_NEWS_SUMMARY_SYMBOLS_PER_RECORD, symbols.size())));
        }
        return new NewsPlan(date, title, groups, new LinkedHashMap<>(), Set.of(), Set.of(),
                marketPulseApiService.newsRoute());
    }

    public List<Record> createMarketNewsRecords(NewsPlan plan, long runtimeSeconds) {
        User admin = userService.findByUsername(adminUsername);
        if (admin == null) {
            throw plan.failure("Admin user not found: " + adminUsername, List.of(), plan.remainingGroups());
        }
        if (runtimeSeconds <= 0) {
            throw plan.failure("Market news time budget exhausted", List.of(), plan.remainingGroups());
        }
        long deadline = System.nanoTime() + Duration.ofSeconds(runtimeSeconds).toNanos();
        var pool = Executors.newFixedThreadPool(Math.max(1, Math.min(4, parallelGroups)));
        var results = new ExecutorCompletionService<StockNewsSummaryResponse>(pool);
        Map<Future<StockNewsSummaryResponse>, List<String>> pending = new LinkedHashMap<>();
        List<Record> saved = new ArrayList<>();
        List<String> failed = new ArrayList<>();
        Map<String, String> failureReasons = new LinkedHashMap<>();
        try {
            for (List<String> group : plan.remainingGroups()) {
                pending.put(results.submit(() -> marketPulseApiService.getStockNewsSummary(group, plan.date(), plan.routing())), group);
            }
            // Only the coordinator writes records. Late HTTP responses cannot publish after cancellation.
            while (!pending.isEmpty()) {
                long remaining = deadline - System.nanoTime();
                if (remaining <= 0) break;
                var ready = results.poll(remaining, TimeUnit.NANOSECONDS);
                if (ready == null || System.nanoTime() >= deadline) break;
                List<String> group = pending.remove(ready);
                String key = String.join(",", group);
                try {
                    Record record = saveNewsGroup(plan, group, ready.get(), admin);
                    plan.completed().put(key, record.getId());
                    saved.add(record);
                    qdrantEmbeddingService.upsertRecordAsync(record, admin);
                    logger.info("Saved market news record {} for {}", record.getId(), key);
                } catch (ExecutionException | RuntimeException e) {
                    logger.error("Market news group {} failed", key, e);
                    failed.add(key);
                    if (e.getCause() instanceof RestClientResponseException http) {
                        // Only expose known failure categories in admin execution details.
                        switch (http.getStatusCode().value()) {
                            case 402 -> failureReasons.put(key, "Insufficient monthly OpenAI news budget");
                            case 503 -> failureReasons.put(key, "News search or model unavailable");
                            default -> failureReasons.put(key, "Market Pulse HTTP " + http.getStatusCode().value());
                        }
                    }
                }
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } finally {
            pending.keySet().forEach(task -> task.cancel(true));
            pool.shutdownNow();
        }
        if (!failed.isEmpty() || !pending.isEmpty()) {
            var failure = plan.failure("Market news saved %d of %d groups, %d failed, %d unfinished"
                    .formatted(plan.completed().size(), plan.groups().size(), failed.size(), pending.size()),
                    failed, new ArrayList<>(pending.values()));
            if (!failureReasons.isEmpty()) failure.getDetails().put("failureReasons", failureReasons);
            throw failure;
        }
        return saved;
    }

    private Record saveNewsGroup(NewsPlan plan, List<String> group, StockNewsSummaryResponse response, User admin) {
        List<StockNewsSymbolSummaryResponse> summaries = response.getSummaries().stream()
                .sorted(Comparator.comparing(this::normalizeSymbol)).toList();
        if (!group.equals(summaries.stream().map(this::normalizeSymbol).toList())) {
            throw new IllegalStateException("Incomplete or unexpected market news group");
        }
        // A retry can find a story for a symbol that previously had none.
        plan.noNewsSymbols().removeAll(group);
        plan.rateLimitedSymbols().removeAll(group);
        for (StockNewsSymbolSummaryResponse item : summaries) {
            if (item.isRateLimited()) {
                plan.rateLimitedSymbols().add(normalizeSymbol(item));
            } else if (item.isInstrumentResolved() && Integer.valueOf(0).equals(item.getArticleCount())) {
                plan.noNewsSymbols().add(normalizeSymbol(item));
            }
        }
        String title = plan.titleBase() + " " + group.stream()
                .map(CronService::newsHeading).map(CronService::titlePart).collect(Collectors.joining("-"));
        List<String> symbols = group.stream().filter(key -> !key.startsWith(TOPIC_PREFIX)).toList();
        List<String> topics = group.stream().filter(key -> key.startsWith(TOPIC_PREFIX))
                .map(key -> key.substring(TOPIC_PREFIX.length())).toList();
        String content = buildMarketNewsSummaryContent(response.getGeneratedAt(), summaries);
        List<String> labels = new ArrayList<>(List.of("MARKET_NEWS_SUMMARY", "MARKET_PULSE", plan.date()));
        labels.addAll(symbols);
        Map<String, String> metadata = new LinkedHashMap<>();
        metadata.put("source", "market_pulse");
        metadata.put("summary_date", plan.date());
        metadata.put("symbols", String.join(",", symbols));
        if (!topics.isEmpty()) {
            labels.add("NEWS_TOPIC");
            metadata.put("topics", String.join(",", topics));
        }
        return recordService.createRecord(new Record(title, admin, content, true), List.of(), List.of(), labels,
                admin, null, true, metadata);
    }

    // Keep the typed key in requests and retry plans. A topic named GOLD is
    // distinct from the ticker GOLD, and the search phrase retains its case.
    private static String newsKey(String raw) {
        String key = raw.strip();
        return key.startsWith(TOPIC_PREFIX) ? key : key.toUpperCase(Locale.ROOT);
    }

    private static String newsHeading(String key) {
        return key.startsWith(TOPIC_PREFIX) ? "Topic · " + key.substring(TOPIC_PREFIX.length()) : key;
    }

    private static String titlePart(String heading) {
        // Three headings plus the timestamp must fit the 255-character title.
        return heading.codePointCount(0, heading.length()) <= 70 ? heading
                : heading.substring(0, heading.offsetByCodePoints(0, 69)) + "…";
    }

    private String normalizeSymbol(StockNewsSymbolSummaryResponse item) {
        return item == null || item.getSymbol() == null ? "" : newsKey(item.getSymbol());
    }

    private String searchLabels(List<String> labels) {
        if (labels == null) return "";
        return labels.stream().filter(Objects::nonNull)
                .filter(label -> label.matches("[A-Za-z0-9 (),.-]{1,140}"))
                .distinct().collect(Collectors.joining(" + "));
    }

    private String buildMarketNewsSummaryContent(String generatedAt, List<StockNewsSymbolSummaryResponse> summaries) {
        if (summaries == null || summaries.isEmpty()) {
            return "No market news summaries were returned.";
        }
        StringBuilder sb = new StringBuilder();
        if (generatedAt != null) {
            sb.append("Generated at: ").append(generatedAt).append("\n\n");
        }
        for (StockNewsSymbolSummaryResponse item : summaries) {
            sb.append("**").append(newsHeading(normalizeSymbol(item))).append("**\n");
            List<StockNewsArticleResponse> articles = item.getArticles() == null ? List.of()
                    : item.getArticles().stream().filter(Objects::nonNull).toList();
            boolean perStory = articles.stream().anyMatch(article -> StringUtils.isNotBlank(article.getNewsSummary()));
            if (!perStory) {
                // Support records generated during a rolling upgrade from the aggregate API.
                sb.append(StringUtils.defaultIfBlank(item.getSummary(), "No summary available.").stripTrailing());
            }
            var seen = new HashSet<String>();
            for (StockNewsArticleResponse article : articles) {
                String link = StringUtils.trimToEmpty(article.getLink());
                if (!link.matches("(?iU)https?://[^\\s/?#]\\S*") || !seen.add(link)) continue;
                if (perStory) {
                    if (StringUtils.isBlank(article.getNewsSummary())) {
                        throw new IllegalStateException("Missing news paragraph for " + link);
                    }
                    if (seen.size() > 1) sb.append("\n\n");
                    sb.append(article.getNewsSummary().strip().replaceAll("\\s+", " "));
                }
                sb.append('\n').append(link);
                String sources = searchLabels(article.getSearchSources());
                if (!sources.isBlank()) {
                    sb.append("\n*Via ").append(sources).append("*");
                }
            }
            sb.append("\n\n");
        }
        return sb.toString().trim();
    }

    public void sendTaskEmail(String subject, String content) {
        try {
            sendEmailService.sendEmail(adminEmail, subject, content, null);
            logger.info("Email sent to adminEmail {} for {}", adminEmail, subject);
        } catch (MessagingException e) {
            logger.warn("Failed to send email to adminEmail {} for {}. Error: {}", adminEmail, subject, e.getMessage());
        }
    }

    public void serverStatusEmail(String timeName) {
        String publicIP = IPUtil.getPublicIP();
        String today = dateTimeUtils.getCurrentDateString();
        String fullTimeName = today + " " + timeName;
        String content = """
                Server is on.
                public ip: %s
                """.formatted(publicIP);
        this.sendTaskEmail("STATUS: Server is on " + fullTimeName, content);
    }
}
