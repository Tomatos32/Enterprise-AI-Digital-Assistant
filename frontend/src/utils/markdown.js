/**
 * Lightweight, secure, zero-dependency block-first + inline-second Markdown parser
 * for Enterprise AI Assistant. Pure JS, streaming-resilient, XSS-hardened.
 */

const FENCE_OPEN_RE = /^([ ]{0,3})(`{3,}|~{3,})([^\n]*)$/;
const HR_RE = /^[ ]{0,3}(?:(\*[ \t]*){3,}|(-[ \t]*){3,}|(_[ \t]*){3,})$/;
const HEADING_RE = /^([ ]{0,3})(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$/;
const BLOCKQUOTE_RE = /^[ ]{0,3}>[ ]?(.*)$/;
const LIST_MARKER_RE = /^([ \t]*)((?:[-*+])|(\d{1,9})[.)])[ \t]+(.*)$/;
const TABLE_DELIM_CELL_RE = /^:?-{1,}:?$/;
const ESCAPABLE_PUNCT_RE = /^[\\`*_{}[\]()#+\-.!~|]$/;

function escapeHtml(str) {
  if (!str) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function getIndentWidth(str) {
  let col = 0;
  for (let i = 0; i < str.length; i++) {
    if (str[i] === '\t') {
      col += 4 - (col % 4);
    } else {
      col += 1;
    }
  }
  return col;
}

function stripIndentColumns(line, maxCols) {
  let col = 0;
  let idx = 0;
  while (idx < line.length && col < maxCols) {
    const ch = line[idx];
    if (ch === ' ') {
      col += 1;
      idx += 1;
    } else if (ch === '\t') {
      const nextCol = col + (4 - (col % 4));
      if (nextCol > maxCols) {
        return ' '.repeat(nextCol - maxCols) + line.slice(idx + 1);
      }
      col = nextCol;
      idx += 1;
    } else {
      break;
    }
  }
  return line.slice(idx);
}

function sanitizeUrl(rawUrl) {
  if (!rawUrl) return null;
  let trimmed = String(rawUrl).trim();
  if (trimmed.startsWith('<') && trimmed.endsWith('>') && trimmed.length >= 2) {
    trimmed = trimmed.slice(1, -1).trim();
  }
  if (!trimmed) return null;
  // Block ASCII control characters inside URLs (e.g., java\tscript:)
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u001f\u007f]/.test(trimmed)) return null;

  const probe = trimmed.replace(/\s+/g, '').toLowerCase();
  // Block protocol-relative URLs (//evil.com or \\evil.com)
  if (trimmed.startsWith('//') || trimmed.startsWith('\\\\') || probe.startsWith('//')) {
    return null;
  }
  // Allow safe relative paths and fragments
  if (
    trimmed.startsWith('/') ||
    trimmed.startsWith('./') ||
    trimmed.startsWith('../') ||
    trimmed.startsWith('#')
  ) {
    return trimmed;
  }
  // Allow only http:, https:, mailto: explicit schemes
  const schemeMatch = probe.match(/^([a-z][a-z0-9+.-]*):/);
  if (schemeMatch) {
    const scheme = schemeMatch[1];
    if (scheme === 'http' || scheme === 'https' || scheme === 'mailto') {
      return trimmed;
    }
  }
  return null;
}

function createTokenPrefix(text) {
  let prefix = '\uE000MD';
  while (text.includes(prefix)) {
    prefix += 'X';
  }
  return prefix;
}

function shieldCodeSpansAndEscapes(input, tokens, tokenPrefix) {
  let out = '';
  let i = 0;
  const len = input.length;

  while (i < len) {
    const ch = input[i];

    // Backslash escape for Markdown punctuation only (preserves Windows paths like C:\Users)
    if (ch === '\\' && i + 1 < len && ESCAPABLE_PUNCT_RE.test(input[i + 1])) {
      const id = tokens.length;
      tokens.push(escapeHtml(input[i + 1]));
      out += `${tokenPrefix}${id}\uE001`;
      i += 2;
      continue;
    }

    // Inline code span with exact backtick-length matching
    if (ch === '`') {
      let tickEnd = i;
      while (tickEnd < len && input[tickEnd] === '`') tickEnd++;
      const tickLen = tickEnd - i;

      let search = tickEnd;
      let closeStart = -1;
      while (search < len) {
        if (input[search] === '`') {
          let runEnd = search;
          while (runEnd < len && input[runEnd] === '`') runEnd++;
          if (runEnd - search === tickLen) {
            closeStart = search;
            break;
          }
          search = runEnd;
        } else {
          search++;
        }
      }

      if (closeStart !== -1) {
        let code = input.slice(tickEnd, closeStart);
        if (code.length >= 2 && code.startsWith(' ') && code.endsWith(' ') && /[^ ]/.test(code)) {
          code = code.slice(1, -1);
        }
        const id = tokens.length;
        tokens.push(`<code class="md-inline-code">${escapeHtml(code)}</code>`);
        out += `${tokenPrefix}${id}\uE001`;
        i = closeStart + tickLen;
        continue;
      }

      // Unclosed backtick run (e.g., mid-stream): emit literally
      out += input.slice(i, tickEnd);
      i = tickEnd;
      continue;
    }

    out += ch;
    i++;
  }

  return out;
}

function formatEmphasisAndEscape(raw) {
  let text = escapeHtml(raw);

  // Strikethrough: ~~text~~ (non-space boundaries)
  text = text.replace(/~~(?!\s)((?:(?!~~).)+?)(?<!\s)~~/g, '<del class="md-del">$1</del>');

  // Bold + Italic: ***text***
  text = text.replace(/\*\*\*(?!\s)((?:(?!\*\*\*).)+?)(?<!\s)\*\*\*/g, '<strong><em>$1</em></strong>');

  // Bold: **text** and __text__ (word-boundary safe for __)
  text = text.replace(/\*\*(?!\s)((?:(?!\*\*).)+?)(?<!\s)\*\*/g, '<strong>$1</strong>');
  text = text.replace(
    /(?<![a-zA-Z0-9_])__(?!\s)((?:(?!__).)+?)(?<!\s)__(?![a-zA-Z0-9_])/g,
    '<strong>$1</strong>'
  );

  // Italic: strict single-line flanking *text* and _text_
  // Rejects bullet "* ", arithmetic "2 * 3 * 4", and identifiers like "foo_bar_baz"
  text = text.replace(
    /(?<!\*)\*(?!\*|\s)([^*\n]+?)(?<!\s|\*)\*(?!\*)/g,
    '<em>$1</em>'
  );
  text = text.replace(
    /(?<![a-zA-Z0-9_])_(?!_|\s)([^_\n]+?)(?<!\s|_)_(?![a-zA-Z0-9_])/g,
    '<em>$1</em>'
  );

  return text;
}

function findMatchingBracket(str, openIdx) {
  let depth = 0;
  for (let i = openIdx; i < str.length; i++) {
    if (str[i] === '[') depth++;
    else if (str[i] === ']') {
      depth--;
      if (depth === 0) return i;
    }
  }
  return -1;
}

function findLinkCloseParen(str, openIdx) {
  let depth = 0;
  for (let i = openIdx; i < str.length; i++) {
    const ch = str[i];
    if (ch === '(') depth++;
    else if (ch === ')') {
      depth--;
      if (depth === 0) return i;
    }
  }
  return -1;
}

function parseLinks(input, tokens, tokenPrefix) {
  let out = '';
  let i = 0;
  const len = input.length;

  while (i < len) {
    if (input[i] === '[') {
      const closeBracket = findMatchingBracket(input, i);
      if (closeBracket !== -1 && input[closeBracket + 1] === '(') {
        const closeParen = findLinkCloseParen(input, closeBracket + 1);
        if (closeParen !== -1) {
          const rawLabel = input.slice(i + 1, closeBracket);
          const rawUrl = input.slice(closeBracket + 2, closeParen);
          const labelHtml = formatEmphasisAndEscape(rawLabel);
          const safeUrl = sanitizeUrl(rawUrl);

          const id = tokens.length;
          if (safeUrl) {
            const escapedUrl = escapeHtml(safeUrl);
            const isExternal = /^https?:/i.test(safeUrl);
            const externalAttrs = isExternal ? ' target="_blank" rel="noopener noreferrer"' : '';
            tokens.push(`<a href="${escapedUrl}"${externalAttrs} class="md-link">${labelHtml}</a>`);
          } else {
            // Dangerous or disallowed protocol: drop anchor completely, keep safe label text
            tokens.push(labelHtml);
          }
          out += `${tokenPrefix}${id}\uE001`;
          i = closeParen + 1;
          continue;
        }
      }
    }
    out += input[i];
    i++;
  }

  return out;
}

function restoreTokens(text, tokens, tokenPrefix) {
  const escapedPrefix = tokenPrefix.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const tokenRe = new RegExp(`${escapedPrefix}(\\d+)\\uE001`, 'g');
  let current = text;
  let guard = 0;
  while (current.includes(tokenPrefix) && guard < 10) {
    current = current.replace(tokenRe, (_, idx) => {
      const value = tokens[Number(idx)];
      return value !== undefined ? value : '';
    });
    guard++;
  }
  return current;
}

function renderInline(line) {
  if (!line) return '';
  const singleLine = String(line).replace(/[\r\n]+/g, ' ');
  const tokens = [];
  const tokenPrefix = createTokenPrefix(singleLine);

  const shielded = shieldCodeSpansAndEscapes(singleLine, tokens, tokenPrefix);
  const withLinks = parseLinks(shielded, tokens, tokenPrefix);
  const formatted = formatEmphasisAndEscape(withLinks);

  return restoreTokens(formatted, tokens, tokenPrefix);
}

function renderInlineLines(lines) {
  return lines.map((line) => renderInline(line.trim())).join('<br />');
}

function parseFenceOpen(line) {
  const match = line.match(FENCE_OPEN_RE);
  if (!match) return null;
  const marker = match[2];
  const markerChar = marker[0];
  const info = match[3] || '';
  // CommonMark: backtick fence info strings cannot contain backticks
  if (markerChar === '`' && info.includes('`')) return null;
  const lang = info.trim().split(/\s+/)[0] || '';
  return {
    indent: match[1].length,
    markerChar,
    markerLen: marker.length,
    lang,
  };
}

function isFenceClose(line, fence) {
  const trimmedMatch = line.match(/^([ ]{0,3})(`+|~+)[ \t]*$/);
  if (!trimmedMatch) return false;
  const marker = trimmedMatch[2];
  return marker[0] === fence.markerChar && marker.length >= fence.markerLen;
}

function renderCodeBlock(lang, codeLines) {
  const rawCode = codeLines.join('\n').replace(/\n+$/, '');
  const escapedCode = escapeHtml(rawCode);
  const displayLang = escapeHtml(lang || 'code');
  return [
    '<div class="md-code-block">',
    '<div class="md-code-header">',
    `<span class="md-code-lang">${displayLang}</span>`,
    `<button type="button" data-code="${escapedCode}" onclick="navigator.clipboard && navigator.clipboard.writeText(this.getAttribute('data-code') || '')" class="md-code-copy btn-pressable" title="复制代码" aria-label="复制代码">复制</button>`,
    '</div>',
    `<pre class="md-code-pre"><code>${escapedCode}</code></pre>`,
    '</div>',
  ].join('');
}

function isHorizontalRule(line) {
  return HR_RE.test(line);
}

function splitTableRow(line) {
  let trimmed = line.trim();
  if (trimmed.startsWith('|')) {
    trimmed = trimmed.slice(1);
  }
  if (trimmed.endsWith('|') && !trimmed.endsWith('\\|')) {
    trimmed = trimmed.slice(0, -1);
  }

  const cells = [];
  let current = '';
  let inBackticks = 0;

  for (let i = 0; i < trimmed.length; i++) {
    const ch = trimmed[i];
    if (ch === '\\' && i + 1 < trimmed.length && trimmed[i + 1] === '|') {
      current += '|';
      i++;
      continue;
    }
    if (ch === '`') {
      let runEnd = i;
      while (runEnd < trimmed.length && trimmed[runEnd] === '`') runEnd++;
      const runLen = runEnd - i;
      if (inBackticks === 0) inBackticks = runLen;
      else if (inBackticks === runLen) inBackticks = 0;
      current += trimmed.slice(i, runEnd);
      i = runEnd - 1;
      continue;
    }
    if (ch === '|' && inBackticks === 0) {
      cells.push(current.trim());
      current = '';
      continue;
    }
    current += ch;
  }
  cells.push(current.trim());
  return cells;
}

function parseTableAlignments(headerLine, delimLine) {
  if (!headerLine || !delimLine) return null;
  if (!headerLine.includes('|') && !delimLine.includes('|')) return null;

  const headerCells = splitTableRow(headerLine);
  const delimCells = splitTableRow(delimLine);
  if (headerCells.length === 0 || headerCells.length !== delimCells.length) return null;

  const alignments = [];
  for (const cell of delimCells) {
    if (!TABLE_DELIM_CELL_RE.test(cell)) return null;
    const left = cell.startsWith(':');
    const right = cell.endsWith(':');
    if (left && right) alignments.push('center');
    else if (right) alignments.push('right');
    else if (left) alignments.push('left');
    else alignments.push('');
  }
  return { headerCells, alignments };
}

function isTableStart(lines, index) {
  if (index + 1 >= lines.length) return false;
  return parseTableAlignments(lines[index], lines[index + 1]) !== null;
}

function tryParseTable(lines, startIndex) {
  if (startIndex + 1 >= lines.length) return null;
  const parsed = parseTableAlignments(lines[startIndex], lines[startIndex + 1]);
  if (!parsed) return null;

  const { headerCells, alignments } = parsed;
  const colCount = headerCells.length;
  const bodyRows = [];
  let i = startIndex + 2;

  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim() || !line.includes('|')) break;
    if (parseFenceOpen(line) || HEADING_RE.test(line) || BLOCKQUOTE_RE.test(line) || isHorizontalRule(line)) {
      break;
    }
    bodyRows.push(splitTableRow(line));
    i++;
  }

  const alignAttr = (idx) => {
    const align = alignments[idx];
    return align ? ` style="text-align: ${align}"` : '';
  };

  let html = '<div class="md-table-wrap"><table class="md-table"><thead><tr>';
  for (let c = 0; c < colCount; c++) {
    html += `<th${alignAttr(c)}>${renderInline(headerCells[c])}</th>`;
  }
  html += '</tr></thead>';

  if (bodyRows.length > 0) {
    html += '<tbody>';
    for (const row of bodyRows) {
      html += '<tr>';
      for (let c = 0; c < colCount; c++) {
        html += `<td${alignAttr(c)}>${renderInline(row[c] ?? '')}</td>`;
      }
      html += '</tr>';
    }
    html += '</tbody>';
  }

  html += '</table></div>';
  return { html, nextIndex: i };
}

function isBlockOpener(lines, index) {
  const line = lines[index];
  if (!line.trim()) return true;
  if (parseFenceOpen(line)) return true;
  if (isHorizontalRule(line)) return true;
  if (HEADING_RE.test(line)) return true;
  if (BLOCKQUOTE_RE.test(line)) return true;
  if (LIST_MARKER_RE.test(line)) return true;
  if (isTableStart(lines, index)) return true;
  return false;
}

function createListNode(match) {
  const indent = getIndentWidth(match[1]);
  const isOrdered = match[3] !== undefined;
  const afterPrefix = match[0].slice(match[1].length + match[2].length);
  const spaceAfter = (afterPrefix.match(/^[ \t]*/) || [''])[0];
  const spaceWidth = getIndentWidth(spaceAfter);
  const contentIndent = spaceWidth > 0 && spaceWidth <= 4
    ? getIndentWidth(match[1] + match[2] + spaceAfter)
    : getIndentWidth(match[1] + match[2]) + 1;

  return {
    type: isOrdered ? 'ol' : 'ul',
    start: isOrdered ? Math.max(1, parseInt(match[3], 10)) : 1,
    indent,
    contentIndent,
    loose: false,
    items: [],
  };
}

function addItemToList(node, firstLine) {
  const item = {
    segments: [{ kind: 'text', lines: [firstLine] }],
    hasBlock: false,
  };
  node.items.push(item);
  return item;
}

function appendTextLineToItem(item, line, afterBlank) {
  const lastSeg = item.segments[item.segments.length - 1];
  if (!afterBlank && lastSeg && lastSeg.kind === 'text') {
    lastSeg.lines.push(line);
  } else {
    item.segments.push({ kind: 'text', lines: [line] });
    if (afterBlank) item.hasBlock = true;
  }
}

function renderListNode(node) {
  const classes = ['md-list', node.type === 'ol' ? 'md-ol' : 'md-ul'];
  if (node.loose) classes.push('md-list-loose');
  const startAttr = node.type === 'ol' && node.start !== 1 ? ` start="${node.start}"` : '';

  const itemsHtml = node.items.map((item) => {
    const useBlockMode = node.loose || item.hasBlock;
    const parts = item.segments.map((seg) => {
      if (seg.kind === 'list') {
        return renderListNode(seg.node);
      }
      if (seg.kind === 'block') {
        return parseBlocks(seg.lines);
      }
      // Text segment
      if (seg.lines.every((l) => !l.trim())) return '';
      if (useBlockMode) {
        return `<p>${renderInlineLines(seg.lines)}</p>`;
      }
      return renderInlineLines(seg.lines);
    });
    return `<li>${parts.join('')}</li>`;
  }).join('\n');

  return `<${node.type} class="${classes.join(' ')}"${startAttr}>\n${itemsHtml}\n</${node.type}>`;
}

function parseList(lines, startIndex) {
  const firstMatch = lines[startIndex].match(LIST_MARKER_RE);
  if (!firstMatch) return null;

  const root = createListNode(firstMatch);
  addItemToList(root, firstMatch[4]);
  const stack = [root];
  let i = startIndex + 1;

  while (i < lines.length) {
    const line = lines[i];

    // Handle blank lines (distinguish loose lists vs end of list)
    if (!line.trim()) {
      let peek = i + 1;
      while (peek < lines.length && !lines[peek].trim()) peek++;
      if (peek >= lines.length) {
        i = peek;
        break;
      }

      const nextLine = lines[peek];
      if (!isHorizontalRule(nextLine)) {
        const nextListMatch = nextLine.match(LIST_MARKER_RE);
        if (nextListMatch) {
          const nextIndent = getIndentWidth(nextListMatch[1]);
          const nextType = nextListMatch[3] !== undefined ? 'ol' : 'ul';

          // Check if this continues the root or any open list in stack
          if (stack.length === 1 && nextIndent <= root.indent && nextType !== root.type) {
            break;
          }
          // Pop deeper lists and mark the matching ancestor list as loose
          while (stack.length > 1 && nextIndent < stack[stack.length - 1].indent) {
            stack.pop();
          }
          const top = stack[stack.length - 1];
          if (nextIndent === top.indent && nextType !== top.type && stack.length === 1) {
            break;
          }
          if (nextIndent <= top.indent && top.type === nextType) {
            top.loose = true;
          }
          i = peek;
          continue;
        }
      }

      // Non-list line after blank line: only continue if indented inside an active item
      const nextIndent = getIndentWidth((nextLine.match(/^[ \t]*/) || [''])[0]);
      let targetIdx = -1;
      for (let s = stack.length - 1; s >= 0; s--) {
        if (nextIndent >= stack[s].contentIndent) {
          targetIdx = s;
          break;
        }
      }
      if (targetIdx === -1) {
        break;
      }
      while (stack.length - 1 > targetIdx) stack.pop();
      const targetNode = stack[stack.length - 1];
      targetNode.loose = true;
      const targetItem = targetNode.items[targetNode.items.length - 1];
      const stripped = stripIndentColumns(nextLine, targetNode.contentIndent);
      const fence = parseFenceOpen(stripped);
      if (fence) {
        const blockLines = [stripped];
        let j = peek + 1;
        while (j < lines.length) {
          const fl = lines[j];
          const sfl = stripIndentColumns(fl, targetNode.contentIndent);
          blockLines.push(sfl);
          j++;
          if (isFenceClose(sfl, fence)) break;
        }
        targetItem.segments.push({ kind: 'block', lines: blockLines });
        targetItem.hasBlock = true;
        i = j;
        continue;
      }
      appendTextLineToItem(targetItem, stripped, true);
      i = peek + 1;
      continue;
    }

    // Break immediately on horizontal rule (e.g., "* * *", "---")
    if (isHorizontalRule(line)) break;

    const lineIndent = getIndentWidth((line.match(/^[ \t]*/) || [''])[0]);
    const listMatch = line.match(LIST_MARKER_RE);

    if (listMatch) {
      const nextIndent = getIndentWidth(listMatch[1]);
      const nextType = listMatch[3] !== undefined ? 'ol' : 'ul';

      if (nextIndent > stack[stack.length - 1].indent) {
        // Deeper indentation -> nested child list inside current item
        const parentItem = stack[stack.length - 1].items[stack[stack.length - 1].items.length - 1];
        const childNode = createListNode(listMatch);
        addItemToList(childNode, listMatch[4]);
        parentItem.segments.push({ kind: 'list', node: childNode });
        stack.push(childNode);
        i++;
        continue;
      }

      while (stack.length > 1 && nextIndent < stack[stack.length - 1].indent) {
        stack.pop();
      }

      const top = stack[stack.length - 1];
      if (nextIndent > top.indent) {
        const parentItem = top.items[top.items.length - 1];
        const childNode = createListNode(listMatch);
        addItemToList(childNode, listMatch[4]);
        parentItem.segments.push({ kind: 'list', node: childNode });
        stack.push(childNode);
        i++;
        continue;
      }

      if (top.type !== nextType) {
        if (stack.length === 1) {
          break;
        }
        stack.pop();
        const parentNode = stack[stack.length - 1];
        const parentItem = parentNode.items[parentNode.items.length - 1];
        const siblingNode = createListNode(listMatch);
        addItemToList(siblingNode, listMatch[4]);
        parentItem.segments.push({ kind: 'list', node: siblingNode });
        stack.push(siblingNode);
        i++;
        continue;
      }

      addItemToList(top, listMatch[4]);
      i++;
      continue;
    }

    // Handle indented fenced code block / blockquote / heading / table inside active item
    const activeNode = stack[stack.length - 1];
    const activeItem = activeNode.items[activeNode.items.length - 1];
    if (lineIndent >= activeNode.contentIndent) {
      const stripped = stripIndentColumns(line, activeNode.contentIndent);
      const fence = parseFenceOpen(stripped);
      if (fence) {
        const blockLines = [stripped];
        let j = i + 1;
        while (j < lines.length) {
          const fl = lines[j];
          const sfl = stripIndentColumns(fl, activeNode.contentIndent);
          blockLines.push(sfl);
          j++;
          if (isFenceClose(sfl, fence)) break;
        }
        activeItem.segments.push({ kind: 'block', lines: blockLines });
        activeItem.hasBlock = true;
        i = j;
        continue;
      }
      appendTextLineToItem(activeItem, stripped, false);
      i++;
      continue;
    }

    // Non-indented block openers immediately terminate the list
    if (parseFenceOpen(line) || HEADING_RE.test(line) || BLOCKQUOTE_RE.test(line) || isTableStart(lines, i)) {
      break;
    }

    // If a nested list is active and this line is less indented than the active item,
    // unwind to a matching ancestor or exit the list cleanly
    if (stack.length > 1) {
      let ancestorIdx = -1;
      for (let s = stack.length - 1; s >= 0; s--) {
        if (lineIndent >= stack[s].contentIndent) {
          ancestorIdx = s;
          break;
        }
      }
      if (ancestorIdx === -1) {
        break;
      }
      while (stack.length - 1 > ancestorIdx) stack.pop();
      const targetNode = stack[stack.length - 1];
      const targetItem = targetNode.items[targetNode.items.length - 1];
      appendTextLineToItem(targetItem, stripIndentColumns(line, targetNode.contentIndent), false);
      i++;
      continue;
    }

    // At root level without indentation, exit list if this line introduces a following block or standalone note
    const nextLine = i + 1 < lines.length ? lines[i + 1] : '';
    const nextStartsNonListBlock = Boolean(
      nextLine.trim() && (
        parseFenceOpen(nextLine) ||
        isHorizontalRule(nextLine) ||
        HEADING_RE.test(nextLine) ||
        BLOCKQUOTE_RE.test(nextLine) ||
        isTableStart(lines, i + 1)
      )
    );
    if (nextStartsNonListBlock || /^[（(]?(?:注|备注|说明)[:：]/.test(line.trim())) {
      break;
    }

    // Lazy continuation line (wrapped sentence without blank line)
    appendTextLineToItem(activeItem, line.trim(), false);
    i++;
  }

  return { html: renderListNode(root), nextIndex: i };
}

function parseBlocks(lines) {
  const blocks = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    if (!line.trim()) {
      i++;
      continue;
    }

    // 1. Fenced code block (safe when unclosed at EOF during streaming)
    const fence = parseFenceOpen(line);
    if (fence) {
      const codeLines = [];
      i++;
      while (i < lines.length) {
        if (isFenceClose(lines[i], fence)) {
          i++;
          break;
        }
        codeLines.push(fence.indent > 0 ? stripIndentColumns(lines[i], fence.indent) : lines[i]);
        i++;
      }
      blocks.push(renderCodeBlock(fence.lang, codeLines));
      continue;
    }

    // 2. Horizontal rule (must precede list parsing so "* * *" stays <hr>)
    if (isHorizontalRule(line)) {
      blocks.push('<hr class="md-hr" />');
      i++;
      continue;
    }

    // 3. ATX Heading (# through ####, clamping #####/###### to h4)
    const headingMatch = line.match(HEADING_RE);
    if (headingMatch) {
      const level = Math.min(headingMatch[2].length, 4);
      blocks.push(`<h${level} class="md-h${level}">${renderInline(headingMatch[3])}</h${level}>`);
      i++;
      continue;
    }

    // 4. Multi-line blockquote (supports nested blocks recursively)
    if (BLOCKQUOTE_RE.test(line)) {
      const quoteLines = [];
      while (i < lines.length) {
        const qm = lines[i].match(BLOCKQUOTE_RE);
        if (!qm) break;
        quoteLines.push(qm[1]);
        i++;
      }
      const innerHtml = parseBlocks(quoteLines);
      blocks.push(`<blockquote class="md-blockquote">${innerHtml}</blockquote>`);
      continue;
    }

    // 5. GFM Table (EOF-safe without trailing newline)
    const tableResult = tryParseTable(lines, i);
    if (tableResult) {
      blocks.push(tableResult.html);
      i = tableResult.nextIndex;
      continue;
    }

    // 6. Nested unordered/ordered list (tight & loose)
    if (LIST_MARKER_RE.test(line)) {
      const listResult = parseList(lines, i);
      if (listResult) {
        blocks.push(listResult.html);
        i = listResult.nextIndex;
        continue;
      }
    }

    // 7. Paragraph (closes immediately on any single-newline block opener)
    const paraLines = [line];
    i++;
    while (i < lines.length && !isBlockOpener(lines, i)) {
      paraLines.push(lines[i]);
      i++;
    }
    blocks.push(`<p>${renderInlineLines(paraLines)}</p>`);
  }

  return blocks.join('\n');
}

export function renderMarkdown(content) {
  if (content === null || content === undefined || content === '') return '';
  const normalized = String(content).replace(/\r\n?/g, '\n');
  if (!normalized.trim()) return '';
  return parseBlocks(normalized.split('\n'));
}
