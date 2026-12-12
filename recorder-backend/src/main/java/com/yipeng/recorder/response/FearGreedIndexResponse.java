package com.yipeng.recorder.response;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.fasterxml.jackson.annotation.JsonProperty;

import java.math.BigDecimal;
import java.time.LocalDate;

@JsonIgnoreProperties(ignoreUnknown = true)
public record FearGreedIndexResponse(
        @JsonProperty("trade_date") LocalDate tradeDate,
        BigDecimal score
) {
}
