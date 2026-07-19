package com.yipeng.recorder.job;

import com.yipeng.recorder.service.MarketPulseApiService;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Objects;

@Component
public class LlmHealthCheckJobHandler implements JobHandler {

    private final MarketPulseApiService marketPulseApiService;

    public LlmHealthCheckJobHandler(MarketPulseApiService marketPulseApiService) {
        this.marketPulseApiService = marketPulseApiService;
    }

    @Override
    public String jobType() {
        return JobType.LLM_HEALTH_CHECK;
    }

    @Override
    public JobResult run(JobContext context) {
        long started = System.currentTimeMillis();
        Map<String, Object> response = marketPulseApiService.getLlmHealth();
        long latencyMs = System.currentTimeMillis() - started;
        boolean available = Boolean.TRUE.equals(response.get("available"));
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("latencyMs", latencyMs);
        details.put("available", available);
        details.put("selectedProvider", Objects.toString(response.get("selected_provider"), ""));
        details.put("selectedModel", Objects.toString(response.get("selected_model"), ""));
        if (!available) {
            throw new JobCheckException("LLM health check failed: no provider is available.", details);
        }
        return JobResult.of("LLM health check completed.", details);
    }
}
