import assert from 'node:assert/strict';
import test from 'node:test';
import { renderFormattedText as render } from '../src/utils/formattedText.js';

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
