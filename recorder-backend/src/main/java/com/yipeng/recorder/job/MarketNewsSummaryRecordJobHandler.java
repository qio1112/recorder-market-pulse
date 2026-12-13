package com.yipeng.recorder.job;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.yipeng.recorder.service.CronService;
import com.yipeng.recorder.utils.JobTriggerType;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.time.ZonedDateTime;

@Component
public class MarketNewsSummaryRecordJobHandler implements JobHandler {

    private final CronService cronService;
    private final ObjectMapper mapper;

    public MarketNewsSummaryRecordJobHandler(CronService cronService, ObjectMapper mapper) {
        this.mapper = mapper;
        this.cronService = cronService;
    }

    @Override
    public String jobType() {
        return JobType.MARKET_NEWS_SUMMARY_RECORD;
    }

    @Override
    public JobResult run(JobContext context) {
        CronService.NewsPlan plan = context.triggerType() == JobTriggerType.RETRY && context.parameters().containsKey("newsPlan")
                ? mapper.convertValue(context.parameters().get("newsPlan"), CronService.NewsPlan.class)
                : cronService.planMarketNews(true, context.symbols("news"));
        Long configured = context.config().getMaxRuntimeSeconds();
        long limit = configured == null || configured <= 0 ? BuiltInJobDefinitions.MARKET_NEWS_RUNTIME_SECONDS : configured;
        long elapsed = Duration.between(context.execution().getStartedAt(), ZonedDateTime.now()).toSeconds();
        // Leave time for the final commit and retry bookkeeping before stale execution cleanup.
        cronService.createMarketNewsRecords(plan, limit - elapsed - Math.min(30, limit / 10));
        return JobResult.of("Market news summary records created: " + plan.completed().size(),
                plan.executionDetails());
    }
}
