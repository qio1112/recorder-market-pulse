package com.yipeng.recorder.job;

import com.yipeng.recorder.model.JobExecution;
import com.yipeng.recorder.model.ScheduledJobConfig;
import com.yipeng.recorder.model.User;
import com.yipeng.recorder.utils.JobTriggerType;

import java.util.List;
import java.util.Map;

public record JobContext(
        ScheduledJobConfig config,
        JobExecution execution,
        Map<String, Object> parameters,
        JobTriggerType triggerType,
        User triggeredBy
) {
    // Null uses the scheduled default. An explicit empty list skips this part of a combined job.
    public List<String> symbols(String key) {
        if (!(parameters.get("runSymbols") instanceof Map<?, ?> selections)) {
            return null;
        }
        if (!(selections.get(key) instanceof List<?> values)) {
            throw new IllegalArgumentException("Missing symbol selection for " + key);
        }
        return values.stream().map(String.class::cast).toList();
    }
}
