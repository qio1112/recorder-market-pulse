package com.yipeng.recorder.model;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import jakarta.persistence.UniqueConstraint;
import org.hibernate.annotations.ColumnDefault;

import java.math.BigDecimal;
import java.time.LocalDate;

@Entity
@Table(
        name = "fear_greed_reading",
        uniqueConstraints = @UniqueConstraint(name = "uk_fear_greed_date_period", columnNames = {"trade_date", "market_period"})
)
public class FearGreedReading {

    public enum MarketPeriod {
        OPEN, NOON, CLOSE
    }

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "trade_date", nullable = false)
    private LocalDate tradeDate;

    @Enumerated(EnumType.STRING)
    @Column(name = "market_period", nullable = false, length = 5)
    @ColumnDefault("'CLOSE'")
    private MarketPeriod marketPeriod;

    @Column(nullable = false, precision = 11, scale = 8)
    private BigDecimal score;

    protected FearGreedReading() {
    }

    public LocalDate getTradeDate() {
        return tradeDate;
    }

    public BigDecimal getScore() {
        return score;
    }
}
