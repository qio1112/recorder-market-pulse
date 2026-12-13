package com.yipeng.recorder.job;

import com.yipeng.recorder.service.CronService;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

@Component
public class StockOptionDataUpdateJobHandler implements JobHandler {

    private final CronService cronService;
    private final FearGreedStockJobStep fearGreedStep;

    public StockOptionDataUpdateJobHandler(CronService cronService, FearGreedStockJobStep fearGreedStep) {
        this.cronService = cronService;
        this.fearGreedStep = fearGreedStep;
    }

    @Override
    public String jobType() {
        return JobType.STOCK_OPTION_DATA_UPDATE;
    }

    @Override
    public JobResult run(JobContext context) {
        String timeName = getStringParam(context, "timeName", "manual");
        CronService.StockJobResult result = cronService.updateStockOptionDataJob(timeName, context.symbols("option"));
        List<CronService.StockJobResult> emailResults = new ArrayList<>(List.of(result));
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("timeName", timeName);
        details.put("detail", result.detail());
        CronService.StockJobResult fearGreedResult = fearGreedStep.run(context);
        if (fearGreedResult != null) {
            emailResults.add(fearGreedResult);
            details.put("fearGreed", fearGreedResult.details());
        }
        cronService.sendStockJobEmail(timeName, emailResults);
        return JobResult.of(result.name(), details);
    }

    private String getStringParam(JobContext context, String key, String defaultValue) {
        Object value = context.parameters().get(key);
        return value == null ? defaultValue : value.toString();
    }
}
