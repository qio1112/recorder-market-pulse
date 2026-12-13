package com.yipeng.recorder.model;

import com.fasterxml.jackson.annotation.JsonInclude;
import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.math.BigDecimal;

@Entity
@Table(name = "llm_preference")
public class LlmPreference {
    @Id
    private String serviceKey;
    @Column(nullable = false)
    private String primaryModel;
    @Column(nullable = false)
    private String fallbackModel;
    private String searchProvider;
    private String supplementalModel;
    @Column(precision = 8, scale = 2)
    private BigDecimal monthlyBudgetUsd;

    protected LlmPreference() {}

    public LlmPreference(String serviceKey, Route route) {
        this.serviceKey = serviceKey;
        this.primaryModel = route.primary();
        this.fallbackModel = route.fallback();
        this.searchProvider = route.searchProvider();
        this.supplementalModel = route.supplementalModel();
        this.monthlyBudgetUsd = route.monthlyBudgetUsd();
    }

    public Route route() {
        return new Route(primaryModel, fallbackModel, searchProvider, monthlyBudgetUsd, supplementalModel);
    }

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record Route(String primary, String fallback, String searchProvider, BigDecimal monthlyBudgetUsd,
                        String supplementalModel) {
        public Route(String primary, String fallback) {
            this(primary, fallback, null, null);
        }

        public Route(String primary, String fallback, String searchProvider, BigDecimal monthlyBudgetUsd) {
            this(primary, fallback, searchProvider, monthlyBudgetUsd, null);
        }

        public Route forNews() {
            // Saved settings and queued retries can still carry the former standalone mode.
            if ("openai".equals(searchProvider)) {
                return new Route("local", "none", "combined", monthlyBudgetUsd, primary);
            }
            if (searchProvider == null) {
                return DEFAULT.equals(this) ? NEWS : new Route(primary, fallback, "searxng", NEWS.monthlyBudgetUsd);
            }
            return this;
        }

        public static final Route DEFAULT = new Route("local", "auto");
        public static final Route NEWS = new Route("local", "none", "searxng", BigDecimal.TEN);
        public static final Route ALL_PROBES = new Route("all", "none");
    }
}
