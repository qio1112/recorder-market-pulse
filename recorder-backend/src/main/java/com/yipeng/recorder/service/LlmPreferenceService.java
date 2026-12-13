package com.yipeng.recorder.service;

import com.yipeng.recorder.exception.InvalidRequestException;
import com.yipeng.recorder.model.LlmPreference;
import com.yipeng.recorder.model.LlmPreference.Route;
import com.yipeng.recorder.repository.LlmPreferenceRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

@Service
public class LlmPreferenceService {
    private static final List<String> SERVICES = List.of("stock_news", "record_labels", "chat_record", "health");
    private static final Set<String> SEARCH_MODELS = Set.of("gpt-6-luna", "gpt-6.2-sol");
    private final LlmPreferenceRepository repository;

    public LlmPreferenceService(LlmPreferenceRepository repository) {
        this.repository = repository;
    }

    public Route get(String service) {
        Route route = repository.findById(service).map(LlmPreference::route).orElse(
                "health".equals(service) ? Route.ALL_PROBES : Route.DEFAULT);
        return "stock_news".equals(service) ? route.forNews() : route;
    }

    @Transactional(readOnly = true)
    public Map<String, Route> settings() {
        Map<String, Route> result = new LinkedHashMap<>();
        SERVICES.forEach(key -> result.put(key, get(key)));
        return result;
    }

    private static void validateNews(Route route, Set<String> models) {
        var budget = route.monthlyBudgetUsd();
        if (budget == null || budget.signum() < 0 || budget.scale() > 2
                || budget.compareTo(new BigDecimal("999999.99")) > 0) {
            throw new InvalidRequestException("Enter a monthly news limit from 0 to 999999.99 USD.");
        }
        if ("searxng".equals(route.searchProvider()) && route.supplementalModel() == null) return;
        if (!"combined".equals(route.searchProvider()) || route.supplementalModel() == null
                || !SEARCH_MODELS.contains(route.supplementalModel()) || !models.contains(route.supplementalModel())) {
            throw new InvalidRequestException("Choose SearXNG alone or supplement it with Luna or Sol.");
        }
    }

    @Transactional
    public Map<String, Route> save(Map<String, Route> settings, Set<String> models) {
        if (!settings.keySet().equals(Set.copyOf(SERVICES))) {
            throw new InvalidRequestException("Supply a model for each LLM service.");
        }
        settings.forEach((key, route) -> {
            if (route == null) throw new InvalidRequestException("Missing model settings for " + key);
            if ("stock_news".equals(key)) {
                validateNews(route, models);
            } else if (route.searchProvider() != null || route.monthlyBudgetUsd() != null
                    || route.supplementalModel() != null) {
                throw new InvalidRequestException("Search settings apply only to daily news.");
            }
            if ("health".equals(key)) {
                if (Route.ALL_PROBES.equals(route)) return;
                if (!"none".equals(route.fallback())) {
                    throw new InvalidRequestException("Health checks do not use fallback models.");
                }
            }
            if (route.primary() == null || route.fallback() == null
                    || !models.contains(route.primary()) || route.primary().equals(route.fallback())
                    || !(Set.of("none", "auto").contains(route.fallback()) || models.contains(route.fallback()))) {
                throw new InvalidRequestException("Invalid model selection for " + key);
            }
        });
        repository.saveAll(SERVICES.stream().map(key -> new LlmPreference(key, settings.get(key))).toList());
        return settings;
    }
}
