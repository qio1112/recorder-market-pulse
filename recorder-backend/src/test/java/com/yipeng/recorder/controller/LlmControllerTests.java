package com.yipeng.recorder.controller;

import com.yipeng.recorder.exception.ForbiddenException;
import com.yipeng.recorder.model.User;
import com.yipeng.recorder.request.GenerateRecordLabelsRequest;
import com.yipeng.recorder.request.LlmChatMessage;
import com.yipeng.recorder.request.LlmChatRequest;
import com.yipeng.recorder.request.SaveLlmChatRecordRequest;
import com.yipeng.recorder.response.GenerateRecordLabelsResponse;
import com.yipeng.recorder.response.LlmChatResponse;
import com.yipeng.recorder.service.LlmRecordPersistenceService;
import com.yipeng.recorder.service.MarketPulseApiService;
import com.yipeng.recorder.service.UserService;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;
import org.springframework.mock.web.MockHttpServletResponse;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class LlmControllerTests {

    @Test
    void chatRequestDefaultsRelatedRecordsToFalse() {
        assertFalse(new LlmChatRequest().getIncludeRelatedRecords());
    }

    @Test
    void nonAdminUserIsForbidden() {
        UserService users = mock(UserService.class);
        when(users.findUserFromAuthentication()).thenReturn(new User());

        var api = controller(users, mock(MarketPulseApiService.class), mock(LlmRecordPersistenceService.class));
        assertThrows(ForbiddenException.class, () -> api.chat(chatRequest()));
        assertThrows(ForbiddenException.class, () -> api.stream(chatRequest(), new MockHttpServletResponse()));
        assertThrows(ForbiddenException.class, api::settings);
        assertThrows(ForbiddenException.class, api::models);
        assertThrows(ForbiddenException.class, () -> api.saveSettings(Map.of()));
        assertThrows(ForbiddenException.class, () -> api.usage("month"));
        assertThrows(ForbiddenException.class, () -> api.generateRecordLabels(new GenerateRecordLabelsRequest()));
        assertThrows(ForbiddenException.class, () -> api.saveChatAsRecord(new SaveLlmChatRecordRequest()));
    }

    @Test
    void chatDelegatesAuthenticatedRequestToMarketPulse() {
        UserService users = mock(UserService.class);
        MarketPulseApiService marketPulse = mock(MarketPulseApiService.class);
        User admin = adminUser();
        LlmChatRequest request = chatRequest();
        LlmChatResponse llmResponse = new LlmChatResponse("answer");
        llmResponse.setProvider("lmstudio");
        llmResponse.setModel("local-model");
        when(users.findUserFromAuthentication()).thenReturn(admin);
        when(marketPulse.chatWithLlm(request, admin)).thenReturn(llmResponse);

        var response = controller(users, marketPulse, mock(LlmRecordPersistenceService.class)).chat(request);

        assertEquals("answer", response.getBody().getReply());
        assertEquals("lmstudio", response.getBody().getProvider());
        assertEquals("local-model", response.getBody().getModel());
        verify(marketPulse).chatWithLlm(request, admin);
    }

    @Test
    void labelsDelegateWithoutJavaLlmProcessing() {
        UserService users = mock(UserService.class);
        MarketPulseApiService marketPulse = mock(MarketPulseApiService.class);
        User admin = adminUser();
        GenerateRecordLabelsRequest request = new GenerateRecordLabelsRequest();
        when(users.findUserFromAuthentication()).thenReturn(admin);
        when(marketPulse.generateRecordLabels(request, admin))
                .thenReturn(new GenerateRecordLabelsResponse(List.of("AAPL")));

        var response = controller(users, marketPulse, mock(LlmRecordPersistenceService.class))
                .generateRecordLabels(request);

        assertEquals(List.of("AAPL"), response.getBody().getLabels());
    }

    @Test
    void chatRecordStartsThinPersistenceHandoff() {
        UserService users = mock(UserService.class);
        LlmRecordPersistenceService persistence = mock(LlmRecordPersistenceService.class);
        User admin = adminUser();
        SaveLlmChatRecordRequest request = new SaveLlmChatRecordRequest();
        request.setMessages(List.of(new LlmChatMessage("user", "hello")));
        when(users.findUserFromAuthentication()).thenReturn(admin);

        var response = controller(users, mock(MarketPulseApiService.class), persistence)
                .saveChatAsRecord(request);

        assertEquals(202, response.getStatusCode().value());
        verify(persistence).createChatRecordAsync(request.getMessages(), false, admin);
    }

    private LlmController controller(UserService users, MarketPulseApiService marketPulse,
                                     LlmRecordPersistenceService persistence) {
        return new LlmController(users, marketPulse, persistence, null);
    }

    private LlmChatRequest chatRequest() {
        LlmChatRequest request = new LlmChatRequest();
        request.setChatMode("RECORD_AGENT");
        request.setMessages(List.of(new LlmChatMessage("user", "hello")));
        return request;
    }

    private User adminUser() {
        User user = mock(User.class);
        when(user.isAdmin()).thenReturn(true);
        when(user.getId()).thenReturn(7L);
        when(user.getUsername()).thenReturn("admin");
        return user;
    }
}
