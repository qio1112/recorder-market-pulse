import MarkdownIt from 'markdown-it';

// Only the parser generates markup. Records and model output are untrusted text.
const markdown = new MarkdownIt({ html: false, breaks: true, linkify: true });
markdown.linkify.set({ fuzzyLink: false, fuzzyEmail: false });

function validWebUrl(value) {
  if (!/^https?:\/\/[^\s/?#\\<>"@][^\s\\<>"]*$/i.test(value)) return false;
  try {
    const url = new URL(value);
    return Boolean(url.hostname && !url.username && !url.password);
  } catch {
    return false;
  }
}

markdown.validateLink = validWebUrl;

function pushRecordLink(state, id, label) {
  const link = state.push('link_open', 'a', 1);
  link.attrSet('href', '#/records/' + id);
  link.attrSet('data-record-id', id);
  link.attrSet('aria-label', 'Record ' + id + ' (opens in a new tab)');
  state.push('text', '', 0).content = label;
  state.push('link_close', 'a', -1);
}

// Let normal Markdown links take precedence over bare Recorder citations.
markdown.inline.ruler.after('link', 'record_citation', (state, silent) => {
  const { env, src, pos, posMax } = state;
  if (silent || state.linkLevel || !env.recordIds || src[pos] !== '[') return false;
  const match = /^\[\s*([1-9]\d{0,18}(?:\s*,\s*[1-9]\d{0,18})*)\s*\](?!\(|:\s*https?:\/\/)/i.exec(src.slice(pos, posMax));
  if (!match) return false;
  if (!match[1].includes(',')) {
    if (!env.recordIds.has(match[1])) return false;
    pushRecordLink(state, match[1], match[0]);
  } else {
    // Preserve the original brackets, separators and any unverified IDs as text.
    for (const part of match[0].split(/(\d+)/)) {
      if (/^\d+$/.test(part) && env.recordIds.has(part)) pushRecordLink(state, part, part);
      else state.push('text', '', 0).content = part;
    }
  }
  state.pos += match[0].length;
  return true;
});

// A news source on its own line is a complete URL. Preserve punctuation and
// Markdown characters in the URL instead of interpreting them as prose.
markdown.inline.ruler.before('text', 'source_line', (state, silent) => {
  const { src, pos, posMax } = state;
  if (silent || state.linkLevel || (pos && src[pos - 1] !== '\n')) return false;
  if (!/^https?:\/\//i.test(src.slice(pos, pos + 8))) return false;
  const newline = src.indexOf('\n', pos);
  const end = newline === -1 ? posMax : Math.min(posMax, newline);
  const value = src.slice(pos, end).trimEnd();
  if (/\s/.test(value)) return false;
  const valid = validWebUrl(value);
  if (valid) state.push('link_open', 'a', 1).attrSet('href', value);
  state.push('text_special', '', 0).content = value;
  if (valid) state.push('link_close', 'a', -1);
  state.pos = pos + value.length;
  return true;
});

// Collapse the whole link label, including any emphasis, after Markdown has
// resolved bare URLs, reference links and inline links. Keep the original href.
markdown.core.ruler.push('source_tags', state => {
  if (!state.env.sourceTags || state.env.preview) return;
  for (const block of state.tokens) {
    if (block.type !== 'inline') continue;
    const children = [];
    let inSource = false;
    for (const token of block.children) {
      if (token.type === 'link_close') inSource = false;
      if (inSource) continue;
      children.push(token);
      if (token.type !== 'link_open' || token.attrGet('data-record-id')) continue;

      const href = token.attrGet('href');
      if (!validWebUrl(href)) continue;
      const host = new URL(href).host;
      const label = new state.Token('text', '', 0);
      label.content = host.replace(/^www\./i, '') || host;
      token.attrSet('class', 'source-tag');
      token.attrSet('title', href);
      token.attrSet('aria-label', href + ' (opens in a new tab)');
      children.push(label);
      inSource = true;
    }
    block.children = children;
  }
});

const rules = markdown.renderer.rules;
rules.link_open = (tokens, index, options, env, renderer) => {
  if (env.preview) return '';
  tokens[index].attrSet('target', '_blank');
  tokens[index].attrSet('rel', 'noopener noreferrer');
  return renderer.renderToken(tokens, index, options);
};
rules.link_close = (tokens, index, options, env) => env.preview ? '' : '</a>';
// Do not let a message load remote images or tracking pixels.
rules.image = (tokens, index) => markdown.utils.escapeHtml(tokens[index].content);
rules.table_open = () => '<div class="table-scroll" role="region" aria-label="Table" tabindex="0"><table>\n';
rules.table_close = () => '</table></div>\n';

export function renderFormattedText(text, preview = false, recordIds = [], sourceTags = false) {
  const ids = !preview && recordIds.length ? new Set(recordIds.map(String)) : null;
  return markdown.render(typeof text === 'string' ? text : '', { preview, recordIds: ids, sourceTags });
}
