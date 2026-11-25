package com.yipeng.recorder.job;

import com.yipeng.recorder.service.CronService;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.Map;

@Component
public class StockAfterCloseRefreshJobHandler implements JobHandler {

    private final CronService cronService;

    public StockAfterCloseRefreshJobHandler(CronService cronService) {
        this.cronService = cronService;
    }

    @Override
    public String jobType() {
        return JobType.STOCK_AFTER_CLOSE_REFRESH;
    }

    @Override
    public JobResult run(JobContext context) {
        String timeName = getStringParam(context, "timeName", "manual");
        CronService.StockJobResult optionResult = cronService.updateStockOptionDataJob(timeName);
        CronService.StockJobResult historyResult = cronService.updateStockDailyHistory(timeName);
        cronService.sendStockJobEmail(timeName, java.util.List.of(optionResult, historyResult));
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("timeName", timeName);
        details.put("optionDataDetail", optionResult.detail());
        details.put("dailyHistoryDetail", historyResult.detail());
        details.put("dailyHistory", historyResult.details());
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
