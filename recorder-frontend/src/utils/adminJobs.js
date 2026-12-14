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

// The same keys travel in the editor, scheduled file and job retry parameters.
const topicPrefix = 'topic:'
export function newsEntry(row) {
  return row.startsWith(topicPrefix)
    ? { type: 'topic', text: row.slice(topicPrefix.length) }
    : { type: 'symbol', text: row }
}

export function jobEntryKey(type, input) {
  const text = input.normalize('NFC').replace(/ +/g, ' ').replace(/^ | $/g, '')
  if (type === 'topic') {
    // Marks belong to many alphabets. Every word still needs a letter or digit.
    if (!/^[\p{L}\p{Nd}][\p{L}\p{M}\p{Nd}]*(?: [\p{L}\p{Nd}][\p{L}\p{M}\p{Nd}]*)*$/u.test(text)
      || Array.from(text).length > 300) {
      throw new Error('Enter a one-line topic of up to 300 characters using letters, numbers and spaces.')
    }
    return topicPrefix + text
  }
  if (!/^\^?[A-Za-z0-9][A-Za-z0-9.=^-]{0,29}$/.test(text)) {
    throw new Error('Enter one valid ticker, such as AAPL, BRK-B or ^SPX.')
  }
  return text.toUpperCase()
}

// Build both lists from the same draft so a rename or type change never
// detaches a checkbox from its row. Unchecked rows still need validation.
export function jobListEdit(file, rows, run) {
  const edit = { version: file.version, original: file.symbols, symbols: [], selected: [] }
  const seen = new Set()
  for (const [index, row] of rows.entries()) {
    let key
    try {
      key = jobEntryKey(row.type, row.text)
    } catch (error) {
      return { index, error: error.message }
    }
    if (seen.has(key.toLowerCase())) return { index, error: 'This entry is already in the list.' }
    seen.add(key.toLowerCase())
    edit.symbols.push(key)
    if (run && row.checked) edit.selected.push(key)
  }
  return { edit }
}
