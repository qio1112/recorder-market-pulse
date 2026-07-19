package com.yipeng.recorder.controller;

import com.yipeng.recorder.exception.ForbiddenException;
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

@RestController
@RequestMapping("/api/llm")
public class LlmController {

    private final UserService userService;
    private final MarketPulseApiService marketPulseApiService;
    private final LlmRecordPersistenceService llmRecordPersistenceService;

    public LlmController(UserService userService,
                         MarketPulseApiService marketPulseApiService,
                         LlmRecordPersistenceService llmRecordPersistenceService) {
        this.userService = userService;
        this.marketPulseApiService = marketPulseApiService;
        this.llmRecordPersistenceService = llmRecordPersistenceService;
    }

    @PostMapping("/chat")
    public ResponseEntity<LlmChatResponse> chat(@RequestBody LlmChatRequest request) {
        User user = userService.findUserFromAuthentication();
        if (user == null || !user.isAdmin()) {
            throw new ForbiddenException();
        }
        return ResponseEntity.ok(marketPulseApiService.chatWithLlm(request, user));
    }

    @PostMapping("/record-labels")
    public ResponseEntity<GenerateRecordLabelsResponse> generateRecordLabels(@RequestBody GenerateRecordLabelsRequest request) {
        User user = userService.findUserFromAuthentication();
        if (user == null || !user.isAdmin()) {
            throw new ForbiddenException();
        }
        return ResponseEntity.ok(marketPulseApiService.generateRecordLabels(request, user));
    }

    @PostMapping("/chat-record")
    public ResponseEntity<SaveLlmChatRecordResponse> saveChatAsRecord(@RequestBody SaveLlmChatRecordRequest request) {
        User user = userService.findUserFromAuthentication();
        if (user == null || !user.isAdmin()) {
            throw new ForbiddenException();
        }
        llmRecordPersistenceService.createChatRecordAsync(request.getMessages(), request.isPublic(), user);
        return ResponseEntity.accepted().body(new SaveLlmChatRecordResponse(
                "started",
                "LLM chat record creation started."
        ));
    }
}
