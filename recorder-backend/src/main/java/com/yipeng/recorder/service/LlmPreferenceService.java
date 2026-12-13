package com.yipeng.recorder.service;

import com.yipeng.recorder.exception.InvalidRequestException;
import com.yipeng.recorder.model.LlmPreference;
import com.yipeng.recorder.model.LlmPreference.Route;
import com.yipeng.recorder.repository.LlmPreferenceRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

@Service
public class LlmPreferenceService {
    private static final List<String> SERVICES = List.of("stock_news", "record_labels", "chat_record", "health");
    private final LlmPreferenceRepository repository;

    public LlmPreferenceService(LlmPreferenceRepository repository) {
        this.repository = repository;
    }

    public Route get(String service) {
        return repository.findById(service).map(LlmPreference::route).orElse(
                "health".equals(service) ? Route.ALL_PROBES : Route.DEFAULT);
    }

    @Transactional(readOnly = true)
    public Map<String, Route> settings() {
        Map<String, Route> result = new LinkedHashMap<>();
        SERVICES.forEach(key -> result.put(key, get(key)));
        return result;
    }

    @Transactional
    public Map<String, Route> save(Map<String, Route> settings, Set<String> models) {
        if (!settings.keySet().equals(Set.copyOf(SERVICES))) {
            throw new InvalidRequestException("Supply a model for each LLM service.");
        }
        settings.forEach((key, route) -> {
            if ("health".equals(key)) {
                if (Route.ALL_PROBES.equals(route)) return;
                if (route == null || !"none".equals(route.fallback())) {
                    throw new InvalidRequestException("Health checks do not use fallback models.");
                }
            }
            if (route == null || route.primary() == null || route.fallback() == null
                    || !models.contains(route.primary()) || route.primary().equals(route.fallback())
                    || !(Set.of("none", "auto").contains(route.fallback()) || models.contains(route.fallback()))) {
                throw new InvalidRequestException("Invalid model selection for " + key);
            }
        });
        repository.saveAll(SERVICES.stream().map(key -> new LlmPreference(key, settings.get(key))).toList());
        return settings;
    }
}
