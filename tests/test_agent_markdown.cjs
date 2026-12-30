'use strict';

const assert = require('node:assert/strict');
const { before, test } = require('node:test');

let render;
before(async () => {
  ({ renderMarkdown: render } = await import('../scripts/agent_collaboration/web/markdown.mjs'));
});

test('Korean text, emphasis, line breaks, nested lists and tasks', () => {
  const html = render(
    '## 설계\n\n**결론**과 *근거*, ~~이전~~\n메모\n\n1. 검토\n   - [x] 완료\n   - [ ] 전달\n\n> 인용'
  );
  for (const part of [
    '<h2>설계</h2>',
    '<strong>결론</strong>',
    '<em>근거</em>',
    '<del>이전</del>',
    '<br>메모',
    '<ol>',
    '<ul>',
    '<blockquote>',
    'checked="" disabled="" type="checkbox"',
  ])
    assert.ok(html.includes(part), part);
  assert.equal(html.match(/type="checkbox"/g).length, 2);
});

test('tables, escaped separators, inline code and fenced blocks', () => {
  const html = render(
    '| 항목 | 값 |\n| --- | ---: |\n| A\\|B | `123` |\n\n```js\nconst x = "<p>**X**</p>";\n```'
  );
  assert.match(html, /class="table-wrap"><table>/);
  assert.match(html, /<th>항목<\/th>/);
  assert.match(html, /<td>A\|B<\/td>/);
  assert.match(html, /<td align="right"><code>123<\/code>/);
  assert.match(html, /<pre><code>const x = &quot;&lt;p&gt;\*\*X\*\*&lt;\/p&gt;&quot;;<\/code><\/pre>/);
  assert.equal(html.match(/data-action="copy-code"/g).length, 1);
});

test('only explicit web URLs become links, with no opener or referrer', () => {
  const html = render('[**문서**](https://example.org/path?a=1&b=2) [안내](http://example.org)');
  assert.match(html, /href="https:\/\/example.org\/path\?a=1&amp;b=2"/);
  assert.match(html, /<strong>문서<\/strong><\/a>/);
  assert.equal(html.match(/target="_blank" rel="noopener noreferrer"/g).length, 2);
  for (const href of [
    'javascript:alert(1)',
    'data:text/plain,hello',
    'file:///tmp/test',
    '//example.org',
    '/api/start',
    '#local',
    'https://a:b@example.org',
  ]) {
    assert.doesNotMatch(render(`[외부](${href})`), /<a /, href);
  }
});

test('raw HTML and embedded media stay inert even in a list or a code block', () => {
  for (const value of [
    '<script>1</script>\n\n<iframe src="https://example.org"></iframe>',
    '<pre>\n<img src="/image">\n</pre>',
    '<button data-action="approve">승인</button>',
    '![diagram](https://example.org/track.png)',
    '- <svg><title>test</title></svg>',
    '```a" data-action="approve\n<script>text</script>\n```',
    '**note** <code><img src="https://example.org"></code>',
  ]) {
    assert.doesNotMatch(render(value), /<(script|iframe|img|svg)\b|data-action="approve"/i);
  }
});

test('the source view shows literal Markdown and escapes markup without parsing links', () => {
  assert.equal(
    render('**제목**\n[문서](https://example.org) <b>&</b>', true),
    '<div class="markdown-source">**제목**\n[문서](https://example.org) &lt;b&gt;&amp;&lt;/b&gt;</div>'
  );
  assert.match(render('[ref]: https://example.org'), /markdown-source/);
});
