/**
 * Domain: Core UI State, DOM/API helpers, SSE Live Sync, Topbar Lamp & Project Switcher.
 * Defines: $, $$, esc, toast, api, switchTab, openSSE, setSseStatus, loadProjects, loadProjectSnapshot, renderAllViews
 * LoadedBy: web/index.html (1/6)
 */
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const STAGES = [
  { id: 0, label: 'Khởi tạo', role: 'PM', gate: 'Brief & Evidence' },
  { id: 1, label: 'Nghiệp vụ', role: 'BA + PM', gate: 'Gate #1 · Requirement' },
  { id: 2, label: 'Kiến trúc', role: 'Architect + PM', gate: 'Gate #2 · Chốt để Code' },
  { id: 3, label: 'Thi công', role: 'Coding Pool', gate: 'Wave Song Song' },
  { id: 4, label: 'Kiểm thử', role: 'QA', gate: 'Gate #3 · Chất lượng' },
  { id: 5, label: 'Bàn giao', role: 'Deploy', gate: 'Release Manifest' },
];

const ARTIFACT_CATALOG = [
  { kind: 'evidence', title: 'Evidence · Bằng chứng đầu vào', stage: 'Giai đoạn 0', role: 'User / PM' },
  { kind: 'requirement', title: 'Requirement · Đặc tả Nghiệp vụ', stage: 'Giai đoạn 1', role: 'BA' },
  { kind: 'adr', title: 'Architecture Decision (ADR)', stage: 'Giai đoạn 2', role: 'Architect' },
  { kind: 'api_contract', title: 'API / Interface Contract', stage: 'Giai đoạn 2', role: 'Architect' },
  { kind: 'task_contract', title: 'Task Contract · Wave DAG', stage: 'Giai đoạn 2', role: 'Architect' },
  { kind: 'spec_analysis', title: 'Spec-Kit Analysis · Đối chiếu chéo', stage: 'Giai đoạn 2', role: 'System' },
  { kind: 'source_code', title: 'Source Code · Worktree Diff', stage: 'Giai đoạn 3', role: 'Coding' },
  { kind: 'test_result', title: 'Test Result · Kiểm thử thật', stage: 'Giai đoạn 4', role: 'QA' },
  { kind: 'bug_ticket', title: 'Bug Ticket · Phiếu lỗi', stage: 'Giai đoạn 4', role: 'QA' },
  { kind: 'deployment_manifest', title: 'Deployment Manifest', stage: 'Giai đoạn 5', role: 'Deploy' },
];

const ROLE_DESC = {
  PM: 'Điều phối, trao đổi người dùng & điều kiện dừng',
  BA: 'Nghiệp vụ, Requirement, Evidence & User Flow',
  Architect: 'Kiến trúc, ADR, Interface Contract & Task DAG',
  Coding: 'Thi công song song trên Git Worktree',
  QA: 'Kiểm thử độc lập (khác model Coding) & Bug Ticket',
  Deploy: 'Đóng gói, cấu hình chạy & Deployment Manifest'
};

let projectList = [];
let activeProjectId = localStorage.getItem('ai_orch_active_project') || '';
let snapshot = null;
let eventSource = null;
let lastEventSeq = 0;

let activeTab = 'workspace';
let activeDrawer = 'context';
let drawerOpen = window.innerWidth >= 1220;
let boardView = 'list';
let selectedArtifactKind = 'requirement';
let artifactVersionsCache = [];
let selectedArtifactVersion = null;
let selectedEventSeq = null;
let showRawJson = false;
let diagramRenderSeq = 0;
let currentDiagram = null;
let diagramZoom = 1;

let aiState = null;
let liveWorkers = [];
const busyConnections = new Set();
let removingId = null;
let removingBusy = false;

function initMermaidTheme() {
  if (!window.mermaid) return;
  const isDark = document.documentElement.dataset.theme === 'dark';
  mermaid.initialize({
    startOnLoad: false,
    suppressErrorRendering: true,
    securityLevel: 'strict',
    theme: 'base',
    flowchart: { curve: 'basis', nodeSpacing: 42, rankSpacing: 52, padding: 14, useMaxWidth: true },
    sequence: { actorMargin: 48, messageMargin: 34, boxMargin: 10, useMaxWidth: true },
    themeVariables: isDark
      ? {
          background: '#151921',
          primaryColor: '#1b202a',
          primaryBorderColor: '#4b5563',
          primaryTextColor: '#f3f4f6',
          lineColor: '#94a3b8',
          secondaryColor: '#132a29',
          secondaryBorderColor: '#2dd4bf',
          tertiaryColor: '#1f2633',
          clusterBkg: '#11151c',
          clusterBorder: '#374051',
          edgeLabelBackground: '#151921',
          actorBkg: '#1b202a',
          actorBorder: '#4b5563',
          actorTextColor: '#f3f4f6',
          signalColor: '#cbd5e1',
          signalTextColor: '#f3f4f6',
          labelBoxBkgColor: '#1b202a',
          labelBoxBorderColor: '#374051',
          labelTextColor: '#e5e7eb',
          fontFamily: '-apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif',
          fontSize: '12.5px',
        }
      : {
          background: '#ffffff',
          primaryColor: '#f8f8f6',
          primaryBorderColor: '#2d3142',
          primaryTextColor: '#1f2430',
          lineColor: '#5c6478',
          secondaryColor: '#fff5f2',
          secondaryBorderColor: '#bf4520',
          tertiaryColor: '#f3f4f6',
          clusterBkg: '#fafaf8',
          clusterBorder: '#cbd5e1',
          edgeLabelBackground: '#ffffff',
          fontFamily: '-apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif',
          fontSize: '12.5px',
        },
  });
}

function syncCrossAppThemeLinks(pref) {
  ['#managerLink', '#managerInlineLink', 'a[href^="/docs"]'].forEach((sel) => {
    const a = $(sel);
    if (!a || !a.getAttribute('href')) return;
    try {
      const u = new URL(a.href, window.location.origin);
      u.searchParams.set('theme', pref);
      a.href = u.toString();
    } catch (_) {}
  });
}

function applyThemePreference(pref, rerenderDiagrams = false) {
  const clean = ['system', 'light', 'dark'].includes(pref) ? pref : 'system';
  const prefersDark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
  const resolved = clean === 'system' ? (prefersDark ? 'dark' : 'light') : clean;
  document.documentElement.dataset.themePref = clean;
  document.documentElement.dataset.theme = resolved;
  try { localStorage.setItem('ai_orch_theme', clean); } catch (_) {}
  syncCrossAppThemeLinks(clean);
  $$('#themeSegmented [data-theme-set]').forEach((btn) => {
    const active = btn.dataset.themeSet === clean;
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-pressed', String(active));
  });
  initMermaidTheme();
  if (rerenderDiagrams && activeTab === 'artifacts' && typeof renderArtifacts === 'function') {
    renderArtifacts();
  }
}

initMermaidTheme();
{
  let urlTheme = '';
  try { urlTheme = new URLSearchParams(window.location.search).get('theme') || ''; } catch (_) {}
  const initialTheme = ['system', 'light', 'dark'].includes(urlTheme)
    ? urlTheme
    : (localStorage.getItem('ai_orch_theme') || 'system');
  applyThemePreference(initialTheme, false);
}
$$('#themeSegmented [data-theme-set]').forEach((btn) => {
  btn.addEventListener('click', () => applyThemePreference(btn.dataset.themeSet, true));
});
if (window.matchMedia) {
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
    if ((localStorage.getItem('ai_orch_theme') || 'system') === 'system') {
      applyThemePreference('system', true);
    }
  });
}

function toast(text) {
  const el = $('#toast');
  el.textContent = text;
  el.style.display = 'block';
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { el.style.display = 'none'; }, 3400);
}

function fmtTime(isoStr) {
  if (!isoStr) return '';
  const d = new Date(isoStr);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleTimeString('vi-VN', { hour12: false });
}

function elapsedSince(isoStr) {
  if (!isoStr) return '';
  const secs = Math.max(0, Math.floor((Date.now() - new Date(isoStr).getTime()) / 1000));
  return secs < 60 ? `${secs}s` : `${Math.floor(secs / 60)}m ${secs % 60}s`;
}

async function api(path, options = {}) {
  const r = await fetch('/api/' + path, { headers: { 'Content-Type': 'application/json' }, ...options });
  const d = await r.json();
  if (!r.ok) throw Error(typeof d.detail === 'string' ? d.detail : JSON.stringify(d.detail));
  return d;
}

function statusDot(status) {
  const cls = ['approved', 'completed', 'ok', 'resolved'].includes(status)
    ? 'ok'
    : ['in_review', 'blocked', 'escalated', 'running', 'pending'].includes(status)
      ? 'warn'
      : ['error', 'failed'].includes(status)
        ? 'danger'
        : '';
  return `<span class="dot ${cls}"></span>`;
}

function statusTag(status) {
  if (status === 'approved') return '<span class="tag ok">Đã duyệt</span>';
  if (status === 'in_review') return '<span class="tag warn">Chờ duyệt</span>';
  if (status === 'superseded') return '<span class="tag">Phiên bản cũ</span>';
  if (status === 'draft') return '<span class="tag">Bản nháp</span>';
  return '<span class="tag">Chưa tạo</span>';
}

/* ==================== NAVIGATION ==================== */
let lastScrolledProjectId = '';

function isChatNearBottom(threshold = 130) {
  const sc = $('#chatScroll');
  if (!sc) return true;
  return sc.scrollHeight - sc.scrollTop - sc.clientHeight <= threshold;
}

function updateScrollBottomBtn() {
  const btn = $('#scrollBottomBtn');
  const sc = $('#chatScroll');
  if (!btn || !sc) return;
  const hasOverflow = sc.scrollHeight > sc.clientHeight + 80;
  btn.classList.toggle('visible', hasOverflow && !isChatNearBottom(140));
}

function scrollChatToBottom(smooth = false) {
  const sc = $('#chatScroll');
  if (!sc) return;
  requestAnimationFrame(() => {
    sc.scrollTo({ top: sc.scrollHeight, behavior: smooth ? 'smooth' : 'auto' });
    updateScrollBottomBtn();
  });
}

$('#chatScroll')?.addEventListener('scroll', updateScrollBottomBtn, { passive: true });
$('#scrollBottomBtn')?.addEventListener('click', () => scrollChatToBottom(true));

function formatInlineMd(text) {
  let s = String(text || '');
  // Preserve inline code spans FIRST so underscores/asterisks inside identifiers never format as emphasis
  const codeTokens = [];
  s = s.replace(/`([^`\n]+)`/g, (_, inner) => {
    const idx = codeTokens.push(inner) - 1;
    return `\u0000CODE${idx}\u0000`;
  });
  // Preserve local file:/// references as clickable inline chips
  const fileTokens = [];
  s = s.replace(/\[([^\]]+)\]\(file:\/\/\/[^)]*?(?:#(L\d+(?:-L?\d+)?))?\)/g, (_, name, lines) => {
    const idx = fileTokens.push({ name: name.trim(), lines: lines || '' }) - 1;
    return `\u0000FILE${idx}\u0000`;
  });
  // Preserve safe external http(s) links
  const linkTokens = [];
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) => {
    const idx = linkTokens.push({ label, url }) - 1;
    return `\u0000LINK${idx}\u0000`;
  });

  // Escape HTML BEFORE applying emphasis tags (100% XSS-safe)
  s = esc(s);
  s = s.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/~~(.+?)~~/g, '<del>$1</del>');
  s = s.replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,!?:;]|$)/g, '$1<em>$2</em>');

  // Restore tokens
  s = s.replace(/\u0000LINK(\d+)\u0000/g, (_, i) => {
    const item = linkTokens[Number(i)];
    return `<a href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">${esc(item.label)}</a>`;
  });
  s = s.replace(/\u0000FILE(\d+)\u0000/g, (_, i) => {
    const item = fileTokens[Number(i)];
    const display = item.lines ? `${item.name}:${item.lines}` : item.name;
    return `<button type="button" class="md-file-ref" data-md-file="${esc(item.name)}" data-md-lines="${esc(item.lines)}" title="Mở xem tệp ${esc(display)}">${esc(display)}</button>`;
  });
  s = s.replace(/\u0000CODE(\d+)\u0000/g, (_, i) => `<code>${esc(codeTokens[Number(i)])}</code>`);
  return s;
}

function renderMarkdown(text) {
  let raw = String(text || '').replace(/\r\n/g, '\n');
  if (!raw.trim()) return '';

  // Step A: Extract fenced code blocks before block parsing
  const blocks = [];
  raw = raw.replace(/```([A-Za-z0-9_+-]*)\n([\s\S]*?)```/g, (_, lang, body) => {
    const idx = blocks.push({ lang: (lang || 'text').toLowerCase(), body: body.replace(/\n$/, '') }) - 1;
    return `\n\u0000BLOCK${idx}\u0000\n`;
  });

  // Gentle readability split for long unbroken single-paragraph walls with no Markdown structure
  const hasBlockMd = /(?:^|\n)(?:#{1,4}\s|[-*•]\s|\d+\.\s|>\s|\|.*\||---)/.test(raw);
  if (!hasBlockMd && !raw.includes('\n\n') && raw.length > 380) {
    const sents = raw.trim().split(/(?<=[.!?])\s+(?=[A-ZĐÀ-Ỹ0-9])/).filter(Boolean);
    if (sents.length >= 3) {
      raw = sents.map((x) => `- ${x}`).join('\n');
    }
  }

  const lines = raw.split('\n');
  const out = [];
  let i = 0;

  const isTableSep = (line) => /^\s*\|?(?:\s*:?-+:?\s*\|)+\s*:?-*:?\s*\|?\s*$/.test(line || '');
  const splitRow = (line) => line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim());

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      i++;
      continue;
    }

    // Fenced code block placeholder
    const bMatch = trimmed.match(/^\u0000BLOCK(\d+)\u0000$/);
    if (bMatch) {
      const blk = blocks[Number(bMatch[1])];
      out.push(
        `<div class="md-code-block">`
        + `<div class="md-code-head"><span class="md-code-lang">${esc(blk.lang)}</span>`
        + `<button type="button" class="md-copy-btn">Copy</button></div>`
        + `<pre><code>${esc(blk.body)}</code></pre>`
        + `</div>`
      );
      i++;
      continue;
    }

    // Horizontal rule
    if (/^(?:---|\*\*\*|___)\s*$/.test(trimmed)) {
      out.push('<hr class="md-hr">');
      i++;
      continue;
    }

    // Headings
    const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (hMatch) {
      const lvl = hMatch[1].length;
      const tag = lvl <= 1 ? 'h3' : lvl === 2 ? 'h4' : lvl === 3 ? 'h5' : 'h6';
      out.push(`<${tag} class="md-h md-h${lvl}">${formatInlineMd(hMatch[2].trim())}</${tag}>`);
      i++;
      continue;
    }

    // Blockquote
    if (/^>\s?/.test(trimmed)) {
      const qLines = [];
      while (i < lines.length && /^>\s?/.test(lines[i].trim())) {
        qLines.push(formatInlineMd(lines[i].trim().replace(/^>\s?/, '')));
        i++;
      }
      out.push(`<blockquote class="md-quote">${qLines.join('<br>')}</blockquote>`);
      continue;
    }

    // GFM Table
    if (trimmed.includes('|') && i + 1 < lines.length && isTableSep(lines[i + 1])) {
      const headers = splitRow(trimmed);
      i += 2;
      const bodyRows = [];
      while (i < lines.length && lines[i].trim().includes('|') && lines[i].trim() !== '') {
        bodyRows.push(splitRow(lines[i]));
        i++;
      }
      out.push(
        `<div class="md-table-wrap"><table class="md-table">`
        + `<thead><tr>${headers.map((h) => `<th>${formatInlineMd(h)}</th>`).join('')}</tr></thead>`
        + `<tbody>${bodyRows.map((r) => `<tr>${headers.map((_, ci) => `<td>${formatInlineMd(r[ci] || '')}</td>`).join('')}</tr>`).join('')}</tbody>`
        + `</table></div>`
      );
      continue;
    }

    // Unordered or Ordered List (with 1-level nesting support)
    const ulMatch = line.match(/^(\s*)[-*•]\s+(.+)$/);
    const olMatch = line.match(/^(\s*)\d+\.\s+(.+)$/);
    if (ulMatch || olMatch) {
      const isOrdered = Boolean(olMatch);
      const listTag = isOrdered ? 'ol' : 'ul';
      const baseIndent = (ulMatch || olMatch)[1].length;
      const items = [];
      while (i < lines.length) {
        const cur = lines[i];
        const mItem = isOrdered
          ? cur.match(/^(\s*)\d+\.\s+(.+)$/)
          : cur.match(/^(\s*)[-*•]\s+(.+)$/);
        const mNested = cur.match(/^(\s+)(?:[-*•]|\d+\.)\s+(.+)$/);
        if (mItem && mItem[1].length <= baseIndent + 1) {
          items.push({ text: formatInlineMd(mItem[2]), sub: [] });
          i++;
        } else if (mNested && mNested[1].length >= baseIndent + 2 && items.length) {
          items[items.length - 1].sub.push(formatInlineMd(mNested[2]));
          i++;
        } else if (mItem && mItem[1].length > baseIndent + 1 && items.length) {
          items[items.length - 1].sub.push(formatInlineMd(mItem[2]));
          i++;
        } else {
          break;
        }
      }
      out.push(
        `<${listTag} class="md-list">${items.map((it) => {
          const subHtml = it.sub.length
            ? `<ul class="md-list md-sublist">${it.sub.map((s) => `<li>${s}</li>`).join('')}</ul>`
            : '';
          return `<li>${it.text}${subHtml}</li>`;
        }).join('')}</${listTag}>`
      );
      continue;
    }

    // Paragraph (gather contiguous non-special lines)
    const pLines = [];
    while (i < lines.length) {
      const cur = lines[i];
      const ct = cur.trim();
      if (!ct) break;
      if (
        /^\u0000BLOCK\d+\u0000$/.test(ct)
        || /^(?:---|\*\*\*|___)\s*$/.test(ct)
        || /^#{1,4}\s+/.test(ct)
        || /^>\s?/.test(ct)
        || /^(\s*)[-*•]\s+/.test(cur)
        || /^(\s*)\d+\.\s+/.test(cur)
        || (ct.includes('|') && i + 1 < lines.length && isTableSep(lines[i + 1]))
      ) {
        break;
      }
      pLines.push(formatInlineMd(ct));
      i++;
    }
    if (pLines.length) {
      out.push(`<p class="md-p">${pLines.join('<br>')}</p>`);
    }
  }

  return out.join('');
}

function formatMessageHtml(text) {
  return renderMarkdown(text);
}

window.renderMarkdown = renderMarkdown;
window.formatInlineMd = formatInlineMd;

const fpState = {
  projectId: '',
  path: '',
  mode: 'content',
  offset: 1,
  limit: 400,
  startLine: 1,
  endLine: 0,
  totalLines: 0,
  mtime: null,
  source: '',
  content: '',
  hasMore: false,
  hasDiff: false,
  linesHint: '',
  timer: null,
};

function stopFilePreviewAuto() {
  if (fpState.timer) {
    clearInterval(fpState.timer);
    fpState.timer = null;
  }
}

function fmtBytesKb(bytes) {
  const b = Number(bytes || 0);
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  return `${(b / (1024 * 1024)).toFixed(2)} MB`;
}

function buildGutterText(startLine, endLine) {
  if (!endLine || endLine < startLine) return '';
  const count = endLine - startLine + 1;
  const nums = new Array(count);
  for (let i = 0; i < count; i += 1) nums[i] = String(startLine + i);
  return nums.join('\n');
}

function parseLinesHintOffset(linesHint) {
  const m = String(linesHint || '').match(/(\d+)/);
  if (!m) return 1;
  const n = Number(m[1]);
  return Number.isFinite(n) && n > 1 ? Math.max(1, n - 15) : 1;
}

function syncFilePreviewControls() {
  const badge = $('#filePreviewSourceBadge');
  const btnContent = $('#filePreviewModeContent');
  const btnDiff = $('#filePreviewModeDiff');
  const autoWrap = $('#filePreviewAutoWrap');
  const pager = $('#filePreviewPager');
  const pagerInfo = $('#filePreviewPagerInfo');
  const moreBtn = $('#filePreviewMoreBtn');
  const tailBtn = $('#filePreviewTailBtn');
  const isWt = String(fpState.source || '').startsWith('worktree:');

  if (badge) {
    if (!fpState.source) {
      badge.hidden = true;
    } else if (isWt) {
      const wtName = fpState.source.slice('worktree:'.length);
      badge.hidden = false;
      badge.className = 'tag worktree';
      badge.textContent = `● Worktree ${wtName} · đang viết`;
    } else {
      badge.hidden = false;
      badge.className = 'tag ok';
      badge.textContent = 'Nhánh main';
    }
  }
  if (btnContent && btnDiff) {
    const showModes = Boolean(fpState.hasDiff);
    btnContent.hidden = !showModes;
    btnDiff.hidden = !showModes;
    btnContent.classList.toggle('primary', fpState.mode === 'content');
    btnDiff.classList.toggle('primary', fpState.mode === 'diff');
  }
  if (autoWrap) {
    autoWrap.hidden = !isWt || fpState.mode !== 'content';
    if (autoWrap.hidden) {
      const chk = $('#filePreviewAutoChk');
      if (chk) chk.checked = false;
      stopFilePreviewAuto();
    }
  }
  if (pager && pagerInfo && moreBtn && tailBtn) {
    const showPager = fpState.mode === 'content' && (fpState.hasMore || fpState.startLine > 1);
    pager.hidden = !showPager;
    if (showPager) {
      pagerInfo.textContent = `Đang hiển thị dòng ${fpState.startLine}–${fpState.endLine} / ${fpState.totalLines}`;
      moreBtn.hidden = !fpState.hasMore;
      tailBtn.hidden = fpState.endLine >= fpState.totalLines;
    }
  }
}

async function loadFilePreview({ append = false, offsetOverride = null, silent = false } = {}) {
  const dlg = $('#filePreviewDialog');
  const gutterEl = $('#filePreviewGutter');
  const codeEl = $('#filePreviewCode');
  if (!dlg || !codeEl || !fpState.projectId || !fpState.path) return;

  const reqOffset = offsetOverride !== null ? offsetOverride : (append ? fpState.endLine + 1 : fpState.offset);
  const qs = new URLSearchParams({
    path: fpState.path,
    offset: String(reqOffset),
    limit: String(fpState.limit),
    mode: fpState.mode,
    prefer_worktree: 'true',
  });
  if (silent && fpState.mode === 'content' && fpState.mtime != null && !append) {
    qs.set('if_mtime', String(fpState.mtime));
  }
  if (!silent && !append) {
    $('#filePreviewMeta').textContent = 'Đang tải từ Git Workspace / Worktree…';
    codeEl.textContent = 'Đang đọc tệp…';
    if (gutterEl) { gutterEl.textContent = ''; gutterEl.hidden = true; }
  }
  try {
    const res = await api(`projects/${encodeURIComponent(fpState.projectId)}/workspace/files?${qs.toString()}`);
    if (res.unchanged) return;

    fpState.path = res.path || fpState.path;
    fpState.source = res.source || 'main';
    fpState.mtime = res.mtime ?? null;
    fpState.hasDiff = Boolean(res.has_diff);
    fpState.totalLines = Number(res.total_lines || 0);
    fpState.hasMore = Boolean(res.has_more);
    $('#filePreviewTitle').textContent = fpState.linesHint ? `${fpState.path} · ${fpState.linesHint}` : fpState.path;

    if (res.is_binary) {
      fpState.content = '';
      fpState.startLine = 1;
      fpState.endLine = 0;
      dlg.dataset.rawContent = '';
      if (gutterEl) { gutterEl.textContent = ''; gutterEl.hidden = true; }
      codeEl.textContent = `Tệp nhị phân (${fmtBytesKb(res.size_bytes)}) — không thể xem dạng văn bản.`;
      $('#filePreviewMeta').textContent = `${fpState.path} · Nhị phân · ${fmtBytesKb(res.size_bytes)}`;
      syncFilePreviewControls();
      return;
    }

    if (fpState.mode === 'diff') {
      const diffTxt = String(res.content ?? '');
      fpState.content = diffTxt;
      dlg.dataset.rawContent = diffTxt;
      if (gutterEl) { gutterEl.textContent = ''; gutterEl.hidden = true; }
      if (typeof renderColoredUnifiedDiff === 'function' && diffTxt) {
        codeEl.innerHTML = renderColoredUnifiedDiff(diffTxt);
      } else {
        codeEl.textContent = diffTxt || '(Không có khác biệt so với nhánh main)';
      }
      $('#filePreviewMeta').textContent = `${fpState.path} · Unified Diff · ${fmtBytesKb(res.size_bytes)}${res.truncated_bytes ? ' · Đã cắt gọn' : ''}`;
      syncFilePreviewControls();
      return;
    }

    const chunk = String(res.content ?? '');
    if (append && fpState.content) {
      const sep = fpState.content.endsWith('\n') ? '' : '\n';
      fpState.content = fpState.content + sep + chunk;
      fpState.endLine = Number(res.end_line || fpState.endLine);
    } else {
      fpState.content = chunk;
      fpState.startLine = Number(res.start_line || 1);
      fpState.endLine = Number(res.end_line || 0);
      fpState.offset = fpState.startLine;
    }
    dlg.dataset.rawContent = fpState.content;
    if (gutterEl) {
      gutterEl.hidden = fpState.endLine === 0;
      gutterEl.textContent = buildGutterText(fpState.startLine, fpState.endLine);
    }
    codeEl.textContent = fpState.content || '(Tệp rỗng)';
    const truncNote = res.truncated_bytes ? ' · Đã cắt gọn 160 KB' : '';
    $('#filePreviewMeta').textContent = `${fpState.path} · Dòng ${fpState.startLine}–${fpState.endLine}/${fpState.totalLines} · ${fmtBytesKb(res.size_bytes)}${truncNote}`;
    syncFilePreviewControls();
  } catch (err) {
    if (silent) return;
    if (gutterEl) { gutterEl.textContent = ''; gutterEl.hidden = true; }
    $('#filePreviewMeta').textContent = 'Không đọc được tệp';
    codeEl.textContent = `Không tìm thấy tệp "${fpState.path}" trong Git Workspace hoặc Worktree.\nChi tiết: ${err.message}`;
    syncFilePreviewControls();
  }
}

async function openWorkspaceFilePreview(fileRef, linesHint = '') {
  const dlg = $('#filePreviewDialog');
  if (!dlg || !snapshot?.project?.id) return;
  stopFilePreviewAuto();
  const autoChk = $('#filePreviewAutoChk');
  if (autoChk) autoChk.checked = false;

  const srcArt = (snapshot.artifacts || []).find((a) => a.kind === 'source_code');
  const tree = (srcArt?.data_json?.file_tree) || [];
  const normRef = String(fileRef || '').trim().replace(/^\.\//, '');
  let targetPath = normRef;
  if (tree.length && !tree.includes(normRef)) {
    const bySuffix = tree.find((f) => f === normRef || f.endsWith('/' + normRef) || f.split('/').pop() === normRef.split('/').pop());
    if (bySuffix) targetPath = bySuffix;
  }
  fpState.projectId = snapshot.project.id;
  fpState.path = targetPath;
  fpState.mode = 'content';
  fpState.offset = parseLinesHintOffset(linesHint);
  fpState.startLine = fpState.offset;
  fpState.endLine = 0;
  fpState.totalLines = 0;
  fpState.mtime = null;
  fpState.source = '';
  fpState.content = '';
  fpState.hasMore = false;
  fpState.hasDiff = false;
  fpState.linesHint = linesHint || '';

  $('#filePreviewTitle').textContent = linesHint ? `${targetPath} · ${linesHint}` : targetPath;
  dlg.dataset.rawContent = '';
  if (!dlg.open) dlg.showModal();
  await loadFilePreview({ append: false, offsetOverride: fpState.offset });
}
window.openWorkspaceFilePreview = openWorkspaceFilePreview;

document.addEventListener('click', (e) => {
  const copyBtn = e.target.closest('.md-copy-btn');
  if (copyBtn) {
    const code = copyBtn.closest('.md-code-block')?.querySelector('pre code')?.textContent || '';
    if (code && navigator.clipboard) {
      navigator.clipboard.writeText(code).then(() => {
        const old = copyBtn.textContent;
        copyBtn.textContent = 'Đã copy ✓';
        setTimeout(() => { copyBtn.textContent = old; }, 1600);
      }).catch(() => {});
    }
    return;
  }
  const fileBtn = e.target.closest('.md-file-ref, [data-preview-file]');
  if (fileBtn) {
    const ref = fileBtn.dataset.mdFile || fileBtn.dataset.previewFile || '';
    const lines = fileBtn.dataset.mdLines || '';
    if (ref) openWorkspaceFilePreview(ref, lines);
  }
});

$('#closeFilePreviewDialog')?.addEventListener('click', () => {
  stopFilePreviewAuto();
  $('#filePreviewDialog')?.close();
});
$('#filePreviewDialog')?.addEventListener('close', stopFilePreviewAuto);
$('#refreshFilePreviewBtn')?.addEventListener('click', () => {
  fpState.mtime = null;
  loadFilePreview({ append: false, offsetOverride: fpState.mode === 'content' ? fpState.startLine : 1 });
});
$('#filePreviewModeContent')?.addEventListener('click', () => {
  if (fpState.mode === 'content') return;
  fpState.mode = 'content';
  fpState.mtime = null;
  loadFilePreview({ append: false, offsetOverride: fpState.startLine || 1 });
});
$('#filePreviewModeDiff')?.addEventListener('click', () => {
  if (fpState.mode === 'diff') return;
  fpState.mode = 'diff';
  loadFilePreview({ append: false, offsetOverride: 1 });
});
$('#filePreviewMoreBtn')?.addEventListener('click', () => {
  loadFilePreview({ append: true, offsetOverride: fpState.endLine + 1 });
});
$('#filePreviewTailBtn')?.addEventListener('click', () => {
  fpState.mtime = null;
  loadFilePreview({ append: false, offsetOverride: -1 });
});
$('#filePreviewAutoChk')?.addEventListener('change', (e) => {
  stopFilePreviewAuto();
  if (e.target.checked) {
    fpState.timer = setInterval(() => {
      if (!$('#filePreviewDialog')?.open) {
        stopFilePreviewAuto();
        return;
      }
      loadFilePreview({ append: false, offsetOverride: fpState.startLine || 1, silent: true });
    }, 3000);
  }
});
$('#copyFilePreviewBtn')?.addEventListener('click', () => {
  const raw = $('#filePreviewDialog')?.dataset?.rawContent || '';
  if (raw && navigator.clipboard) {
    navigator.clipboard.writeText(raw).then(() => toast('Đã copy nội dung tệp'));
  }
});

function switchTab(tab) {
  activeTab = tab;
  $$('.nav-item').forEach((btn) => btn.classList.toggle('active', btn.dataset.tab === tab));
  $$('.tab-view').forEach((view) => { view.hidden = view.id !== 'tab-' + tab; });
  if (tab === 'workspace') {
    renderWorkspace({ forceScrollBottom: true });
  } else if (tab === 'memory' && window.loadCompanyLessons) {
    window.loadCompanyLessons();
  } else if (tab === 'executive' && window.loadExecutiveOverview) {
    window.loadExecutiveOverview();
  }
  if (tab === 'artifacts') renderArtifacts();
  if (tab === 'board') renderBoard();
  if (tab === 'events') renderEvents();
  if (tab === 'ai') {
    renderAI();
    syncAndRefreshAI(false).catch(() => {});
    if (typeof refreshPlugins === 'function') refreshPlugins();
  }
}

$$('.nav-item').forEach((btn) => { btn.onclick = () => switchTab(btn.dataset.tab); });
$$('[data-goto-tab]').forEach((btn) => { btn.onclick = () => switchTab(btn.dataset.gotoTab); });

function syncDrawerState() {
  const shell = $('#workspaceShell');
  const btn = $('#toggleDrawerBtn');
  if (shell) shell.classList.toggle('drawer-closed', !drawerOpen);
  if (btn) {
    btn.textContent = drawerOpen ? 'Ẩn ngữ cảnh' : 'Hiện ngữ cảnh';
    btn.setAttribute('aria-pressed', String(drawerOpen));
  }
}
syncDrawerState();

$('#toggleDrawerBtn').onclick = () => {
  drawerOpen = !drawerOpen;
  syncDrawerState();
};

$$('.drawer-tab').forEach((btn) => {
  btn.onclick = () => {
    activeDrawer = btn.dataset.drawer;
    $$('.drawer-tab').forEach((b) => b.classList.toggle('active', b.dataset.drawer === activeDrawer));
    $('#drawer-context').hidden = activeDrawer !== 'context';
    $('#drawer-team').hidden = activeDrawer !== 'team';
  };
});

/* ==================== PROJECTS & SSE LIVE SYNC ==================== */
function setSseStatus(state) {
  const tag = $('#sseStatusTag');
  if (!tag) return;
  if (state === 'live') {
    tag.className = 'tag ok';
    tag.textContent = '● Live';
  } else if (state === 'reconnecting') {
    tag.className = 'tag warn';
    tag.textContent = '● Đang nối lại…';
  } else {
    tag.className = 'tag danger';
    tag.textContent = '● Mất kết nối';
  }
}

function closeSSE() {
  if (eventSource) { eventSource.close(); eventSource = null; }
}

let snapshotInFlight = null;
let snapshotInFlightPid = '';
let snapshotQueued = false;
let sseDebounceTimer = null;

function scheduleSnapshotRefresh(projectId, delayMs = 300) {
  clearTimeout(sseDebounceTimer);
  sseDebounceTimer = setTimeout(() => {
    sseDebounceTimer = null;
    if (activeProjectId !== projectId) return;
    const nearBottom = isChatNearBottom(140);
    loadProjectSnapshot(projectId, false)
      .then(() => {
        if (activeTab === 'workspace' && nearBottom) {
          scrollChatToBottom(true);
        } else {
          updateScrollBottomBtn();
        }
      })
      .catch(() => {});
  }, delayMs);
}

function openSSE(projectId) {
  closeSSE();
  if (sseDebounceTimer) { clearTimeout(sseDebounceTimer); sseDebounceTimer = null; }
  if (!projectId) {
    setSseStatus('offline');
    return;
  }
  setSseStatus('reconnecting');
  const es = new EventSource(`/api/projects/${projectId}/events/stream?after_seq=${lastEventSeq}`);
  let openedOnce = false;
  es.onopen = () => {
    setSseStatus('live');
    if (openedOnce) {
      scheduleSnapshotRefresh(projectId, 150);
    }
    openedOnce = true;
  };
  es.addEventListener('ready', () => {
    setSseStatus('live');
  });
  es.onerror = () => {
    setSseStatus(es.readyState === EventSource.CLOSED ? 'offline' : 'reconnecting');
  };
  es.addEventListener('domain_event', (e) => {
    setSseStatus('live');
    try {
      const ev = JSON.parse(e.data);
      if (ev.seq && ev.seq > lastEventSeq) lastEventSeq = ev.seq;
      // Live reasoning stream (`ai.activity`) is updated smoothly in-place by `patchLiveReasoningInChat()`.
      // Never rebuild the entire workspace chat DOM on every streaming token/tool tick!
      if (ev.event_type === 'ai.activity') return;
      scheduleSnapshotRefresh(projectId, 300);
    } catch { /* ignore */ }
  });
  eventSource = es;
}

$('#syncNowBtn')?.addEventListener('click', async () => {
  const btn = $('#syncNowBtn');
  if (btn) btn.disabled = true;
  try {
    if (activeProjectId) {
      await loadProjectSnapshot(activeProjectId, false);
      if (!eventSource || eventSource.readyState === EventSource.CLOSED) {
        openSSE(activeProjectId);
      }
      toast('Đã đồng bộ trạng thái mới nhất');
    } else {
      await loadProjects();
    }
  } catch (err) {
    toast(err.message);
  } finally {
    if (btn) btn.disabled = false;
  }
});

// Safety-net sync every 5s whenever any ticket is still pending/running so UI never freezes if SSE drops
setInterval(() => {
  if (!snapshot || !activeProjectId) return;
  const hasActive = (snapshot.jobs || []).some((j) => j.status === 'running' || j.status === 'pending');
  if (hasActive) {
    loadProjectSnapshot(activeProjectId, false).catch(() => {});
  }
}, 5000);

async function loadProjects() {
  projectList = await api('projects');
  if (!projectList.length) {
    activeProjectId = '';
    snapshot = null;
    closeSSE();
    renderProjectSwitcher();
    renderAllViews();
    return;
  }
  if (!projectList.some((p) => p.id === activeProjectId)) {
    activeProjectId = projectList[0].id;
  }
  localStorage.setItem('ai_orch_active_project', activeProjectId);
  renderProjectSwitcher();
  await loadProjectSnapshot(activeProjectId, true);
}

async function loadProjectSnapshot(projectId, reconnectSSE = false) {
  if (!reconnectSSE && snapshotInFlight && snapshotInFlightPid === projectId) {
    snapshotQueued = true;
    return snapshotInFlight;
  }
  const runFetch = (async () => {
    const data = await api('projects/' + projectId);
    if (projectId !== activeProjectId && !reconnectSSE) return data;
    snapshot = data;
    const seqs = (snapshot.events || []).map((e) => Number(e.seq || 0));
    lastEventSeq = seqs.length ? Math.max(...seqs) : 0;
    if (reconnectSSE) {
      selectedArtifactVersion = null;
      openSSE(projectId);
    }
    updateNavBadges();
    renderAllViews();
    return data;
  })();
  snapshotInFlight = runFetch;
  snapshotInFlightPid = projectId;
  try {
    return await runFetch;
  } finally {
    if (snapshotInFlight === runFetch) {
      snapshotInFlight = null;
      snapshotInFlightPid = '';
      if (snapshotQueued && activeProjectId === projectId) {
        snapshotQueued = false;
        setTimeout(() => loadProjectSnapshot(projectId, false).catch(() => {}), 80);
      } else {
        snapshotQueued = false;
      }
    }
  }
}

function renderProjectSwitcher() {
  if (!projectList.length) {
    $('#projectSelect').innerHTML = '<option value="">Chưa có dự án</option>';
    return;
  }
  $('#projectSelect').innerHTML = projectList.map((p) =>
    `<option value="${esc(p.id)}" ${p.id === activeProjectId ? 'selected' : ''}>${esc(p.name)}</option>`
  ).join('');
}

$('#projectSelect').onchange = async () => {
  activeProjectId = $('#projectSelect').value;
  if (!activeProjectId) return;
  localStorage.setItem('ai_orch_active_project', activeProjectId);
  await loadProjectSnapshot(activeProjectId, true);
};

function updateNavBadges() {
  $('#navArtifactCount').textContent = snapshot ? (snapshot.artifacts.length + (snapshot.evidence.length ? 1 : 0)) : 0;
  $('#navJobCount').textContent = snapshot ? snapshot.jobs.length : 0;
  $('#navEventCount').textContent = snapshot ? snapshot.events.length : 0;
  $('#navAiCount').textContent = aiState ? aiState.connections.length : 0;
}

function renderAllViews() {
  updateNavBadges();
  if (activeTab === 'workspace') renderWorkspace();
  if (activeTab === 'artifacts') renderArtifacts();
  if (activeTab === 'board') renderBoard();
  if (activeTab === 'events') renderEvents();
  if (typeof refreshFlightTracker === 'function') refreshFlightTracker();
  if (typeof renderOnboardingBanner === 'function') renderOnboardingBanner();
  if (openJobModalId && $('#jobDialog')?.open) {
    const fresh = (snapshot?.jobs || []).find((j) => j.id === openJobModalId);
    if (fresh) renderJobModalContent(fresh);
  }
}

/* Create & Delete Project */
$('#newProjectBtn').onclick = () => {
  $('#newProjectForm').reset();
  if (typeof renderNewProjectPluginsPicker === 'function') renderNewProjectPluginsPicker();
  $('#projectDialog').showModal();
};
$('#cancelProjectBtn').onclick = () => $('#projectDialog').close();
$('#newProjType')?.addEventListener('change', () => {
  if ($('#newProjType').value === 'Mobile / Desktop App' && $('#newProjRuntimeStack')) {
    $('#newProjRuntimeStack').value = 'flutter-mobile';
    if (typeof renderNewProjectPluginsPicker === 'function') renderNewProjectPluginsPicker();
  }
});
$('#newProjectForm').onsubmit = async (e) => {
  e.preventDefault();
  const btn = $('#newProjectForm button[type="submit"]');
  btn.disabled = true;
  try {
    const enabledPlugins = [...document.querySelectorAll('[data-new-proj-plugin]:checked')].map((el) => el.dataset.newProjPlugin);
    const pol = { runtime_stack: $('#newProjRuntimeStack')?.value || 'python-fastapi' };
    if (enabledPlugins.length) {
      pol.enabled_plugins = enabledPlugins;
      pol.network_install = 'allow';
    }
    const created = await api('projects', {
      method: 'POST',
      body: JSON.stringify({
        name: $('#newProjName').value.trim(),
        product_type: $('#newProjType').value,
        oversight_mode: $('#newProjOversight')?.value || 'steer',
        policy_json: pol,
        workspace_path: $('#newProjPath').value.trim(),
        import_repo_url: ($('#newProjRepoUrl')?.value || '').trim(),
        import_repo_branch: ($('#newProjRepoBranch')?.value || '').trim(),
        description: $('#newProjBrief').value.trim(),
      })
    });
    $('#projectDialog').close();
    activeProjectId = created.project.id;
    localStorage.setItem('ai_orch_active_project', activeProjectId);
    await loadProjects();
    switchTab('workspace');
    toast('Đã tạo dự án và gửi brief cho PM');
  } catch (err) {
    toast(err.message);
  } finally {
    btn.disabled = false;
  }
};

$('#deleteProjectBtn').onclick = async () => {
  if (!snapshot) return;
  if (!window.confirm(`Xóa vĩnh viễn dự án "${snapshot.project.name}" cùng toàn bộ hồ sơ và lịch sử?`)) return;
  try {
    await api('projects/' + snapshot.project.id, { method: 'DELETE' });
    await loadProjects();
    toast('Đã xóa dự án');
  } catch (err) { toast(err.message); }
};

$('#exportHandoverBtn')?.addEventListener('click', () => {
  if (!activeProjectId) {
    toast('Hãy chọn dự án để xuất gói bàn giao');
    return;
  }
  window.location.href = `/api/projects/${encodeURIComponent(activeProjectId)}/handover/download`;
  toast('Đang xuất Gói Bàn Giao Khách Hàng (.zip)…');
});

