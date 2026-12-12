package com.yipeng.recorder.repository;

import com.yipeng.recorder.model.FearGreedReading;
import com.yipeng.recorder.model.FearGreedReading.MarketPeriod;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.List;

public interface FearGreedReadingRepository extends JpaRepository<FearGreedReading, Long> {

    List<FearGreedReading> findByMarketPeriodOrderByTradeDateAsc(MarketPeriod marketPeriod);

    @Transactional
    @Modifying
    @Query(value = """
            INSERT INTO fear_greed_reading (trade_date, market_period, score)
            VALUES (:tradeDate, :marketPeriod, :score)
            ON DUPLICATE KEY UPDATE score = :score
            """, nativeQuery = true)
    void upsert(@Param("tradeDate") LocalDate tradeDate, @Param("marketPeriod") String marketPeriod,
                @Param("score") BigDecimal score);
}
