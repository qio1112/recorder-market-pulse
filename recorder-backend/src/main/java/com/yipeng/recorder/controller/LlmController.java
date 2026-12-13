package com.yipeng.recorder.controller;

import com.fasterxml.jackson.databind.JsonNode;
import com.yipeng.recorder.exception.ForbiddenException;
import com.yipeng.recorder.exception.InvalidRequestException;
import com.yipeng.recorder.model.LlmPreference.Route;
import com.yipeng.recorder.service.LlmPreferenceService;
import com.yipeng.recorder.model.User;
import com.yipeng.recorder.request.GenerateRecordLabelsRequest;
import com.yipeng.recorder.request.LlmChatRequest;
import com.yipeng.recorder.request.SaveLlmChatRecordRequest;
import com.yipeng.recorder.response.GenerateRecordLabelsResponse;
import com.yipeng.recorder.response.LlmChatResponse;
import com.yipeng.recorder.response.SaveLlmChatRecordResponse;
import com.yipeng.recorder.service.LlmRecordPersistenceService;
import com.yipeng.recorder.service.MarketPulseApiService;
import com.yipeng.recorder.service.UserService;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;

@RestController
@RequestMapping("/api/llm")
public class LlmController {

    private final UserService userService;
    private final LlmPreferenceService preferences;
    private final MarketPulseApiService marketPulseApiService;
    private final LlmRecordPersistenceService llmRecordPersistenceService;

    public LlmController(UserService userService,
                         MarketPulseApiService marketPulseApiService,
                         LlmRecordPersistenceService llmRecordPersistenceService,
                         LlmPreferenceService preferences) {
        this.preferences = preferences;
        this.userService = userService;
        this.marketPulseApiService = marketPulseApiService;
        this.llmRecordPersistenceService = llmRecordPersistenceService;
    }

    private User requireAdmin() {
        User user = userService.findUserFromAuthentication();
        if (user == null || !user.isAdmin()) throw new ForbiddenException();
        return user;
    }

    @GetMapping("/models")
    public JsonNode models() {
        return marketPulseApiService.llmModels(requireAdmin());
    }

    @GetMapping("/settings")
    public Map<String, Route> settings() {
        requireAdmin();
        return preferences.settings();
    }

    @PutMapping("/settings")
    public Map<String, Route> saveSettings(@RequestBody Map<String, Route> settings) {
        Set<String> ids = new HashSet<>();
        models().forEach(model -> ids.add(model.path("id").asText()));
        return preferences.save(settings, ids);
    }

    @GetMapping("/usage")
    public JsonNode usage(@RequestParam(defaultValue = "month", name = "period") String period) {
        User admin = requireAdmin();
        if (!Set.of("month", "1", "7", "30").contains(period)) throw new InvalidRequestException("Invalid period");
        return marketPulseApiService.llmUsage(admin, period);
    }

    @PostMapping(value = "/chat/stream", produces = "application/x-ndjson")
    public void stream(@RequestBody LlmChatRequest request, HttpServletResponse response) throws IOException {
        User admin = requireAdmin();
        response.setContentType("application/x-ndjson");
        response.setHeader("Cache-Control", "no-store");
        response.setHeader("X-Accel-Buffering", "no");
        marketPulseApiService.streamChat(request, admin, response.getOutputStream());
    }

    @PostMapping("/chat")
    public ResponseEntity<LlmChatResponse> chat(@RequestBody LlmChatRequest request) {
        User user = requireAdmin();
        return ResponseEntity.ok(marketPulseApiService.chatWithLlm(request, user));
    }

    @PostMapping("/record-labels")
    public ResponseEntity<GenerateRecordLabelsResponse> generateRecordLabels(@RequestBody GenerateRecordLabelsRequest request) {
        User user = requireAdmin();
        return ResponseEntity.ok(marketPulseApiService.generateRecordLabels(request, user));
    }

    @PostMapping("/chat-record")
    public ResponseEntity<SaveLlmChatRecordResponse> saveChatAsRecord(@RequestBody SaveLlmChatRecordRequest request) {
        User user = requireAdmin();
        llmRecordPersistenceService.createChatRecordAsync(request.getMessages(), request.isPublic(), user);
        return ResponseEntity.accepted().body(new SaveLlmChatRecordResponse(
                "started",
                "LLM chat record creation started."
        ));
    }
}
