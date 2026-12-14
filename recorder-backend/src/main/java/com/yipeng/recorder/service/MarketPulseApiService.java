package com.yipeng.recorder.service;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.yipeng.recorder.model.LlmPreference.Route;
import com.yipeng.recorder.model.StockDailyHistory;
import com.yipeng.recorder.model.User;
import com.yipeng.recorder.request.GenerateRecordLabelsRequest;
import com.yipeng.recorder.request.LlmChatMessage;
import com.yipeng.recorder.request.LlmChatRequest;
import com.yipeng.recorder.request.MarketPulseUpdateStockDataRequest;
import com.yipeng.recorder.request.job.JobSymbolEdit;
import com.yipeng.recorder.response.ChatRecordDraftResponse;
import com.yipeng.recorder.response.FearGreedIndexResponse;
import com.yipeng.recorder.response.GenerateRecordLabelsResponse;
import com.yipeng.recorder.response.LlmChatResponse;
import com.yipeng.recorder.response.OptionExpiryDatesResponse;
import com.yipeng.recorder.response.OptionHistoryResponse;
import com.yipeng.recorder.response.OptionParquetCombineResponse;
import com.yipeng.recorder.response.OptionSymbolsResponse;
import com.yipeng.recorder.response.StockDailyHistoryForSymbolResponse;
import com.yipeng.recorder.response.StockNewsSummaryResponse;
import jakarta.mail.MessagingException;
import org.apache.commons.lang3.StringUtils;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.web.client.RestTemplateBuilder;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Service;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestTemplate;
import org.springframework.web.server.ResponseStatusException;

import java.io.OutputStream;
import java.math.BigDecimal;
import java.time.Duration;
import java.time.LocalDate;
import java.util.*;

@Service
public class MarketPulseApiService {

    private static final Logger logger = LoggerFactory.getLogger(MarketPulseApiService.class);

    private final SendEmailService sendEmailService;

    private final RestTemplate restTemplate;
    private final RestTemplateBuilder restTemplateBuilder;
    private final MarketPulseAuthTokenService authTokenService;
    private final LlmPreferenceService preferences;
    private final ObjectMapper objectMapper = new ObjectMapper();

    @Value("${market.pulse.url}")
    private String marketPulseBaseUrl;

    @Autowired
    public MarketPulseApiService(RestTemplate restTemplate,
                                 RestTemplateBuilder restTemplateBuilder,
                                 SendEmailService sendEmailService,
                                 MarketPulseAuthTokenService authTokenService,
                                 LlmPreferenceService preferences) {
        this.preferences = preferences;
        this.restTemplate = restTemplate;
        this.restTemplateBuilder = restTemplateBuilder;
        this.sendEmailService = sendEmailService;
        this.authTokenService = authTokenService;
    }

    public ResponseEntity<String> getMarketPulseServerStatus() {
        String url = marketPulseBaseUrl + "/health";
        return restTemplate.getForEntity(url, String.class);
    }

    public boolean isTodayTradeDay() {
        String url = marketPulseBaseUrl + "/today-is-trade-day";
        ResponseEntity<Map<String, Object>> response = restTemplate.exchange(
                url,
                HttpMethod.GET,
                null,
                new ParameterizedTypeReference<Map<String, Object>>() {
                });
        Map<String, Object> body = response.getBody();
        Object value = body == null ? null : body.get("is_trade_day");
        return value instanceof Boolean && (Boolean) value;
    }

    public LocalDate getMostRecentTradeDate() {
        String url = marketPulseBaseUrl + "/most-recent-trade-date";
        ResponseEntity<Map<String, String>> response = restTemplate.exchange(
                url,
                HttpMethod.GET,
                null,
                new ParameterizedTypeReference<Map<String, String>>() {
                });
        Map<String, String> body = response.getBody();
        String tradeDate = body == null ? null : body.get("trade_date");
        if (StringUtils.isBlank(tradeDate)) {
            throw new IllegalStateException("Market Pulse did not return a most recent trade date.");
        }
        return LocalDate.parse(tradeDate);
    }

    public String runUpdateStockOptionDataApi(MarketPulseUpdateStockDataRequest request) {
        String url = marketPulseBaseUrl + "/update-stock-data";
        MarketPulseUpdateStockDataRequest payload = request == null
                ? new MarketPulseUpdateStockDataRequest()
                : request;
        logger.info("Started updating stock option data.");
        // Use a longer timeout for this potentially slow operation
        RestTemplate longTimeoutRestTemplate = buildRestTemplateWithTimeouts(Duration.ofSeconds(10), Duration.ofMinutes(5));
        ResponseEntity<String> responseEntity = longTimeoutRestTemplate.postForEntity(url, buildJsonRequest(payload), String.class);
        if (responseEntity.getStatusCode().isError()) {
            throw new RuntimeException("Failed to runUpdateStockDataApi. Status code: " + responseEntity.getStatusCode().value());
        }
        logger.info("Finished updating stock option data.");
        String body = responseEntity.getBody();
        if (body == null) {
            return null;
        }
        try {
            // Response may be a JSON-encoded string (e.g., "\"line1\\nline2\""), so unwrap it
            return objectMapper.readValue(body, String.class);
        } catch (JsonProcessingException e) {
            logger.warn("Failed to unwrap JSON string response, returning raw body");
            return body;
        }
    }

    public Map<String, List<StockDailyHistory>> getStockDailyHistory(List<String> symbolsList) {
        String url = marketPulseBaseUrl + "/stock-daily-history";
        if (symbolsList == null || symbolsList.isEmpty()) {
            symbolsList = this.getTrackedSymbols(false);
            logger.info("No input symbols, using default symbols: {}", StringUtils.join(symbolsList, ","));
        }
        if (symbolsList.isEmpty()) {
            return new HashMap<>();
        }
        List<String> symbols = this.formatSymbolList(symbolsList);
        logger.info("Starting job to update stock daily history data in database.");

        RestTemplate longTimeoutRestTemplate = buildRestTemplateWithTimeouts(Duration.ofSeconds(10), Duration.ofMinutes(5));
        ResponseEntity<String> apiResponseEntity = longTimeoutRestTemplate.postForEntity(url, buildSymbolsRequest(symbols), String.class);
        if (apiResponseEntity.getStatusCode().isError()) {
            throw new RuntimeException("Failed getting stock daily history data from script.");
        }
        String apiResponse = apiResponseEntity.getBody();
        logger.info("API call to get stock data succeeded, parsing and validating data.");

        Map<String, List<StockDailyHistory>> stockHistoryBySymbolFromApi = new HashMap<>();
        try {
            ObjectMapper mapper = new ObjectMapper();
            JsonNode root = mapper.readTree(apiResponse);
            JsonNode dataNode = root.get("Data");
            List<StockDailyHistoryForSymbolResponse> data = mapper.convertValue(dataNode, new TypeReference<>() {});

            data.forEach(response -> {
                stockHistoryBySymbolFromApi.put(response.getSymbol(), response.convertToStockDailyHistory());
            });
            symbols.forEach(symbol -> stockHistoryBySymbolFromApi.putIfAbsent(symbol, List.of()));
        } catch (JsonProcessingException e) {
            throw new RuntimeException("Not able to parse response to json: " + apiResponse);
        }
        logger.info("Response data parsed successfully, updating for symbols: {}", StringUtils.join(stockHistoryBySymbolFromApi.keySet(), ","));
        return stockHistoryBySymbolFromApi;
    }


    public List<String> getTrackedSymbols(boolean forOption) {
        String url = marketPulseBaseUrl + "/stock-symbols";
        if (forOption) {
            url = marketPulseBaseUrl + "/option-symbols";
        }
        ResponseEntity<Map<String, List<String>>> response = restTemplate.exchange(
                url,
                HttpMethod.GET,
                null,
                new ParameterizedTypeReference<Map<String, List<String>>>() {
                });
        Map<String, List<String>> body = response.getBody();
        return body != null && body.get("symbols") != null
                ? body.get("symbols")
                : Collections.emptyList();
    }

    public OptionSymbolsResponse getOptionSymbols() {
        String url = marketPulseBaseUrl + "/options/symbols";
        logger.info("Calling Market Pulse option symbols API: {}", url);
        ResponseEntity<OptionSymbolsResponse> response = restTemplate.postForEntity(
                url,
                buildJsonRequest(Collections.emptyMap()),
                OptionSymbolsResponse.class
        );
        OptionSymbolsResponse body = response.getBody() == null ? new OptionSymbolsResponse() : response.getBody();
        logger.info("Market Pulse option symbols API returned {} symbol(s)", body.getSymbols().size());
        return body;
    }

    public OptionExpiryDatesResponse getOptionExpiryDates(String symbol) {
        String url = marketPulseBaseUrl + "/options/expiry-dates";
        logger.info("Calling Market Pulse option expiry API for symbol={}: {}", symbol, url);
        Map<String, String> payload = new HashMap<>();
        payload.put("symbol", symbol);
        ResponseEntity<OptionExpiryDatesResponse> response = restTemplate.postForEntity(
                url,
                buildJsonRequest(payload),
                OptionExpiryDatesResponse.class
        );
        OptionExpiryDatesResponse body = response.getBody() == null ? new OptionExpiryDatesResponse() : response.getBody();
        logger.info(
                "Market Pulse option expiry API returned {} expiry date(s) for symbol={}",
                body.getExpiryDates().size(),
                symbol
        );
        return body;
    }

    public OptionHistoryResponse getOptionHistory(String symbol, String expiry, String optionType) {
        String url = marketPulseBaseUrl + "/options/history";
        logger.info(
                "Calling Market Pulse option history API for symbol={}, expiry={}, optionType={}: {}",
                symbol,
                expiry,
                optionType,
                url
        );
        Map<String, String> payload = new HashMap<>();
        payload.put("symbol", symbol);
        payload.put("expiry", expiry);
        payload.put("option_type", optionType);
        ResponseEntity<OptionHistoryResponse> response = restTemplate.postForEntity(
                url,
                buildJsonRequest(payload),
                OptionHistoryResponse.class
        );
        OptionHistoryResponse body = response.getBody() == null ? new OptionHistoryResponse() : response.getBody();
        logger.info(
                "Market Pulse option history API returned {} strike(s) for symbol={}, expiry={}, optionType={}",
                body.getStrikes().size(),
                symbol,
                expiry,
                optionType
        );
        return body;
    }

    public OptionParquetCombineResponse combineExpiredOptionParquetFiles() {
        return combineExpiredOptionParquetFiles(null);
    }

    public OptionParquetCombineResponse combineExpiredOptionParquetFiles(List<String> symbols) {
        String url = marketPulseBaseUrl + "/options/combine-expired-parquet";
        logger.info("Calling Market Pulse combine expired option parquet API: {}", url);
        ResponseEntity<OptionParquetCombineResponse> response = symbols == null
                ? restTemplate.getForEntity(url, OptionParquetCombineResponse.class)
                : restTemplate.postForEntity(url,
                        buildAuthorizedJsonRequest(symbols, authTokenService.issueSystemToken("symbols")),
                        OptionParquetCombineResponse.class);
        OptionParquetCombineResponse body = response.getBody() == null ? new OptionParquetCombineResponse() : response.getBody();
        logger.info("Market Pulse combine expired option parquet API combined {} expiry/type folder(s)",
                body.getCombinedCount());
        return body;
    }

    public FearGreedIndexResponse getFearGreedIndex() {
        return getFearGreedIndex(false);
    }

    public FearGreedIndexResponse getFearGreedIndex(boolean current) {
        String url = marketPulseBaseUrl + "/fear-greed-index?update_file=false";
        if (current) {
            url += "&current=true";
        }
        FearGreedIndexResponse reading;
        try {
            RestTemplate client = buildRestTemplateWithTimeouts(Duration.ofSeconds(5), Duration.ofSeconds(25));
            reading = client.getForObject(url, FearGreedIndexResponse.class);
        } catch (RestClientException exc) {
            throw new ResponseStatusException(HttpStatus.BAD_GATEWAY, "Unable to fetch the Fear & Greed Index", exc);
        }
        if (reading == null || reading.tradeDate() == null || reading.score() == null
                || reading.score().signum() < 0 || reading.score().compareTo(BigDecimal.valueOf(100)) > 0) {
            throw new ResponseStatusException(HttpStatus.BAD_GATEWAY, "Market Pulse returned an invalid Fear & Greed reading");
        }
        return reading;
    }

    public JsonNode getJobSymbols(String jobType, User admin) {
        return restTemplate.exchange(marketPulseBaseUrl + "/admin/job-symbols/{jobType}", HttpMethod.GET,
                buildAuthorizedJsonRequest(null, admin, "symbols"), JsonNode.class, jobType).getBody();
    }

    public JsonNode saveJobSymbols(String jobType, Map<String, JobSymbolEdit> edits, User admin) {
        return restTemplate.exchange(marketPulseBaseUrl + "/admin/job-symbols/{jobType}", HttpMethod.PUT,
                buildAuthorizedJsonRequest(edits, admin, "symbols"), JsonNode.class, jobType).getBody();
    }

    public List<String> getTrackedNewsSymbols() {
        RestTemplate client = buildRestTemplateWithTimeouts(Duration.ofSeconds(10), Duration.ofSeconds(30));
        String[] symbols = client.exchange(marketPulseBaseUrl + "/news/symbols", HttpMethod.GET,
                buildAuthorizedJsonRequest(null, authTokenService.issueSystemToken("llm")),
                String[].class).getBody();
        if (symbols == null) {
            throw new IllegalStateException("Market Pulse returned no symbol list");
        }
        return Arrays.asList(symbols);
    }

    public StockNewsSummaryResponse getTrackedStockNewsSummary() {
        return getStockNewsSummary(Map.of("routing", newsRoute()));
    }

    public Route newsRoute() {
        return preferences.get("stock_news");
    }

    public StockNewsSummaryResponse getStockNewsSummary(List<String> symbols, String reportingDate, Route route) {
        return getStockNewsSummary(Map.of("symbols", symbols, "reporting_date", reportingDate,
                "routing", route == null ? newsRoute() : route.forNews()));
    }

    private StockNewsSummaryResponse getStockNewsSummary(Map<String, Object> payload) {
        String url = marketPulseBaseUrl + "/news/stock-summary";
        logger.info("Calling Market Pulse stock news summary API: {}", url);
        RestTemplate longTimeoutRestTemplate = buildRestTemplateWithTimeouts(Duration.ofSeconds(10), Duration.ofMinutes(46));
        ResponseEntity<StockNewsSummaryResponse> response = longTimeoutRestTemplate.postForEntity(
                url,
                buildAuthorizedJsonRequest(payload, authTokenService.issueSystemToken("llm")),
                StockNewsSummaryResponse.class
        );
        StockNewsSummaryResponse body = response.getBody() == null ? new StockNewsSummaryResponse() : response.getBody();
        logger.info("Market Pulse stock news summary API returned {} symbol summary item(s)", body.getSummaries().size());
        return body;
    }

    public JsonNode llmModels(User user) {
        return restTemplate.exchange(marketPulseBaseUrl + "/llm/models", HttpMethod.GET,
                buildAuthorizedJsonRequest(null, user, "llm"), JsonNode.class).getBody();
    }

    public JsonNode llmUsage(User user, String period) {
        return restTemplate.exchange(marketPulseBaseUrl + "/llm/usage?period={period}", HttpMethod.GET,
                buildAuthorizedJsonRequest(null, user, "llm"), JsonNode.class, period).getBody();
    }

    public void streamChat(LlmChatRequest request, User user, OutputStream output) {
        RestTemplate client = buildRestTemplateWithTimeouts(Duration.ofSeconds(10), Duration.ofSeconds(240));
        HttpEntity<LlmChatRequest> body = buildAuthorizedJsonRequest(request, user, "llm");
        client.execute(marketPulseBaseUrl + "/llm/chat/stream", HttpMethod.POST,
                client.httpEntityCallback(body), response -> {
                    byte[] bytes = new byte[8192];
                    // Close the upstream stream promptly when the browser stops reading.
                    try (var input = response.getBody()) {
                        for (int n; (n = input.read(bytes)) != -1;) {
                            output.write(bytes, 0, n);
                            output.flush();
                        }
                    }
                    return null;
                });
    }

    public LlmChatResponse chatWithLlm(LlmChatRequest request, User user) {
        return chatWithLlm(request, user, Duration.ofSeconds(240));
    }

    public LlmChatResponse chatWithLlm(LlmChatRequest request, User user, Duration readTimeout) {
        String url = marketPulseBaseUrl + "/llm/chat";
        logger.info("Calling Market Pulse LLM chat API: {}", url);
        RestTemplate llmTimeoutRestTemplate = buildRestTemplateWithTimeouts(Duration.ofSeconds(10), readTimeout);
        ResponseEntity<LlmChatResponse> response = llmTimeoutRestTemplate.postForEntity(
                url,
                buildAuthorizedJsonRequest(request, user, "llm"),
                LlmChatResponse.class
        );
        return response.getBody() == null ? new LlmChatResponse("") : response.getBody();
    }

    public GenerateRecordLabelsResponse generateRecordLabels(GenerateRecordLabelsRequest request, User user) {
        String url = marketPulseBaseUrl + "/llm/record-labels";
        // Market Pulse allows 250 seconds including fallback and a label correction.
        RestTemplate llmTimeoutRestTemplate = buildRestTemplateWithTimeouts(Duration.ofSeconds(10), Duration.ofSeconds(270));
        ObjectNode payload = objectMapper.valueToTree(request);
        payload.set("routing", objectMapper.valueToTree(preferences.get("record_labels")));
        ResponseEntity<GenerateRecordLabelsResponse> response = llmTimeoutRestTemplate.postForEntity(
                url,
                buildAuthorizedJsonRequest(payload, user, "llm"),
                GenerateRecordLabelsResponse.class
        );
        return response.getBody() == null ? new GenerateRecordLabelsResponse(List.of()) : response.getBody();
    }

    public ChatRecordDraftResponse createChatRecordDraft(List<LlmChatMessage> messages, User user) {
        String url = marketPulseBaseUrl + "/llm/chat-record";
        RestTemplate llmTimeoutRestTemplate = buildRestTemplateWithTimeouts(Duration.ofSeconds(10), Duration.ofMinutes(8));
        ResponseEntity<ChatRecordDraftResponse> response = llmTimeoutRestTemplate.postForEntity(
                url,
                buildAuthorizedJsonRequest(Map.of("messages", messages == null ? List.of() : messages,
                        "routing", preferences.get("chat_record")), user, "llm"),
                ChatRecordDraftResponse.class
        );
        if (response.getBody() == null) {
            throw new IllegalStateException("Market Pulse returned an empty chat-record draft");
        }
        return response.getBody();
    }

    public Map<String, Object> getLlmHealth() {
        String url = marketPulseBaseUrl + "/llm/health?model={model}";
        // Market Pulse checks local models serially within its 50-second deadline.
        RestTemplate client = buildRestTemplateWithTimeouts(Duration.ofSeconds(5), Duration.ofSeconds(60));
        ResponseEntity<Map<String, Object>> response = client.exchange(
                url,
                HttpMethod.GET,
                buildAuthorizedJsonRequest(null, authTokenService.issueSystemToken("llm")),
                new ParameterizedTypeReference<>() {}, preferences.get("health").primary()
        );
        return response.getBody() == null ? Map.of("available", false) : response.getBody();
    }

    private HttpEntity<Map<String, List<String>>> buildSymbolsRequest(List<String> symbols) {
        Map<String, List<String>> body = new HashMap<>();
        body.put("symbols", symbols);

        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.APPLICATION_JSON);

        return new HttpEntity<>(body, headers);
    }

    private <T> HttpEntity<T> buildJsonRequest(T body) {
        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.APPLICATION_JSON);
        return new HttpEntity<>(body, headers);
    }

    private <T> HttpEntity<T> buildAuthorizedJsonRequest(T body, User user, String scope) {
        return buildAuthorizedJsonRequest(body, authTokenService.issueForUser(user, scope));
    }

    private <T> HttpEntity<T> buildAuthorizedJsonRequest(T body, String token) {
        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.APPLICATION_JSON);
        headers.setBearerAuth(token);
        return new HttpEntity<>(body, headers);
    }

    public List<String> formatSymbolList(List<String> symbolsList) {
        return symbolsList.stream()
                .filter(StringUtils::isNotBlank)
                .map(sym -> sym.trim().toUpperCase(Locale.ROOT))
                .distinct()
                .toList();
    }

    private RestTemplate buildRestTemplateWithTimeouts(Duration connectTimeout, Duration readTimeout) {
        return restTemplateBuilder
                .setConnectTimeout(connectTimeout)
                .setReadTimeout(readTimeout)
                .build();
    }
}
