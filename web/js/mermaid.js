/**
 * Domain: Client-side Mermaid Diagram Sanitizer, Renderer & Interactive Pan/Zoom Modal.
 * Defines: replaceNonEntitySemicolons, sanitizeMermaidClient, renderMermaidBlocks, applyDiagramZoom, openDiagramModal
 * LoadedBy: web/index.html (3/6)
 */
/* ==================== TAB 2: ARTIFACTS & MERMAID ==================== */
function replaceNonEntitySemicolons(str, repl = ' · ') {
  return String(str).replace(/&[A-Za-z0-9#]+;|;/g, (m) => (m.startsWith('&') ? m : repl));
}

const SEQ_RESERVED_IDS = new Set([
  'loop', 'alt', 'else', 'opt', 'par', 'and', 'critical', 'option', 'break',
  'rect', 'end', 'box', 'note', 'activate', 'deactivate', 'autonumber', 'title',
]);

function getMermaidScratch() {
  let host = document.getElementById('mermaidScratchHost');
  if (!host) {
    host = document.createElement('div');
    host.id = 'mermaidScratchHost';
    host.setAttribute('aria-hidden', 'true');
    host.style.cssText = 'position:fixed;left:-99999px;top:0;width:1200px;visibility:hidden;pointer-events:none;overflow:hidden;';
    document.body.appendChild(host);
  }
  return host;
}

function cleanupMermaidLeaks(uid) {
  if (uid) {
    document.getElementById('d' + uid)?.remove();
    const stray = document.getElementById(uid);
    if (stray && (stray.parentElement === document.body || stray.parentElement?.id === 'mermaidScratchHost')) {
      stray.remove();
    }
  }
  document.querySelectorAll('body > [id^="dmmd-"], body > [id^="dmermaid-"]').forEach((n) => n.remove());
  const scratch = document.getElementById('mermaidScratchHost');
  if (scratch) scratch.innerHTML = '';
}

function sanitizeSequenceReservedActors(lines) {
  // Collect reserved words actually used as participant/actor IDs or arrow endpoints
  const renameMap = new Map();
  const arrowRe = /^(\s*)([A-Za-z_][A-Za-z0-9_]*)(\s*(?:-->>|->>|-->|->|--x|-x|--\)|-\))\s*[+-]?\s*)([A-Za-z_][A-Za-z0-9_]*)(\s*:.*)$/;
  const declRe = /^(\s*(?:participant|actor)\s+)([A-Za-z_][A-Za-z0-9_]*)(\s+as\s+.+|\s*)$/i;
  const noteRe = /^(\s*Note\s+(?:left of|right of|over)\s+)([A-Za-z_][A-Za-z0-9_,\s]+?)(\s*:.*)$/i;

  const markIfReserved = (ident) => {
    const low = ident.toLowerCase();
    if (SEQ_RESERVED_IDS.has(low) && !renameMap.has(ident)) {
      renameMap.set(ident, `${ident}Actor`);
    }
  };

  for (const line of lines.slice(1)) {
    const dm = line.match(declRe);
    if (dm) markIfReserved(dm[2]);
    const am = line.match(arrowRe);
    if (am) {
      markIfReserved(am[2]);
      markIfReserved(am[4]);
    }
  }
  if (!renameMap.size) return lines;

  return [lines[0], ...lines.slice(1).map((line) => {
    const dm = line.match(declRe);
    if (dm && renameMap.has(dm[2])) {
      const safe = renameMap.get(dm[2]);
      const rest = dm[3] && dm[3].trim() ? dm[3] : ` as ${dm[2]}`;
      return `${dm[1]}${safe}${rest}`;
    }
    const am = line.match(arrowRe);
    if (am) {
      const src = renameMap.get(am[2]) || am[2];
      const dst = renameMap.get(am[4]) || am[4];
      return `${am[1]}${src}${am[3]}${dst}${am[5]}`;
    }
    const nm = line.match(noteRe);
    if (nm) {
      const actors = nm[2].split(',').map((a) => {
        const t = a.trim();
        return renameMap.get(t) || t;
      }).join(', ');
      return `${nm[1]}${actors}${nm[3]}`;
    }
    return line;
  })];
}

function sanitizeMermaidClient(kind, source) {
  let text = String(source || '').replace(/\r\n/g, '\n').trim();
  const fence = text.match(/^```(?:mermaid)?\s*\n([\s\S]*)\n```$/i);
  if (fence) text = fence[1].trim();
  const lines = text.split('\n');
  if (!lines.length) return text;
  const header = lines[0].trim();
  if (kind === 'sequenceDiagram' || header.startsWith('sequenceDiagram')) {
    const safeLines = sanitizeSequenceReservedActors(lines);
    const out = [safeLines[0]];
    if (!safeLines.slice(1, 4).some((l) => l.trim() === 'autonumber')) out.push('  autonumber');
    for (const line of safeLines.slice(1)) {
      let fixed = replaceNonEntitySemicolons(line, ' · ');
      const idx = fixed.indexOf(':');
      if (idx >= 0 && !fixed.trim().startsWith('%%')) {
        fixed = fixed.slice(0, idx + 1) + fixed.slice(idx + 1).replace(/#/g, 'No.');
      }
      out.push(fixed);
    }
    return out.join('\n');
  }
  if (kind === 'stateDiagram-v2' || header.startsWith('stateDiagram')) {
    return [lines[0], ...lines.slice(1).map((l) => replaceNonEntitySemicolons(l, ',').replace(/(:\s*)"([^"]+)"\s*$/, '$1$2'))].join('\n');
  }
  if (kind === 'erDiagram' || header.startsWith('erDiagram')) {
    const ER_RESERVED = new Set(['class', 'style', 'classdef', 'direction', 'acctitle', 'accdescr']);
    const quoteErEnt = (name) => (ER_RESERVED.has(String(name || '').toLowerCase()) ? `"${name}"` : name);
    const out = [lines[0]];
    let inBlock = false;
    for (const line of lines.slice(1)) {
      const s = line.trim();
      if (s.endsWith('{')) {
        inBlock = true;
        out.push(line.replace(/^(\s*)([A-Za-z_][A-Za-z0-9_-]*)(\s*\{)$/, (_, sp, ent, br) => `${sp}${quoteErEnt(ent)}${br}`));
        continue;
      }
      if (s === '}') { inBlock = false; out.push(line); continue; }
      if (inBlock && s && !s.startsWith('%%')) {
        out.push(replaceNonEntitySemicolons(line.replace(/^(\s*)([A-Za-z_][A-Za-z0-9_]*)\([^)]*\)/, '$1$2'), ''));
      } else {
        let fixedLine = line;
        if (!s.startsWith('%%')) {
          fixedLine = fixedLine.replace(
            /^(\s*)([A-Za-z_][A-Za-z0-9_-]*)(\s+[|}o][|o.\-{}]+[|{o]\s+)([A-Za-z_][A-Za-z0-9_-]*)(\s*:.*)$/,
            (_, sp, e1, rel, e2, rest) => `${sp}${quoteErEnt(e1)}${rel}${quoteErEnt(e2)}${rest}`
          );
        }
        const idx = fixedLine.indexOf(':');
        if (idx >= 0 && !s.startsWith('%%')) {
          const left = fixedLine.slice(0, idx);
          const label = replaceNonEntitySemicolons(fixedLine.slice(idx + 1).trim(), ',');
          if (label && !(label.startsWith('"') && label.endsWith('"')) && !/^[A-Za-z0-9_-]+$/.test(label)) {
            out.push(`${left}: "${label}"`);
            continue;
          }
        }
        out.push(fixedLine);
      }
    }
    return out.join('\n');
  }
  if (kind === 'flowchart' || header.startsWith('flowchart') || header.startsWith('graph')) {
    return [lines[0], ...lines.slice(1).map((l) => {
      const s = l.trim();
      if (s.startsWith('classDef ') || s.startsWith('style ') || s.startsWith('linkStyle ') || s.startsWith('%%')) return l;
      let fixed = l.replace(/(<-->|-->|-\.->|==>|---|-\.-|===)\s*"([^"\n]+)"\s*(?=[A-Za-z0-9_])/g, '$1|"$2"| ');
      fixed = fixed.replace(/"[^"]*"/g, (m) => replaceNonEntitySemicolons(m, ' · '));
      fixed = fixed.replace(/([A-Za-z0-9_])\[([^\[\]\n]+)\]/g, (full, prefix, inner) => {
        const t = inner.trim();
        if (!t) return full;
        if ((t.startsWith('"') && t.endsWith('"')) || (t.startsWith('(') && t.endsWith(')')) || (t.startsWith('[') && t.endsWith(']')) || ('/\\'.includes(t[0]) && '/\\'.includes(t[t.length - 1]))) return full;
        if (/[();:{}\<\>]/.test(t)) return `${prefix}["${replaceNonEntitySemicolons(t).replace(/"/g, "'")}"]`;
        return full;
      });
      return fixed;
    })].join('\n');
  }
  return text;
}

async function renderMermaidBlocks(container, diagrams) {
  if (!diagrams?.length) return;
  const list = document.createElement('div');
  list.className = 'mermaid-list';
  container.appendChild(list);

  for (const diag of diagrams) {
    const cleanSource = sanitizeMermaidClient(diag.kind, diag.source);
    const box = document.createElement('article');
    box.className = 'mermaid-box';
    box.innerHTML = `
      <header>
        <div><strong style="font-size:12.5px">${esc(diag.title)}</strong> <span class="muted" style="margin-left:6px">${esc(diag.kind || 'mermaid')}</span></div>
        <button class="btn sm ghost" type="button">Phóng to / Tải SVG</button>
      </header>
      <div class="mermaid-stage"><span class="muted">Đang vẽ sơ đồ…</span></div>
    `;
    list.appendChild(box);
    const stage = box.querySelector('.mermaid-stage');
    box.querySelector('button').onclick = () => openDiagramModal({ ...diag, source: cleanSource });
    const uid = 'mmd-' + (++diagramRenderSeq);
    try {
      const { svg } = await mermaid.render(uid, cleanSource, getMermaidScratch());
      stage.innerHTML = svg;
    } catch (err) {
      stage.innerHTML = `<div class="error-detail">Lỗi render Mermaid: ${esc(err.message)}</div><pre class="code-view" style="margin-top:8px;width:100%">${esc(cleanSource)}</pre>`;
    } finally {
      cleanupMermaidLeaks(uid);
    }
  }
}

function applyDiagramZoom() {
  const inner = $('#diagramDialogStage .mermaid-zoom-inner');
  if (inner) inner.style.transform = `scale(${diagramZoom})`;
  $('#zoomResetBtn').textContent = Math.round(diagramZoom * 100) + '%';
}

async function openDiagramModal(diag) {
  currentDiagram = diag;
  diagramZoom = 1;
  $('#diagramDialogTitle').textContent = diag.title;
  $('#diagramDialogSource').textContent = diag.source;
  $('#diagramDialogSource').hidden = true;
  $('#toggleMermaidSrcBtn').textContent = 'Mã nguồn';
  $('#diagramDialog').showModal();
  const uid = 'mmd-modal-' + (++diagramRenderSeq);
  try {
    const { svg } = await mermaid.render(uid, diag.source, getMermaidScratch());
    $('#diagramDialogStage').innerHTML = `<div class="mermaid-zoom-inner">${svg}</div>`;
    applyDiagramZoom();
  } catch (err) {
    $('#diagramDialogStage').innerHTML = `<div class="error-detail">${esc(err.message)}</div>`;
  } finally {
    cleanupMermaidLeaks(uid);
  }
}

$('#zoomInBtn').onclick = () => { diagramZoom = Math.min(2.5, diagramZoom + 0.2); applyDiagramZoom(); };
$('#zoomOutBtn').onclick = () => { diagramZoom = Math.max(0.5, diagramZoom - 0.2); applyDiagramZoom(); };
$('#zoomResetBtn').onclick = () => { diagramZoom = 1; applyDiagramZoom(); };
$('#copyMermaidBtn').onclick = async () => {
  if (!currentDiagram) return;
  try { await navigator.clipboard.writeText(currentDiagram.source); toast('Đã copy mã Mermaid'); }
  catch { toast('Không copy tự động được'); }
};
$('#downloadSvgBtn').onclick = () => {
  const svg = $('#diagramDialogStage svg');
  if (!svg || !currentDiagram) return;
  const blob = new Blob([svg.outerHTML], { type: 'image/svg+xml;charset=utf-8' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = `${(currentDiagram.id || 'diagram').toLowerCase()}.svg`;
  a.click();
  URL.revokeObjectURL(a.href);
};
$('#toggleMermaidSrcBtn').onclick = () => {
  const pre = $('#diagramDialogSource');
  pre.hidden = !pre.hidden;
  $('#toggleMermaidSrcBtn').textContent = pre.hidden ? 'Mã nguồn' : 'Ẩn mã';
};
$('#closeDiagramDialog').onclick = () => $('#diagramDialog').close();

