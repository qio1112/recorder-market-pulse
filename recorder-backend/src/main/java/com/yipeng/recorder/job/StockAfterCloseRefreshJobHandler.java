package com.yipeng.recorder.job;

import com.yipeng.recorder.service.CronService;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

@Component
public class StockAfterCloseRefreshJobHandler implements JobHandler {

    private final CronService cronService;
    private final FearGreedStockJobStep fearGreedStep;

    public StockAfterCloseRefreshJobHandler(CronService cronService, FearGreedStockJobStep fearGreedStep) {
        this.cronService = cronService;
        this.fearGreedStep = fearGreedStep;
    }

    @Override
    public String jobType() {
        return JobType.STOCK_AFTER_CLOSE_REFRESH;
    }

    @Override
    public JobResult run(JobContext context) {
        String timeName = getStringParam(context, "timeName", "manual");
        CronService.StockJobResult optionResult = cronService.updateStockOptionDataJob(timeName, context.symbols("option"));
        CronService.StockJobResult historyResult = cronService.updateStockDailyHistory(timeName, context.symbols("stock"));
        List<CronService.StockJobResult> emailResults = new ArrayList<>(List.of(optionResult, historyResult));
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("timeName", timeName);
        details.put("optionDataDetail", optionResult.detail());
        details.put("dailyHistoryDetail", historyResult.detail());
        details.put("dailyHistory", historyResult.details());
        CronService.StockJobResult fearGreedResult = fearGreedStep.run(context);
        if (fearGreedResult != null) {
            emailResults.add(fearGreedResult);
            details.put("fearGreed", fearGreedResult.details());
        }
        cronService.sendStockJobEmail(timeName, emailResults);
        return JobResult.of(
                "Stock after-close refresh completed. " + historyResult.detail(),
                details
        );
    }

    private String getStringParam(JobContext context, String key, String defaultValue) {
        Object value = context.parameters().get(key);
        return value == null ? defaultValue : value.toString();
    }
}
