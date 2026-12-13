package com.yipeng.recorder.job;

import com.yipeng.recorder.service.CronService;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.Map;

@Component
public class StockDailyHistoryUpdateJobHandler implements JobHandler {

    private final CronService cronService;

    public StockDailyHistoryUpdateJobHandler(CronService cronService) {
        this.cronService = cronService;
    }

    @Override
    public String jobType() {
        return JobType.STOCK_DAILY_HISTORY_UPDATE;
    }

    @Override
    public JobResult run(JobContext context) {
        String timeName = getStringParam(context, "timeName", "manual");
        CronService.StockJobResult result = cronService.updateStockDailyHistory(timeName, context.symbols("stock"));
        cronService.sendStockJobEmail(timeName, java.util.List.of(result));
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("timeName", timeName);
        details.put("detail", result.detail());
        details.put("dailyHistory", result.details());
        return JobResult.of(result.detail(), details);
    }

    private String getStringParam(JobContext context, String key, String defaultValue) {
        Object value = context.parameters().get(key);
        return value == null ? defaultValue : value.toString();
    }
}
