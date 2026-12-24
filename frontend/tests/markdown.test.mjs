import test from 'node:test';
import assert from 'node:assert/strict';
import { renderMarkdown } from '../src/utils/markdown.js';

test('1. exact screenshot HR annual-leave Markdown renders nested <ul> with zero accidental <em>', () => {
  const md = [
    '* **如果您入职不满 1 年**：可休 **5 天**（按本年度在职日历天数折算）。',
    '* **如果您入职已满 1 年不满 10 年**：可休 **5 天**。',
    '* **如果您累计工龄已满 10 年不满 20 年**：可休 **10 天**。',
    '',
    '- **审批权限**：',
    '  * 工龄<5 年：由直属主管审批',
    '  * 工龄≥5 年：由部门负责人审批',
  ].join('\n');

  const html = renderMarkdown(md);

  // Nested <ul> structure preserved
  const ulCount = (html.match(/<ul\b/g) || []).length;
  assert.equal(ulCount, 2, `expected outer and nested <ul>, got:\n${html}`);

  // All 6 list items preserved (4 outer + 2 nested)
  const liCount = (html.match(/<li\b/g) || []).length;
  assert.equal(liCount, 6, `expected 6 <li> items, got:\n${html}`);

  // Zero accidental italics from bullet "* " markers
  assert.equal(html.includes('<em'), false, `unexpected <em> in:\n${html}`);

  // No raw bullet markers leaked into rendered text
  assert.equal(html.includes('* **'), false);
  assert.equal(html.includes('- **'), false);

  // Comparison operator safely HTML-escaped
  assert.ok(html.includes('工龄&lt;5 年'), `expected escaped &lt;5 in:\n${html}`);
  assert.ok(html.includes('<strong>如果您入职不满 1 年</strong>'));
  assert.ok(html.includes('<strong>5 天</strong>'));
  assert.ok(html.includes('<strong>审批权限</strong>'));
});

test('2. ordered lists, <ol start="N">, mixed nested lists, and loose lists', () => {
  const ordered = renderMarkdown('1. 第一步\n2. 第二步\n   - 附材料\n   - 写原因\n3. 第三步');
  assert.ok(ordered.includes('<ol class="md-list md-ol">'));
  assert.ok(ordered.includes('<ul class="md-list md-ul">'));
  assert.equal((ordered.match(/<li\b/g) || []).length, 5);

  const started = renderMarkdown('3. 第三条\n4. 第四条');
  assert.ok(started.includes('<ol class="md-list md-ol" start="3">'));
  assert.equal((started.match(/<li\b/g) || []).length, 2);

  const deepNested = renderMarkdown('- 一级\n  * 二级\n    1. 三级');
  assert.ok(deepNested.includes('<ul class="md-list md-ul">'));
  assert.ok(deepNested.includes('<ol class="md-list md-ol">'));

  const loose = renderMarkdown('- 事项 A\n\n- 事项 B\n\n- 事项 C');
  assert.equal((loose.match(/<ul\b/g) || []).length, 1, 'loose list should remain one <ul>');
  assert.ok(loose.includes('md-list-loose'));
  assert.equal((loose.match(/<li\b/g) || []).length, 3);
  assert.equal((loose.match(/<p>/g) || []).length, 3);
});

test('3. list continuation lines and marker switching at root level', () => {
  const cont = renderMarkdown('- 第一行说明\n  第二行续写\n- 下一项');
  assert.equal((cont.match(/<li\b/g) || []).length, 2);
  assert.ok(cont.includes('第一行说明<br />第二行续写'));

  const switchRoot = renderMarkdown('- 无序项\n\n1. 有序项');
  assert.ok(switchRoot.includes('<ul class="md-list md-ul">'));
  assert.ok(switchRoot.includes('<ol class="md-list md-ol">'));
  assert.equal((switchRoot.match(/<ul\b/g) || []).length, 1);
  assert.equal((switchRoot.match(/<ol\b/g) || []).length, 1);

  const withTrailingPara = renderMarkdown('- 项一\n- 项二\n\n后续普通段落。');
  assert.ok(withTrailingPara.includes('</ul>\n<p>后续普通段落。</p>'));

  const withTrailingNote = renderMarkdown('- 项一\n- 项二\n注：本标准自 2025 年生效。');
  assert.ok(withTrailingNote.includes('</ul>\n<p>注：本标准自 2025 年生效。</p>'));
});

test('4. GFM tables handle EOF without trailing newline, alignments, and inline cell formatting', () => {
  const table = [
    '| 档位 | **年假天数** | 说明 |',
    '| :--- | :---: | ---: |',
    '| 1-10 年 | **5 天** | `HR-01` |',
    '| 10-20 年 | 10 天 | [制度](/docs/hr) |',
  ].join('\n');

  const html = renderMarkdown(table);
  assert.ok(html.includes('<div class="md-table-wrap"><table class="md-table">'));
  assert.ok(html.includes('<th style="text-align: left">档位</th>'));
  assert.ok(html.includes('<th style="text-align: center"><strong>年假天数</strong></th>'));
  assert.ok(html.includes('<th style="text-align: right">说明</th>'));
  assert.ok(html.includes('<td style="text-align: center"><strong>5 天</strong></td>'));
  assert.ok(html.includes('<code class="md-inline-code">HR-01</code>'));
  assert.ok(html.includes('<a href="/docs/hr" class="md-link">制度</a>'));
  assert.ok(!html.includes('target="_blank"'), 'relative links should not force target=_blank');

  // Escaped pipes and pipes inside inline code stay inside a single cell
  const pipeTable = '| 字段 | 规则 |\n| --- | --- |\n| 匹配 | a \\| b 与 `x|y` |';
  const pipeHtml = renderMarkdown(pipeTable);
  assert.ok(pipeHtml.includes('a | b 与 <code class="md-inline-code">x|y</code>'));
});

test('5. headings, multi-line blockquotes, horizontal rules, and strikethrough', () => {
  const md = [
    '# 一级标题',
    '## 二级 **加粗** 标题',
    '### 三级标题',
    '#### 四级标题',
    '',
    '---',
    '',
    '* * *',
    '',
    '> 第一行引用',
    '> 第二行包含 ~~旧规则~~ 与 **新规则**',
    '> - 引用内列表',
  ].join('\n');

  const html = renderMarkdown(md);
  assert.ok(html.includes('<h1 class="md-h1">一级标题</h1>'));
  assert.ok(html.includes('<h2 class="md-h2">二级 <strong>加粗</strong> 标题</h2>'));
  assert.ok(html.includes('<h3 class="md-h3">三级标题</h3>'));
  assert.ok(html.includes('<h4 class="md-h4">四级标题</h4>'));
  assert.equal((html.match(/<hr class="md-hr" \/>/g) || []).length, 2);
  assert.ok(html.includes('<blockquote class="md-blockquote">'));
  assert.ok(html.includes('<del class="md-del">旧规则</del>'));
  assert.ok(html.includes('<ul class="md-list md-ul">'));
});

test('6. fenced code blocks prevent single-quote breakout and handle unclosed streaming fences', () => {
  const code = "```js\nconst msg = 'it\\'s ok & \"safe\" <script>';\n```";
  const html = renderMarkdown(code);
  assert.ok(html.includes('<div class="md-code-block">'));
  assert.ok(html.includes("this.getAttribute('data-code') || ''"));
  assert.ok(!html.includes('decodeURIComponent('));
  assert.ok(html.includes('data-code="const msg = &#39;it\\&#39;s ok &amp; &quot;safe&quot; &lt;script&gt;&#39;;"'));
  assert.ok(html.includes('<pre class="md-code-pre"><code>const msg = &#39;it\\&#39;s ok &amp; &quot;safe&quot; &lt;script&gt;&#39;;</code></pre>'));

  // Unclosed fence during streaming stays safe and renders code block
  const streaming = '```python\ndef hello():\n    return 1';
  const streamHtml = renderMarkdown(streaming);
  assert.ok(streamHtml.includes('<div class="md-code-block">'));
  assert.ok(streamHtml.includes('<span class="md-code-lang">python</span>'));
  assert.ok(streamHtml.includes('def hello():\n    return 1'));
});

test('7. XSS escaping and dangerous URL protocol blocking', () => {
  const xss = [
    '<script>alert(1)</script>',
    '<img src=x onerror=alert(1)>',
    '[点击1](javascript:alert(1))',
    '[点击2](vbscript:msgbox(1))',
    '[点击3](data:text/html,<script>alert(1)</script>)',
    '[点击4](//evil.example.com/phish)',
    '[点击5](https://example.com/safe?a=1&b=2)',
    '[邮件](mailto:hr@example.com)',
    '[锚点](#section-1)',
    '[相对](./guide.md)',
    '[上级](../index.md)',
    '[<script>x</script>](javascript:void(0))',
  ].join('\n');

  const html = renderMarkdown(xss);
  assert.equal(html.includes('<script>'), false);
  assert.equal(html.includes('<img '), false);
  assert.equal(html.includes('javascript:'), false);
  assert.equal(html.includes('vbscript:'), false);
  assert.equal(html.includes('data:text/html'), false);
  assert.equal(html.includes('//evil.example.com'), false);

  assert.ok(html.includes('&lt;script&gt;alert(1)&lt;/script&gt;'));
  assert.ok(html.includes('&lt;img src=x onerror=alert(1)&gt;'));
  assert.ok(html.includes('点击1'));
  assert.ok(html.includes('点击2'));
  assert.ok(html.includes('点击3'));
  assert.ok(html.includes('点击4'));
  assert.ok(html.includes('&lt;script&gt;x&lt;/script&gt;'));

  assert.ok(html.includes('<a href="https://example.com/safe?a=1&amp;b=2" target="_blank" rel="noopener noreferrer" class="md-link">点击5</a>'));
  assert.ok(html.includes('<a href="mailto:hr@example.com" class="md-link">邮件</a>'));
  assert.ok(html.includes('<a href="#section-1" class="md-link">锚点</a>'));
  assert.ok(html.includes('<a href="./guide.md" class="md-link">相对</a>'));
  assert.ok(html.includes('<a href="../index.md" class="md-link">上级</a>'));
});

test('8. legitimate single-line emphasis vs arithmetic, identifiers, and code spans', () => {
  const md = [
    '这是 *斜体* 和 _下划线斜体_ 以及 ***粗斜体*** 和 __加粗__。',
    '算式：2 * 3 * 4 = 24',
    '变量：foo_bar_baz 与 my_var_name',
    '行内代码：`*not italic*` 与 `a < b && c > d`',
    '括号链接：[Wikipedia](https://en.wikipedia.org/wiki/Markdown_(markup))',
    '转义：\\*原样星号\\* 与 C:\\Users\\demo',
    '双星内部：**注意 *重点* 事项**',
  ].join('\n');

  const html = renderMarkdown(md);
  assert.ok(html.includes('<em>斜体</em>'));
  assert.ok(html.includes('<em>下划线斜体</em>'));
  assert.ok(html.includes('<strong><em>粗斜体</em></strong>'));
  assert.ok(html.includes('<strong>加粗</strong>'));
  assert.ok(html.includes('2 * 3 * 4 = 24'));
  assert.ok(html.includes('foo_bar_baz 与 my_var_name'));
  assert.ok(html.includes('<code class="md-inline-code">*not italic*</code>'));
  assert.ok(html.includes('<code class="md-inline-code">a &lt; b &amp;&amp; c &gt; d</code>'));
  assert.ok(html.includes('<a href="https://en.wikipedia.org/wiki/Markdown_(markup)" target="_blank" rel="noopener noreferrer" class="md-link">Wikipedia</a>'));
  assert.ok(html.includes('*原样星号* 与 C:\\Users\\demo'));
  assert.ok(html.includes('<strong>注意 <em>重点</em> 事项</strong>'));
});

test('9. single-newline block boundaries never nest blocks inside <p>', () => {
  const md = [
    '先看标题：',
    '## 标题 A',
    '引出列表：',
    '- 条目 1',
    '引出引用：',
    '> 引用内容',
    '引出分割线：',
    '---',
    '引出表格：',
    '| 列 | 值 |',
    '| --- | --- |',
    '| A | 1 |',
    '引出代码：',
    '```txt',
    'hello',
    '```',
  ].join('\n');

  const html = renderMarkdown(md);
  assert.equal(/<p>[^<]*<(?:h[1-4]|ul|ol|blockquote|hr|div|table)\b/.test(html), false, `found block inside <p>:\n${html}`);
  assert.ok(html.includes('<p>先看标题：</p>\n<h2 class="md-h2">标题 A</h2>'));
  assert.ok(html.includes('<p>引出列表：</p>\n<ul class="md-list md-ul">'));
  assert.ok(html.includes('<p>引出引用：</p>\n<blockquote class="md-blockquote">'));
  assert.ok(html.includes('<p>引出分割线：</p>\n<hr class="md-hr" />'));
  assert.ok(html.includes('<p>引出表格：</p>\n<div class="md-table-wrap">'));
  assert.ok(html.includes('<p>引出代码：</p>\n<div class="md-code-block">'));
});

test('10. mid-stream incomplete Markdown and empty/null inputs degrade gracefully', () => {
  assert.equal(renderMarkdown(''), '');
  assert.equal(renderMarkdown('   \n\t  '), '');
  assert.equal(renderMarkdown(null), '');
  assert.equal(renderMarkdown(undefined), '');

  const unclosedBold = renderMarkdown('正在输出 **未闭合加粗');
  assert.ok(unclosedBold.includes('<p>正在输出 **未闭合加粗</p>'));
  assert.equal(unclosedBold.includes('<strong>'), false);

  const unclosedCode = renderMarkdown('执行 `npm run');
  assert.ok(unclosedCode.includes('<p>执行 `npm run</p>'));
  assert.equal(unclosedCode.includes('<code'), false);

  const incompleteTable = renderMarkdown('| 列A | 列B |\n| --- |');
  assert.ok(incompleteTable.includes('<p>'));
  assert.equal(incompleteTable.includes('<table'), false);

  const singleLineBackticks = renderMarkdown('示例：```inline``` 继续');
  assert.ok(singleLineBackticks.includes('<code class="md-inline-code">inline</code>'));
  assert.equal(singleLineBackticks.includes('md-code-block'), false);
});
