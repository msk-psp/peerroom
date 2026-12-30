import { parse, Renderer } from './vendor/marked.mjs';

export const escapeText = (v) =>
  String(v ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])
  );

// All authors, including local agents, are untrusted. Never mount their HTML,
// fetch remote media, or pass URL attributes through without validation.
class PeerRenderer extends Renderer {
  html({ text }) {
    return escapeText(text);
  }

  text(token) {
    // Marked can consider text inside raw HTML blocks already escaped.
    return super.text({ ...token, escaped: false });
  }

  image({ text }) {
    return `<span class="md-image">[이미지] ${escapeText(text)}</span>`;
  }

  link({ href, raw, tokens }) {
    if (!/^https?:\/\//i.test(href) || /[\s\\]/.test(href)) return escapeText(raw);
    let url;
    try {
      url = new URL(href);
    } catch {
      return escapeText(raw);
    }
    if (url.username || url.password) return escapeText(raw);
    const target = escapeText(url.href);
    return `<a href="${target}" title="${target}" target="_blank" rel="noopener noreferrer">${this.parser.parseInline(
      tokens
    )}</a>`;
  }

  table(token) {
    return `<div class="table-wrap">${super.table(token)}</div>`;
  }

  code({ text, lang }) {
    const name = lang?.split(/\s+/)[0] || '코드';
    return `<div class="code-block"><div class="code-heading"><span>${escapeText(
      name
    )}</span><button type="button" data-action="copy-code">코드 복사</button></div><pre><code>${escapeText(
      text
    )}</code></pre></div>`;
  }
}

export function renderMarkdown(value, source = false) {
  if (!source) {
    try {
      const html = parse(value, { renderer: new PeerRenderer(), gfm: true, breaks: true, async: false });
      if (html.trim()) return `<div class="markdown">${html}</div>`;
    } catch {
      // A malformed message must not prevent reading or stopping the room.
    }
  }
  return `<div class="markdown-source">${escapeText(value)}</div>`;
}
