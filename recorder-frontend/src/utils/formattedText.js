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

export function renderFormattedText(text, preview = false) {
  return markdown.render(typeof text === 'string' ? text : '', { preview });
}
