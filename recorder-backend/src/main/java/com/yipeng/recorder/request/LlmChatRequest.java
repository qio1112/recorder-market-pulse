package com.yipeng.recorder.request;

import java.util.ArrayList;
import java.util.List;

public class LlmChatRequest {

    private List<LlmChatMessage> messages = new ArrayList<>();
    private boolean includeRelatedRecords;
    private String chatMode;
    private String model;

    public String getModel() {
        return model;
    }

    public void setModel(String model) {
        this.model = model;
    }

    public List<LlmChatMessage> getMessages() {
        return messages;
    }

    public void setMessages(List<LlmChatMessage> messages) {
        this.messages = messages;
    }

    public boolean getIncludeRelatedRecords() {
        return includeRelatedRecords;
    }

    public void setIncludeRelatedRecords(boolean includeRelatedRecords) {
        this.includeRelatedRecords = includeRelatedRecords;
    }

    public String getChatMode() {
        return chatMode;
    }

    public void setChatMode(String chatMode) {
        this.chatMode = chatMode;
    }
}
