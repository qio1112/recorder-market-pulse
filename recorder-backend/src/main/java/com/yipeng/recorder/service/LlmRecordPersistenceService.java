package com.yipeng.recorder.service;

import com.yipeng.recorder.model.Record;
import com.yipeng.recorder.model.User;
import com.yipeng.recorder.request.LlmChatMessage;
import com.yipeng.recorder.response.ChatRecordDraftResponse;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Async;
import org.springframework.stereotype.Service;

import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;

@Service
public class LlmRecordPersistenceService {

    private static final Logger logger = LoggerFactory.getLogger(LlmRecordPersistenceService.class);

    private final MarketPulseApiService marketPulseApiService;
    private final RecordService recordService;
    private final QdrantJobService qdrantJobService;

    public LlmRecordPersistenceService(MarketPulseApiService marketPulseApiService,
                                       RecordService recordService,
                                       QdrantJobService qdrantJobService) {
        this.marketPulseApiService = marketPulseApiService;
        this.recordService = recordService;
        this.qdrantJobService = qdrantJobService;
    }

    @Async
    public CompletableFuture<Void> createChatRecordAsync(List<LlmChatMessage> messages,
                                                          boolean isPublic,
                                                          User user) {
        try {
            ChatRecordDraftResponse draft = marketPulseApiService.createChatRecordDraft(messages, user);
            Record record = new Record(draft.getTitle(), user, draft.getSummary(), isPublic);
            Record saved = recordService.createRecord(
                    record,
                    Collections.emptyList(),
                    Collections.emptyList(),
                    draft.getLabels(),
                    user,
                    null,
                    isPublic,
                    Map.of("source", "llm_chat")
            );
            qdrantJobService.queueUpsert(saved);
            logger.info("Saved Market Pulse chat-record draft: recordId={}", saved.getId());
            return CompletableFuture.completedFuture(null);
        } catch (Exception e) {
            logger.error("Failed to create chat record from Market Pulse draft", e);
            return CompletableFuture.failedFuture(e);
        }
    }
}
