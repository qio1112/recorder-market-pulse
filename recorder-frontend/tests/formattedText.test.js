import assert from 'node:assert/strict';
import test from 'node:test';
import { renderFormattedText as render } from '../src/utils/formattedText.js';

test('assistant source tags show the destination host and keep the full URL on hover and click', () => {
  const url = 'https://www.example.org/reports/long-story?year=2026&quarter=3#outlook';
  const escaped = url.replace('&', '&amp;');
  for (const message of [url, 'See ' + url + '.', '<' + url + '>',
    '[**Other site**](' + url + ' "Old title")', 'See [report][1].\n\n[1]: ' + url,
    'Company | Source\n--- | ---\nTest | [1](' + url + ')']) {
    const html = render(message, false, [], true);
    assert.ok(html.includes('href="' + escaped + '"'));
    assert.ok(html.includes('title="' + escaped + '"'));
    assert.ok(html.includes('class="source-tag"'));
    assert.ok(html.includes('target="_blank" rel="noopener noreferrer">example.org</a>'));
    assert.doesNotMatch(html.replace(/<[^>]+>/g, ''), /https?:|long-story|Other site/);
  }
});

test('source tags leave record IDs, code and other rendering modes alone', () => {
  const text = 'See [811, 820] [source](https://news.example.org/page) and \x60https://code.example\x60.';
  const html = render(text, false, ['811', '820'], true);
  assert.equal(html.match(/class="source-tag"/g).length, 1);
  assert.equal(html.match(/data-record-id=/g).length, 2);
  assert.ok(html.includes('>news.example.org</a> and <code>https://code.example</code>.'));
  assert.doesNotMatch(render(text, true, ['811', '820'], true), /source-tag|<a /);
  assert.ok(render(text).includes('>source</a>'));
  assert.doesNotMatch(render('[bad](javascript:alert(1))\n\nhttps://user@example.org', false, [], true), /<a /);
});

test('only verified, completed record citations become new-tab links', () => {
  const text = 'Review [1234] with [1234] and [5].';
  const html = render(text, false, ['1234']);
  assert.equal(html.match(/href="#\/records\/1234" data-record-id="1234"/g).length, 2);
  assert.equal(html.match(/target="_blank" rel="noopener noreferrer"/g).length, 2);
  assert.ok(html.includes('>[1234]</a> and [5].'));
  assert.doesNotMatch(render(text), /<a /);
  assert.doesNotMatch(render(text, true, ['1234']), /<a /);
});

test('grouped record citations preserve punctuation and link each verified ID separately', () => {
  const text = 'Review [811, 820] and [ 820,999, 811 ].';
  const html = render(text, false, ['811', '820']);
  assert.equal(html.replace(/<[^>]+>/g, '').trim(), text);
  assert.deepEqual(Array.from(html.matchAll(/data-record-id="(\d+)"/g), m => m[1]), ['811', '820', '820', '811']);
  assert.match(html, /\[<a href="#\/records\/811"[^>]*>811<\/a>, <a href="#\/records\/820"[^>]*>820<\/a>\]/);
  assert.equal(html.match(/target="_blank" rel="noopener noreferrer"/g).length, 4);
  assert.doesNotMatch(render(text, true, ['811', '820']), /<a /);
  assert.doesNotMatch(render(text), /<a /);
});

test('grouped citations in code, Markdown links and unrelated text stay untouched', () => {
  const html = render('[811, 820](https://example.test) and \x60[811, 820]\x60 and [811, text].', false, ['811', '820']);
  assert.doesNotMatch(html, /data-record-id/);
  assert.ok(html.includes('>811, 820</a> and <code>[811, 820]</code> and [811, text].'));
});

test('record links work in tables and leave code and existing web links alone', () => {
  const html = render('Name | ID\n---|---\nTest | [48]\n\n[1](https://example.test/a) and ' +
    '[Article [48]](https://example.test/b) and \x60[48]\x60.', false, ['1', '48']);
  assert.equal(html.match(/data-record-id=/g).length, 1);
  assert.match(html, /<td><a href="#\/records\/48"/);
  assert.match(html, /href="https:\/\/example.test\/a"[^>]*>1<\/a>/);
  assert.ok(html.includes('Article [48]</a> and <code>[48]</code>'));
});

test('market news highlights the ticker and keeps engine labels outside the article link', () => {
  const html = render([
    '**MSFT**', 'An update.',
    'https://news.example/story', '*Via SearXNG (Bing News)*'
  ].join('\n'));
  assert.ok(html.includes('<strong>MSFT</strong><br>\nAn update.'));
  assert.ok(html.includes('https://news.example/story</a><br>\n<em>Via SearXNG (Bing News)</em>'));
});

test('news URLs retain punctuation, query strings and line breaks', () => {
  const first = 'https://news.example/story?a=1&b=2#update';
  const second = 'http://news.example/two_(story)_x_.';
  const html = render(['AMD', '**One**', first, '', 'Two', second].join('\r\n'));
  assert.ok(html.includes('<strong>One</strong><br>\n<a href="https://news.example/story?a=1&amp;b=2#update"'));
  assert.ok(html.includes('Two<br>\n<a href="' + second + '"'));
  assert.equal(html.match(/target="_blank" rel="noopener noreferrer"/g).length, 2);
});

test('renders tables with alignment, escaped pipes, inline formatting and record IDs', () => {
  const html = render([
    'Item | Value | Note',
    ':--- | ---: | :---:',
    '**Revenue** | $2,340 | North \\| West [48]',
    '*Region* | -3% | [Filing](https://example.org/report)'
  ].join('\n'));
  assert.match(html, /class="table-scroll".*tabindex="0"><table>/);
  assert.match(html, /<th style="text-align:right">Value<\/th>/);
  assert.match(html, /<strong>Revenue<\/strong>/);
  assert.match(html, /<td style="text-align:right">\$2,340<\/td>/);
  assert.match(html, /North \| West \[48\]/);
  assert.match(html, /<em>Region<\/em>/);
  assert.match(html, /<a href="https:\/\/example\.org\/report".*>Filing<\/a>/);
  assert.equal(html.match(/<tr>/g).length, 3);
  assert.doesNotMatch(render('a | b\nc | d'), /<table>/);
});

test('renders common model Markdown and preserves code as text', () => {
  const html = render('## Results\n\n1. **Check**\n   - ~~old~~\n   - \x60new\x60\n\n> first\n> second\n\n---\n\n~~~js\nconst x = "<img>";\n~~~\n\nRead https://example.org/abc.');
  for (const tag of ['h2', 'ol', 'li', 'strong', 'ul', 's', 'code', 'blockquote', 'pre', 'hr', 'br']) {
    assert.ok(html.includes('<' + tag + '>'), tag);
  }
  assert.match(html, /<code class="language-js">const x = &quot;&lt;img&gt;&quot;/);
  assert.match(html, /href="https:\/\/example.org\/abc"/);
});

test('untrusted text cannot render HTML, remote images or non-web links', () => {
  for (const line of ['javascript:alert(1)', 'data:text/html,hello', '//example.org',
    'https:///bad', 'https://user@example.org', 'http://[bad', 'https://example.org/<script>',
    '[run](javascript:alert(1))', '[run](javascript&#58;alert(1))', '[file](file:///etc/test)',
    '[private](/api/secret)', '![tracker](https://example.org/tracker)',
    '<img src=x onerror=alert(1)>', '<script>alert(1)</script>', '<iframe srcdoc="<script>">']) {
    assert.doesNotMatch(render(line), /<(a |img|script|iframe)/i, line);
  }
});

test('stream previews show formatting but only completed replies have active links', () => {
  const content = 'Name | Source\n-- | --\n**A** | [News](https://news.example/one)\n\nhttps://news.example/two';
  const preview = render(content, true);
  assert.match(preview, /<table>/);
  assert.doesNotMatch(preview, /<\/?a\b/);
  assert.equal(render(content).match(/<a href=/g).length, 2);
  assert.doesNotThrow(() => render('~~~ts\nif (i <', true));
});
