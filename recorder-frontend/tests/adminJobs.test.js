import assert from 'node:assert/strict'
import test from 'node:test'
import { jobEntryKey, jobListEdit, newsEntry } from '../src/utils/adminJobs.js'

test('ordinary tickers keep their file format and a topic can share a ticker name', () => {
  for (const ticker of ['MSFT', 'BRK-B', '^SPX', 'DX-Y.NYB', 'GC=F']) {
    assert.equal(jobEntryKey('symbol', ticker.toLowerCase()), ticker)
    assert.deepEqual(newsEntry(ticker), { type: 'symbol', text: ticker })
  }
  assert.equal(jobEntryKey('topic', 'GOLD'), 'topic:GOLD')
  assert.throws(() => jobEntryKey('symbol', 'gold price'))
  assert.throws(() => jobEntryKey('symbol', 'topic:GOLD'))
})

test('topic rows retain mixed case and multilingual words', () => {
  for (const phrase of ['Gold price', '黄金价格', 'सोने की कीमत', 'الذهب ٢٠٢٦', '金'.repeat(300)]) {
    const row = jobEntryKey('topic', phrase)
    assert.equal(row, 'topic:' + phrase)
    assert.deepEqual(newsEntry(row), { type: 'topic', text: phrase })
  }
  assert.equal(jobEntryKey('topic', '  Cafe\u0301   prices '), 'topic:Café prices')
})

test('topic validation rejects blank, multiline and special-character inputs', () => {
  for (const text of [' ', 'gold\n', 'gold\r\nsilver', 'gold\tprice', 'foo\u2028bar', 'gold_price',
    '黄金！', 'AI & chips', 'topic:USD', 'https://example.org', 'Gold 💰', '\u0301', '金'.repeat(301)]) {
    assert.throws(() => jobEntryKey('topic', text))
  }
})

test('inline edits apply to the entire list and checkboxes select the renamed rows for a run', () => {
  const file = { version: 'v1', symbols: ['GOLD', 'topic:market outlook'] }
  const rows = [
    { type: 'topic', text: 'GOLD', checked: false },
    { type: 'symbol', text: 'gold', checked: true },
    { type: 'topic', text: '  黄金  价格 ', checked: true }
  ]
  const symbols = ['topic:GOLD', 'GOLD', 'topic:黄金 价格']
  const edit = { version: 'v1', original: file.symbols, symbols, selected: [] }
  assert.deepEqual(jobListEdit(file, rows, false), { edit })
  assert.deepEqual(jobListEdit(file, rows, true), { edit: { ...edit, selected: symbols.slice(1) } })
  assert.deepEqual(file.symbols, ['GOLD', 'topic:market outlook'])
})

test('both actions report the invalid or duplicate row even when it is unchecked', () => {
  const file = { version: 'v1', symbols: ['AMD'] }
  const rows = [{ type: 'topic', text: 'Gold price', checked: true }]
  for (const run of [false, true]) {
    for (const text of ['', 'Gold!', 'gold   price']) {
      const result = jobListEdit(file, [...rows, { type: 'topic', text, checked: false }], run)
      assert.equal(result.index, 1)
      assert.ok(result.error)
      assert.equal(result.edit, undefined)
    }
  }
})
