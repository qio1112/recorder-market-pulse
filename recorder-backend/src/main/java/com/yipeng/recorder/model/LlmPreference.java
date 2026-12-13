package com.yipeng.recorder.model;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;

@Entity
@Table(name = "llm_preference")
public class LlmPreference {
    @Id
    private String serviceKey;
    @Column(nullable = false)
    private String primaryModel;
    @Column(nullable = false)
    private String fallbackModel;

    protected LlmPreference() {}

    public LlmPreference(String serviceKey, Route route) {
        this.serviceKey = serviceKey;
        this.primaryModel = route.primary();
        this.fallbackModel = route.fallback();
    }

    public Route route() {
        return new Route(primaryModel, fallbackModel);
    }

    public record Route(String primary, String fallback) {
        public static final Route DEFAULT = new Route("local", "auto");
        public static final Route ALL_PROBES = new Route("all", "none");
    }
}
