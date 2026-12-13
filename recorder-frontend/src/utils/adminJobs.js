export const DATA_UPDATE_JOB_TYPES = [
  'STOCK_OPTION_DATA_UPDATE',
  'STOCK_DAILY_HISTORY_UPDATE',
  'STOCK_AFTER_CLOSE_REFRESH',
  'MARKET_NEWS_SUMMARY_RECORD',
  'COMBINE_EXPIRED_OPTION_PARQUET'
]

export const JOB_TYPE_LABELS = {
  MARKET_PULSE_HEALTH_CHECK: 'Market Pulse health check',
  LLM_HEALTH_CHECK: 'LLM health check',
  STOCK_DATA_FRESHNESS_CHECK: 'Stock data freshness check',
  OPTION_DATA_FRESHNESS_CHECK: 'Option data freshness check',
  QDRANT_CONSISTENCY_CHECK: 'Qdrant consistency check',
  QDRANT_DATAFIX: 'Qdrant datafix',
  STOCK_OPTION_DATA_UPDATE: 'Update day time option data',
  STOCK_DAILY_HISTORY_UPDATE: 'Update stock daily history',
  STOCK_AFTER_CLOSE_REFRESH: 'After-close stock data refresh',
  MARKET_NEWS_SUMMARY_RECORD: 'Update market news summary',
  COMBINE_EXPIRED_OPTION_PARQUET: 'Combine expired option parquet files',
  SERVER_STATUS_EMAIL: 'Server status email',
  JOB_EXECUTION_CLEANUP: 'Job execution cleanup'
}
