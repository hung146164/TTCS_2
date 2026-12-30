/**
 * Domain: Tab 1 — Workspace & PM Chat, Stage Progress Bar, Oversight Policy Controls, Gate Decision Cards & Evidence.
 * Defines: renderStageBar, syncGovernanceControls, renderEvidenceList, renderDecisionCards, renderWorkspace, openEvidenceDialog
 * LoadedBy: web/index.html (2/6)
 */
/* ==================== TAB 1: WORKSPACE & PM ==================== */
function formatReadableInline(text) {
  return esc(text || '').replace(/`([^`]+)`/g, '<code>$1</code>');
}

function renderReadableQaSummary(rawText) {
  const txt = String(rawText || 'Phòng QA đã chạy kiểm thử thật trong Docker Sandbox.').trim();
  if (txt.length <= 240) {
    return `<p>${formatReadableInline(txt)}</p>`;
  }
  // Split into clean readable sentences so long QA verdicts never render as a dense 12-line brick
  const parts = txt.split(/(?<=[.!?])\s+(?=[A-ZĐÀ-Ỹ0-9])/).filter(Boolean);
  const verdictLine = parts.length > 1 ? parts[parts.length - 1] : txt.slice(0, 180) + '…';
  const detailLines = parts.length > 1 ? parts.slice(0, -1) : [txt];
  return `
    <div class="qa-verdict-lead">${formatReadableInline(verdictLine)}</div>
    <details class="qa-summary-details">
      <summary>▾ Xem chi tiết báo cáo QA (${detailLines.length} ý)</summary>
      <ul class="qa-summary-list">
        ${detailLines.map((line) => `<li>${formatReadableInline(line)}</li>`).join('')}
      </ul>
    </details>`;
}

function renderStageBar() {
  const stage = snapshot ? snapshot.project.stage : 0;
  $('#stageBar').innerHTML = STAGES.map((s) => {
    const done = snapshot && s.id < stage;
    const active = snapshot && s.id === stage;
    return `<div class="stage-tab ${active ? 'active' : done ? 'done' : ''}">
      <span class="stage-num">${done ? '✓' : '0' + s.id}</span>
      <span>${esc(s.label)}</span>
    </div>`;
  }).join('');
}

function syncGovernanceControls(proj) {
  const mode = proj?.oversight_mode || 'steer';
  const pol = proj?.policy_json || {};
  const sel = $('#oversightQuickSelect');
  if (sel) {
    sel.disabled = !proj;
    sel.value = mode;
    sel.className = 'mode-select mode-' + mode;
  }
  if ($('#polRuntimeStack')) $('#polRuntimeStack').value = pol.runtime_stack || 'python-fastapi';
  if ($('#polNetworkInstall')) $('#polNetworkInstall').value = pol.network_install || 'block';
  if ($('#polAutoMerge')) $('#polAutoMerge').value = pol.auto_merge_main || 'allow';
  if ($('#polCodingAutofix')) $('#polCodingAutofix').value = String(pol.max_coding_autofix_rounds ?? 2);
  if ($('#polQaCycles')) $('#polQaCycles').value = String(pol.max_qa_bugfix_cycles ?? 1);
  if ($('#polBrowserQa')) $('#polBrowserQa').value = pol.allow_browser_qa || 'allow';
  if ($('#polTaskMaxTokens')) $('#polTaskMaxTokens').value = String(pol.task_max_tokens ?? 1500000);
  if ($('#savePolicyBtn')) $('#savePolicyBtn').disabled = !proj;
}

$('#oversightQuickSelect')?.addEventListener('change', async () => {
  if (!snapshot) return;
  const mode = $('#oversightQuickSelect').value;
  try {
    await api(`projects/${snapshot.project.id}`, {
      method: 'PATCH',
      body: JSON.stringify({ oversight_mode: mode })
    });
    await loadProjectSnapshot(snapshot.project.id, false);
    toast(`Đã chuyển chế độ tự chủ sang ${mode}`);
  } catch (err) { toast(err.message); }
});

$('#savePolicyBtn')?.addEventListener('click', async () => {
  if (!snapshot) return;
  try {
    const policy_json = {
      runtime_stack: $('#polRuntimeStack')?.value || 'python-fastapi',
      network_install: $('#polNetworkInstall').value,
      auto_merge_main: $('#polAutoMerge').value,
      max_coding_autofix_rounds: Number($('#polCodingAutofix').value),
      max_qa_bugfix_cycles: Number($('#polQaCycles').value),
      allow_browser_qa: $('#polBrowserQa').value,
      task_max_tokens: Number($('#polTaskMaxTokens')?.value ?? 1500000),
    };
    await api(`projects/${snapshot.project.id}`, {
      method: 'PATCH',
      body: JSON.stringify({ policy_json })
    });
    await loadProjectSnapshot(snapshot.project.id, false);
    toast('Đã lưu chính sách vận hành');
  } catch (err) { toast(err.message); }
});

function renderEvidenceList() {
  const list = snapshot?.evidence || [];
  const projDescNorm = String(snapshot?.project?.description || '').trim().replace(/\s+/g, ' ');
  $('#evidenceList').innerHTML = list.map((ev) => {
    const evNorm = String(ev.content || '').trim().replace(/\s+/g, ' ');
    const isDupOfDesc = projDescNorm.length > 40 && evNorm.length > 40
      && (evNorm === projDescNorm || projDescNorm.startsWith(evNorm.slice(0, 120)) || evNorm.startsWith(projDescNorm.slice(0, 120)));
    if (isDupOfDesc) {
      return `
        <details class="evidence-synced-row">
          <summary>
            <span><strong>${esc(ev.code)}</strong> · Đồng bộ từ Mô tả dự án</span>
            <span class="muted">${esc(fmtTime(ev.created_at))}</span>
          </summary>
          <p>${formatReadableInline(ev.content.slice(0, 260))}${ev.content.length > 260 ? '…' : ''}</p>
        </details>`;
    }
    return `
      <div class="evidence-row">
        <div style="display:flex;justify-content:space-between;gap:8px;align-items:baseline">
          <strong>${esc(ev.code)} · ${esc(ev.title)}</strong>
          <span class="muted">${esc(fmtTime(ev.created_at))}</span>
        </div>
        <p>${formatReadableInline(ev.content.slice(0, 220))}${ev.content.length > 220 ? '…' : ''}</p>
      </div>`;
  }).join('') || '<div class="muted">Chưa có bằng chứng đầu vào.</div>';
}

let pendingUserTurn = null;
const expandedTraceIds = new Set();

function traceIconSvg(kind) {
  if (kind === 'file_read') {
    return '<svg class="rt-ico rt-ico-read" width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M4 2h5.5L13 5.5V14H4z"/><path d="M9.5 2v3.5H13"/></svg>';
  }
  if (kind === 'file_edit') {
    return '<svg class="rt-ico rt-ico-edit" width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M11.5 2.5l2 2L5.5 12.5H3.5v-2z"/></svg>';
  }
  if (kind === 'cmd') {
    return '<svg class="rt-ico rt-ico-cmd" width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M3 5l3 3-3 3M8 11h5"/></svg>';
  }
  if (kind === 'error') {
    return '<svg class="rt-ico rt-ico-err" width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7"><circle cx="8" cy="8" r="6"/><path d="M8 5v3.5M8 11h.01"/></svg>';
  }
  if (kind === 'done') {
    return '<svg class="rt-ico rt-ico-done" width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M3 8.5l3 3 7-7"/></svg>';
  }
  return '<svg class="rt-ico rt-ico-think" width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M8 2v2.2M8 11.8V14M2 8h2.2M11.8 8H14M4 4l1.5 1.5M10.5 10.5L12 12M12 4l-1.5 1.5M5.5 10.5L4 12"/></svg>';
}

function classifyTraceEvent(ev) {
  const et = String(ev?.event_type || '').toLowerCase();
  if (et.includes('fail') || et.includes('error') || et.includes('blocked')) return 'error';
  if (et.includes('sandbox') || et.includes('verify') || et.includes('gate') || et.includes('pytest') || et.includes('prefixed')) return 'cmd';
  if (et.includes('completed') || et.includes('approved') || et.includes('passed') || et.includes('merged')) return 'done';
  if (et.includes('thinking') || et.includes('session_resumed')) return 'think';
  return 'cmd';
}

function buildTraceStepLines(evs, extraFiles = []) {
  const rows = [];
  const seenFiles = new Set();
  for (const ev of evs) {
    const p = ev.payload_json || {};
    const kind = classifyTraceEvent(ev);
    const ts = fmtTime(ev.created_at);
    rows.push(
      `<div class="rt-step">`
      + `${traceIconSvg(kind)}`
      + `<span class="rt-step-text">${formatReadableInline(ev.summary || ev.event_type || '')}</span>`
      + (ts ? `<span class="rt-step-time">${esc(ts)}</span>` : '')
      + `</div>`
    );
    const readList = Array.isArray(p.files_read) ? p.files_read : [];
    for (const f of readList.slice(0, 8)) {
      if (seenFiles.has('r:' + f)) continue;
      seenFiles.add('r:' + f);
      rows.push(
        `<div class="rt-step rt-step-indent">`
        + `${traceIconSvg('file_read')}`
        + `<span class="rt-step-verb">Analyzed</span>`
        + `<button type="button" class="md-file-ref" data-preview-file="${esc(f)}">${esc(f)}</button>`
        + `</div>`
      );
    }
    const chList = Array.isArray(p.changed_files) ? p.changed_files : [];
    for (const f of chList.slice(0, 8)) {
      if (seenFiles.has('e:' + f)) continue;
      seenFiles.add('e:' + f);
      rows.push(
        `<div class="rt-step rt-step-indent">`
        + `${traceIconSvg('file_edit')}`
        + `<span class="rt-step-verb">Edited</span>`
        + `<button type="button" class="md-file-ref" data-preview-file="${esc(f)}">${esc(f)}</button>`
        + `</div>`
      );
    }
  }
  for (const f of extraFiles.slice(0, 10)) {
    const rel = f.path || f.name || '';
    if (!rel || seenFiles.has('e:' + rel)) continue;
    seenFiles.add('e:' + rel);
    rows.push(
      `<div class="rt-step rt-step-indent">`
      + `${traceIconSvg('file_edit')}`
      + `<span class="rt-step-verb">${esc(f.status === '??' ? 'Created' : 'Edited')}</span>`
      + `<button type="button" class="md-file-ref" data-preview-file="${esc(rel)}">${esc(f.name || rel)}</button>`
      + `</div>`
    );
  }
  return rows;
}

function findMessageTraceJob(msg) {
  if (!snapshot || !msg || msg.sender === 'user') return null;
  const actions = Array.isArray(msg.actions_json) ? msg.actions_json : [];
  const jobs = snapshot.jobs || [];
  for (const a of actions) {
    const m = String(a || '').match(/^job:(.+)$/);
    if (m) {
      const found = jobs.find((j) => j.id === m[1]);
      if (found) return found;
    }
  }
  const msgMs = msg.created_at ? new Date(msg.created_at).getTime() : 0;
  if (!msgMs) return null;
  let best = null;
  let bestDelta = 10000;
  for (const j of jobs) {
    if (j.status !== 'completed' || !j.finished_at) continue;
    const roleMatch = !msg.role || j.role === msg.role || msg.sender === 'system';
    if (!roleMatch) continue;
    const delta = Math.abs(new Date(j.finished_at).getTime() - msgMs);
    if (delta < bestDelta) {
      bestDelta = delta;
      best = j;
    }
  }
  return best;
}

function renderMessageTrace(msg) {
  const job = findMessageTraceJob(msg);
  const actions = Array.isArray(msg.actions_json) ? msg.actions_json : [];
  const isResumed = actions.includes('pm.session_resumed');
  if (!job && actions.length === 0) return '';

  const evs = job ? getJobEvents(job) : [];
  const metrics = job?.metrics_json || {};
  const dur = metrics.duration_s || job?.result_json?.duration_s || 0;
  const durTxt = dur ? (dur >= 60 ? `${Math.floor(dur / 60)}m ${Math.round(dur % 60)}s` : `${Number(dur).toFixed(1)}s`) : '';
  const modelTxt = [job?.worker_name, job?.model_used].filter(Boolean).join(' · ');
  const key = `msg:${msg.id || msg.created_at}`;
  const isOpen = expandedTraceIds.has(key);

  const stepLines = buildTraceStepLines(evs);
  if (!stepLines.length && actions.length) {
    for (const a of actions) {
      if (String(a).startsWith('job:')) continue;
      stepLines.push(
        `<div class="rt-step">${traceIconSvg('done')}<span class="rt-step-text">${esc(a)}</span></div>`
      );
    }
  }
  const tokensTotal = Number(metrics.total_tokens || 0);
  const cacheTok = Number(metrics.cache_read_tokens || 0);
  const headParts = [
    durTxt ? `Đã xử lý trong ${durTxt}` : 'Đã hoàn tất xử lý',
    evs.length ? `${evs.length} bước` : '',
    modelTxt || '',
  ].filter(Boolean);

  return `
    <details class="reasoning-card is-done" data-trace-key="${esc(key)}" ${isOpen ? 'open' : ''}>
      <summary class="rt-summary">
        <span class="rt-summary-left">
          ${traceIconSvg('done')}
          <span class="rt-summary-title">${esc(headParts.join(' · '))}</span>
          ${isResumed ? '<span class="rt-mini-pill ok">KV-Cache</span>' : ''}
          ${cacheTok > 0 ? `<span class="rt-mini-pill ok">Cache ${esc(fmtTokens(cacheTok))}</span>` : ''}
        </span>
        <span class="rt-chevron" aria-hidden="true">▾</span>
      </summary>
      <div class="rt-body">
        <div class="rt-group-label">Các bước đã thực hiện ${tokensTotal ? `· ${esc(fmtTokens(tokensTotal))} tok` : ''}</div>
        <div class="rt-steps">${stepLines.join('')}</div>
        ${job ? `<div class="rt-foot"><button type="button" class="btn sm ghost" data-open-job-log="${esc(job.id)}">Xem log đầy đủ</button></div>` : ''}
      </div>
    </details>`;
}

function renderLiveReasoningCards(activeJobs) {
  const cards = [];
  const flightActive = (window._lastFlightData && Array.isArray(window._lastFlightData.active_jobs))
    ? window._lastFlightData.active_jobs
    : [];

  if (pendingUserTurn && !activeJobs.some((j) => j.role === 'PM')) {
    const key = 'pending:pm';
    cards.push(`
      <article class="msg-block user is-optimistic">
        <div class="msg-meta"><strong>Bạn</strong><time>${esc(fmtTime(pendingUserTurn.sentAt))}</time></div>
        <div class="msg-text">${esc(pendingUserTurn.content)}</div>
      </article>
      <details class="reasoning-card is-live" data-trace-key="${key}" open>
        <summary class="rt-summary">
          <span class="rt-summary-left">
            <span class="rt-spinner" aria-hidden="true"></span>
            <span class="rt-shimmer-text">Đang gửi yêu cầu &amp; suy luận cùng PM…</span>
          </span>
          <span class="rt-timer" data-elapsed-since="${esc(pendingUserTurn.sentAt)}">${esc(elapsedSince(pendingUserTurn.sentAt) || '0s')}</span>
        </summary>
        <div class="rt-body">
          <div class="rt-steps">
            <div class="rt-step">${traceIconSvg('think')}<span class="rt-step-text">Đang đẩy ticket vào hàng đợi PostgreSQL &amp; chọn Worker khả dụng…</span></div>
          </div>
        </div>
      </details>
    `);
  }

  for (const j of activeJobs) {
    const evs = getJobEvents(j);
    const fl = flightActive.find((x) => x.id === j.id);
    const modFiles = fl?.modified_files || [];
    const stepLines = buildTraceStepLines(evs, modFiles);
    const key = `live:${j.id}`;
    // Default expanded while live unless user explicitly collapsed it
    const isOpen = expandedTraceIds.has(`closed:${key}`) ? false : true;
    const isRunning = j.status === 'running';
    const countBits = [];
    if (evs.length) countBits.push(`${evs.length} bước`);
    if (modFiles.length) countBits.push(`${modFiles.length} tệp đang sửa`);
    const workerMeta = [j.worker_name, j.model_used].filter(Boolean).join(' · ');

    cards.push(`
      <details class="reasoning-card is-live" data-trace-key="${esc(key)}" ${isOpen ? 'open' : ''}>
        <summary class="rt-summary">
          <span class="rt-summary-left">
            ${isRunning ? '<span class="rt-spinner" aria-hidden="true"></span>' : '<span class="rt-pending-dot" aria-hidden="true"></span>'}
            <span class="rt-shimmer-text">${isRunning ? `Đang suy luận · ${esc(j.role)} (${esc(j.task_id)})` : `Đang chờ hàng đợi · ${esc(j.role)} (${esc(j.task_id)})`}</span>
            ${countBits.length ? `<span class="rt-mini-pill">${esc(countBits.join(' · '))}</span>` : ''}
          </span>
          <span class="rt-summary-right">
            <span class="rt-timer" ${isRunning ? `data-elapsed-since="${esc(j.started_at || j.created_at)}"` : ''}>${isRunning ? elapsedSince(j.started_at || j.created_at) : 'Chờ lượt'}</span>
            <span class="rt-chevron" aria-hidden="true">▾</span>
          </span>
        </summary>
        <div class="rt-body">
          <div class="rt-group-label">${esc(j.title)}${workerMeta ? ` · ${esc(workerMeta)}` : ''} · Lần ${j.attempt}/${j.max_attempts}</div>
          <div class="rt-steps">
            ${stepLines.length ? stepLines.join('') : `<div class="rt-step">${traceIconSvg('think')}<span class="rt-step-text">Đang khởi tạo ngữ cảnh và chuẩn bị công cụ thực thi…</span></div>`}
          </div>
          <div class="rt-foot">
            <button class="btn sm" type="button" data-open-job-log="${esc(j.id)}">Xem log đầy đủ</button>
            <button class="btn sm ghost-danger" type="button" data-cancel-job="${esc(j.id)}">Hủy ticket</button>
          </div>
        </div>
      </details>
    `);
  }
  return cards.join('');
}

function renderDecisionCards() {
  if (!snapshot) return '';
  const proj = snapshot.project;
  const reqArt = snapshot.artifacts.find((a) => a.kind === 'requirement');
  const adrArt = snapshot.artifacts.find((a) => a.kind === 'adr');
  const taskArt = snapshot.artifacts.find((a) => a.kind === 'task_contract');
  const openObjs = snapshot.objections.filter((o) => o.status !== 'resolved');
  const activeJobs = snapshot.jobs.filter((j) => j.status === 'running' || j.status === 'pending');
  const blocks = [];

  if (activeJobs.length || pendingUserTurn) {
    blocks.push(renderLiveReasoningCards(activeJobs));
  }

  for (const obj of openObjs) {
    blocks.push(`
      <section class="decision-card objection">
        <div class="decision-head">
          <h3>Phiếu phản biện · ${esc(obj.code)} (${esc(obj.raised_by)} · ${esc(obj.target_ref)})</h3>
          <span class="tag warn">Cần bạn chốt</span>
        </div>
        <p>${esc(obj.reason)}</p>
        <div class="choice-grid">
          ${(obj.options_json || []).map((opt) => `
            <button type="button" class="choice-btn" data-resolve-obj="${esc(obj.id)}" data-opt="${esc(opt.id)}">
              <strong>Option ${esc(opt.id)} · ${esc(opt.title)}${opt.recommended ? ' (Khuyến nghị)' : ''}</strong>
              <small>${esc(opt.summary)}</small>
            </button>
          `).join('')}
        </div>
      </section>
    `);
  }

  if (reqArt && reqArt.status === 'in_review') {
    const val = reqArt.validation_json || {};
    blocks.push(`
      <section class="decision-card">
        <div class="decision-head">
          <h3>Cổng duyệt #1 · Requirement v${reqArt.version}</h3>
          <span class="tag brand">Chờ duyệt</span>
        </div>
        <p>BA đã xuất <b>${val.fr_count || 0} FR</b>, <b>${val.ac_count || 0} AC</b> và <b>${val.diagram_count || 0} sơ đồ Mermaid</b>. Kiểm tra hồ sơ hoặc sửa tay trước khi duyệt.</p>
        <div class="decision-actions">
          <button class="btn sm brand" type="button" id="approveGate1Btn">Duyệt Nghiệp vụ (Gate #1)</button>
          <button class="btn sm" type="button" id="openReqArtifactBtn">Xem Hồ sơ &amp; Sơ đồ</button>
        </div>
      </section>
    `);
  }

  if (reqArt && reqArt.status === 'approved' && !proj.tech_constraints) {
    blocks.push(`
      <section class="decision-card">
        <div class="decision-head">
          <h3>Chốt định hướng kỹ thuật cho Architect</h3>
          <span class="tag">1 lượt ngắn</span>
        </div>
        <p>Requirement v${reqArt.version} đã khóa. Chọn nhanh định hướng kỹ thuật (hoặc nhắn yêu cầu riêng vào khung chat PM):</p>
        <div class="choice-grid">
          <button type="button" class="choice-btn" data-tech-save="Để Architect tự đề xuất stack tối ưu, ưu tiên đơn giản và chạy ổn định offline">
            <strong>Để Architect tự đề xuất</strong>
            <small>Ưu tiên đơn giản, dễ kiểm thử, chạy ổn định offline.</small>
          </button>
          <button type="button" class="choice-btn" data-tech-save="Python FastAPI + SQLite/PostgreSQL + Web UI nhẹ">
            <strong>Python FastAPI + Web nhẹ</strong>
            <small>Dễ mở rộng, ít phụ thuộc, đóng gói Docker gọn.</small>
          </button>
        </div>
      </section>
    `);
  }

  const archRunning = activeJobs.some((j) => j.role === 'Architect');
  if (reqArt && reqArt.status === 'approved' && proj.tech_constraints && !adrArt && !archRunning) {
    blocks.push(`
      <section class="decision-card">
        <div class="decision-head">
          <h3>Sẵn sàng Giai đoạn 2 · Thiết kế Kỹ thuật (Architect)</h3>
          <span class="tag ok">Đủ điều kiện</span>
        </div>
        <p>Requirement v${reqArt.version} đã duyệt · Định hướng kỹ thuật: <b>${esc(proj.tech_constraints)}</b>. Bấm nút bên dưới để phòng Architect thiết kế ADR, Interface Contract, Task Wave DAG và sơ đồ kỹ thuật.</p>
        <div class="decision-actions">
          <button class="btn sm primary" type="button" id="startArchBtn">Khởi chạy Giai đoạn 2 (Architect)</button>
        </div>
      </section>
    `);
  }

  if (adrArt && taskArt && (adrArt.status === 'in_review' || taskArt.status === 'in_review')) {
    const val = taskArt.validation_json || {};
    blocks.push(`
      <section class="decision-card">
        <div class="decision-head">
          <h3>Cổng duyệt #2 · Chốt Thiết kế &amp; Bắt đầu Code</h3>
          <span class="tag brand">Mốc chốt trước khi Code</span>
        </div>
        <p>Architect đã hoàn tất <b>ADR v${adrArt.version}</b>, <b>Interface Contract</b> (${val.endpoint_count || 0} endpoints, ${val.entity_count || 0} bảng) và <b>${val.task_count || 0} Task / ${val.wave_count || 0} Wave</b> (phủ <b>${val.fr_coverage_percent ?? 100}% FR</b>).</p>
        <div class="decision-actions">
          <button class="btn sm primary" type="button" id="approveGate2Btn">Chốt Thiết kế &amp; Bắt đầu Code (Gate #2)</button>
          <button class="btn sm" type="button" id="openAdrArtifactBtn">Xem ADR &amp; Sơ đồ Kiến trúc</button>
          <button class="btn sm" type="button" id="openTaskArtifactBtn">Xem Task Wave DAG</button>
          <button class="btn sm ghost" type="button" id="rerunArchBtn">Thiết kế lại</button>
        </div>
      </section>
    `);
  }

  const srcArt = snapshot.artifacts.find((a) => a.kind === 'source_code');
  const testArt = snapshot.artifacts.find((a) => a.kind === 'test_result');
  const bugArt = snapshot.artifacts.find((a) => a.kind === 'bug_ticket');
  const depArt = snapshot.artifacts.find((a) => a.kind === 'deployment_manifest');
  const codingRunning = activeJobs.some((j) => j.role === 'Coding');
  const qaRunning = activeJobs.some((j) => j.role === 'QA');
  const deployRunning = activeJobs.some((j) => j.role === 'Deploy');

  if (
    taskArt &&
    taskArt.status === 'approved' &&
    proj.stage === 3 &&
    !(reqArt && reqArt.status === 'in_review') &&
    !(adrArt && adrArt.status === 'in_review')
  ) {
    const totalTasks = (taskArt.data_json?.tasks || []).length;
    const doneTasks = (srcArt?.data_json?.completed_tasks || []).length;
    const allCoded = totalTasks > 0 && doneTasks >= totalTasks;
    blocks.push(`
      <section class="decision-card ${allCoded ? 'done' : ''}">
        <div class="decision-head">
          <h3>Giai đoạn 3 · Thi công trong Docker Sandbox (${doneTasks}/${totalTasks} Task)</h3>
          <span class="tag ${allCoded ? 'ok' : 'brand'}">${codingRunning ? 'Đang lập trình…' : (allCoded ? 'Hoàn tất Code' : 'Sẵn sàng thi công')}</span>
        </div>
        <p>Mã nguồn được cô lập hoàn toàn trong Git Workspace Docker volume, từng Task chạy trên Git Worktree riêng và verify tự động trong container <code>--network none</code>.</p>
        <div class="decision-actions">
          ${!codingRunning && !allCoded ? `<button class="btn sm primary" type="button" id="startCodingBtn">${doneTasks > 0 ? 'Thi công Task tiếp theo' : 'Bắt đầu Thi công (Coding)'}</button>` : ''}
          ${allCoded && !qaRunning ? `<button class="btn sm primary" type="button" id="startQaBtn">Chạy Kiểm thử độc lập (QA)</button>` : ''}
          ${srcArt ? `<button class="btn sm" type="button" id="openSourceArtifactBtn">Xem Mã nguồn &amp; Diff</button>` : ''}
          <button class="btn sm ghost" type="button" id="openTaskArtifactBtn">Xem Task Wave DAG</button>
        </div>
      </section>
    `);
  }

  if (testArt && proj.stage >= 4 && testArt.status === 'in_review') {
    const passed = Boolean(testArt.data_json?.passed);
    const bugCount = (bugArt?.data_json?.bugs || []).length;
    const uatList = testArt.data_json?.human_uat_checklist || [];
    const visScore = testArt.data_json?.visual_ux_score;
    const hasHandoverStage5 = Boolean(depArt && proj.stage >= 5);
    const preferBugfix = !passed && Boolean(bugArt) && !codingRunning;
    const qaInnerHtml = `
      <section class="decision-card ${passed ? 'done' : 'objection'}">
        <div class="decision-head">
          <h3>Cổng duyệt #3 · Kiểm thử độc lập (QA v${testArt.version})</h3>
          <div style="display:flex;gap:6px;align-items:center">
            ${visScore != null ? `<span class="tag ${visScore >= 6 ? 'ok' : 'warn'}">Visual/UX ${esc(visScore)}/10</span>` : ''}
            <span class="tag ${passed ? 'ok' : 'warn'}">${passed ? 'QA PASS' : `${bugCount || 1} lỗi cần xem`}</span>
          </div>
        </div>
        ${renderReadableQaSummary(testArt.data_json?.summary)}
        ${uatList.length ? `
          <div style="margin:8px 0 12px;padding:10px 12px;border-radius:8px;background:var(--surface-2, var(--surface-subtle));border:1px solid var(--border)">
            <div style="font-size:12px;font-weight:600;margin-bottom:6px">Phiếu Nghiệm Thu Con Người · 2 phút (Tầng T3 — phần máy không tự test được):</div>
            ${uatList.map((u) => `
              <label style="display:flex;gap:8px;align-items:flex-start;font-size:12.5px;margin:4px 0;cursor:pointer">
                <input type="checkbox" style="margin-top:3px;width:15px;height:15px;flex:0 0 auto">
                <span><strong>[${esc(u.fr_id || 'UAT')}]</strong> ${formatReadableInline(u.check || '')}</span>
              </label>`).join('')}
          </div>` : ''}
        <div class="decision-actions">
          ${preferBugfix
            ? `<button class="btn sm primary" type="button" id="dispatchBugfixBtn">Giao Coding sửa Bug</button>
               <button class="btn sm ghost" type="button" id="approveGate3Btn" title="Bỏ qua cảnh báo QA và đóng gói ngay">Duyệt cưỡng bức &amp; Đóng gói</button>`
            : `<button class="btn sm ${hasHandoverStage5 ? '' : 'primary'}" type="button" id="approveGate3Btn">Duyệt QA &amp; Chạy thử Docker (Cổng #3)</button>
               ${!passed && bugArt && !codingRunning ? `<button class="btn sm" type="button" id="dispatchBugfixBtn">Giao Coding sửa Bug</button>` : ''}`}
          <button class="btn sm" type="button" id="openTestArtifactBtn">Xem Test Result</button>
          ${bugArt ? `<button class="btn sm ghost" type="button" id="openBugArtifactBtn">Xem Bug Ticket</button>` : ''}
          ${!qaRunning ? `<button class="btn sm ghost" type="button" id="startQaBtn">Chạy lại QA</button>` : ''}
        </div>
      </section>
    `;
    if (hasHandoverStage5) {
      blocks.push(`
        <details class="past-gate-collapse">
          <summary>
            <span>📋 Lịch sử Cổng #3 · QA v${testArt.version}</span>
            <span class="past-gate-badges">
              ${visScore != null ? `<span class="tag ${visScore >= 6 ? 'ok' : 'warn'}">Visual/UX ${esc(visScore)}/10</span>` : ''}
              <span class="tag ${passed ? 'ok' : 'warn'}">${passed ? 'QA PASS' : `${bugCount || 1} lỗi cần xem`}</span>
              <span class="muted">Bấm xem / chạy lại ▾</span>
            </span>
          </summary>
          <div class="past-gate-body">${qaInnerHtml}</div>
        </details>
      `);
    } else {
      blocks.push(qaInnerHtml);
    }
  }

  if (depArt && proj.stage >= 5) {
    const prev = depArt.data_json?.preview || {};
    const url = prev.url || '';
    const isUp = Boolean(prev.running);
    blocks.push(`
      <section class="decision-card done">
        <div class="decision-head">
          <h3>Giai đoạn 5 · Bàn giao &amp; Chạy thử cục bộ trong Docker</h3>
          <span class="tag ${isUp ? 'ok' : 'warn'}">${isUp ? 'Docker Preview đang chạy' : 'Đã đóng gói'}</span>
        </div>
        <p>Sản phẩm đã hoàn thiện qua đủ 5 giai đoạn. ${url ? `Mở trực tiếp bản chạy thử cô lập trong Docker tại <code>${esc(url)}</code> để kiểm tra ngay.` : ''}</p>
        <div class="decision-actions">
          ${url ? `<a class="btn sm primary" href="${esc(url)}" target="_blank" rel="noopener">Mở ứng dụng (${esc(url)}) ↗</a>` : ''}
          <button class="btn sm" type="button" id="openDeployArtifactBtn">Điều khiển Docker &amp; Logs</button>
          <a class="btn sm" href="/api/projects/${esc(proj.id)}/workspace/download">Tải mã nguồn (.zip)</a>
          ${!deployRunning ? `<button class="btn sm ghost" type="button" id="rerunDeployBtn">Đóng gói lại</button>` : ''}
        </div>
      </section>
    `);
  }

  return blocks.join('');
}

function renderWorkspace(opts = {}) {
  renderStageBar();
  const feed = $('#chatFeed');
  const sc = $('#chatScroll');
  const prevScrollTop = sc ? sc.scrollTop : 0;
  const wasNearBottom = isChatNearBottom(140);

  if (!snapshot) {
    lastScrolledProjectId = '';
    $('#wsProjectName').textContent = 'Chưa có dự án';
    $('#wsStageMeta').textContent = 'Tạo dự án đầu tiên để bắt đầu làm việc với PM, BA & Architect';
    $('#projectDesc').textContent = 'Chưa chọn dự án.';
    $('#projectWorkspace').textContent = '—';
    $('#projectVerify').textContent = '—';
    $('#evidenceList').innerHTML = '<div class="muted">Trống</div>';
    $('#dispatchBaBtn').disabled = true;
    $('#dispatchArchBtn').disabled = true;
    $('#deleteProjectBtn').disabled = true;
    $('#pmInput').disabled = true;
    $('#pmSendBtn').disabled = true;

    const pmReady = aiState && aiState.assignments.PM;
    const baReady = aiState && aiState.assignments.BA;
    feed.innerHTML = `
      <section class="decision-card" style="margin-top:24px">
        <div class="decision-head">
          <h3>Bắt đầu với Công ty Phần mềm AI của bạn</h3>
          <span class="tag ${pmReady && baReady ? 'ok' : 'warn'}">${pmReady && baReady ? 'Đội AI sẵn sàng' : 'Cần gắn AI cho PM & BA'}</span>
        </div>
        <p>Hệ thống chạy trên <b>PostgreSQL + Hàng đợi SKIP LOCKED + SSE</b>. Gắn kết nối AI cho <b>PM</b>, <b>BA</b>, <b>Architect</b> ở mục Đội ngũ AI rồi tạo dự án đầu tiên.</p>
        <div class="decision-actions">
          <button class="btn sm primary" type="button" id="emptyNewProjBtn">＋ Tạo dự án đầu tiên</button>
          <button class="btn sm" type="button" id="emptyGotoAiBtn">Cấu hình Đội ngũ AI</button>
        </div>
      </section>
    `;
    $('#emptyNewProjBtn').onclick = () => { $('#newProjectForm').reset(); $('#projectDialog').showModal(); };
    $('#emptyGotoAiBtn').onclick = () => switchTab('ai');
    $('#quickPrompts').innerHTML = '';
    return;
  }

  const proj = snapshot.project;
  const reqArt = snapshot.artifacts.find((a) => a.kind === 'requirement');
  $('#dispatchBaBtn').disabled = false;
  $('#dispatchArchBtn').disabled = !reqArt || reqArt.status !== 'approved';
  $('#deleteProjectBtn').disabled = false;
  $('#pmInput').disabled = false;
  $('#pmSendBtn').disabled = false;

  const st = STAGES[proj.stage] || STAGES[0];
  $('#wsProjectName').textContent = proj.name;
  $('#wsStageMeta').textContent = `Giai đoạn ${proj.stage} · ${st.label} · ${st.gate}`;
  $('#projectTypeBadge').textContent = proj.product_type;
  const descEl = $('#projectDesc');
  const descToggle = $('#projectDescToggle');
  const rawDesc = String(proj.description || '').trim();
  const formattedDesc = rawDesc
    ? rawDesc
        .replace(/\s+-\s+(?=[A-ZĐÀ-Ỹ])/g, '\n• ')
        .split('\n')
        .map((line) => formatReadableInline(line.trim()))
        .filter(Boolean)
        .join('<br>')
    : 'Chưa có mô tả dự án.';
  descEl.innerHTML = formattedDesc;
  const isLongDesc = rawDesc.length > 210;
  descEl.classList.toggle('is-clamped', isLongDesc);
  if (descToggle) {
    descToggle.hidden = !isLongDesc;
    descToggle.textContent = 'Xem đầy đủ ▾';
    descToggle.onclick = () => {
      const clamped = descEl.classList.toggle('is-clamped');
      descToggle.textContent = clamped ? 'Xem đầy đủ ▾' : 'Thu gọn ▴';
    };
  }
  $('#projectWorkspace').textContent = proj.workspace_path || '—';
  $('#projectVerify').textContent = proj.verify_command || 'Chưa cấu hình';
  syncGovernanceControls(proj);
  renderEvidenceList();

  feed.innerHTML = snapshot.messages.map((m) => {
    const isUser = m.sender === 'user';
    const isSys = m.sender === 'system';
    const avatar = isUser
      ? ''
      : `<span class="msg-avatar ${isSys ? 'system' : 'pm'}" aria-hidden="true">${isSys ? 'SYS' : 'PM'}</span>`;
    const traceHtml = isUser ? '' : renderMessageTrace(m);
    const bodyHtml = isUser ? esc(m.content) : formatMessageHtml(m.content);
    const bodyCls = isUser ? 'msg-text' : 'msg-text md-body';
    const visibleActions = (m.actions_json || []).filter((a) => !String(a).startsWith('job:'));
    return `
      <article class="msg-block ${esc(m.sender)}">
        <div class="msg-meta">
          ${avatar}
          <strong>${isUser ? 'Bạn' : esc(m.role || 'PM')}</strong>
          <time>${esc(fmtTime(m.created_at))}</time>
        </div>
        ${traceHtml}
        <div class="${bodyCls}">${bodyHtml}</div>
        ${visibleActions.length ? `<div class="trace-line">${visibleActions.map((a) => `<span class="trace-pill">${esc(a)}</span>`).join('')}</div>` : ''}
      </article>
    `;
  }).join('') + renderDecisionCards();

  // Persist user toggle state for every reasoning accordion so 5s refreshes never snap it closed/open
  feed.querySelectorAll('details.reasoning-card[data-trace-key]').forEach((det) => {
    det.addEventListener('toggle', () => {
      const k = det.dataset.traceKey;
      if (!k) return;
      if (k.startsWith('live:')) {
        if (det.open) expandedTraceIds.delete(`closed:${k}`);
        else expandedTraceIds.add(`closed:${k}`);
      } else {
        if (det.open) expandedTraceIds.add(k);
        else expandedTraceIds.delete(k);
      }
    });
  });

  $('#openReqArtifactBtn')?.addEventListener('click', () => { selectedArtifactKind = 'requirement'; selectedArtifactVersion = null; switchTab('artifacts'); });
  $('#openAdrArtifactBtn')?.addEventListener('click', () => { selectedArtifactKind = 'adr'; selectedArtifactVersion = null; switchTab('artifacts'); });
  $('#openTaskArtifactBtn')?.addEventListener('click', () => { selectedArtifactKind = 'task_contract'; selectedArtifactVersion = null; switchTab('artifacts'); });
  $('#openSourceArtifactBtn')?.addEventListener('click', () => { selectedArtifactKind = 'source_code'; selectedArtifactVersion = null; switchTab('artifacts'); });
  $('#openTestArtifactBtn')?.addEventListener('click', () => { selectedArtifactKind = 'test_result'; selectedArtifactVersion = null; switchTab('artifacts'); });
  $('#openBugArtifactBtn')?.addEventListener('click', () => { selectedArtifactKind = 'bug_ticket'; selectedArtifactVersion = null; switchTab('artifacts'); });
  $('#openDeployArtifactBtn')?.addEventListener('click', () => { selectedArtifactKind = 'deployment_manifest'; selectedArtifactVersion = null; switchTab('artifacts'); });

  $('#startCodingBtn')?.addEventListener('click', async () => {
    try {
      await api(`projects/${proj.id}/dispatch-coding`, { method: 'POST' });
      await loadProjectSnapshot(proj.id, false);
      scrollChatToBottom(true);
      toast('Đã giao gói Task tiếp theo cho phòng Coding');
    } catch (err) { toast(err.message); }
  });

  $('#startQaBtn')?.addEventListener('click', async () => {
    try {
      await api(`projects/${proj.id}/dispatch-qa`, { method: 'POST' });
      await loadProjectSnapshot(proj.id, false);
      scrollChatToBottom(true);
      toast('Đã giao kiểm thử độc lập cho phòng QA');
    } catch (err) { toast(err.message); }
  });

  $('#dispatchBugfixBtn')?.addEventListener('click', async () => {
    try {
      await api(`projects/${proj.id}/dispatch-bugfix`, { method: 'POST' });
      await loadProjectSnapshot(proj.id, false);
      scrollChatToBottom(true);
      toast('Đã giao phòng Coding sửa Bug từ QA');
    } catch (err) { toast(err.message); }
  });

  $('#approveGate3Btn')?.addEventListener('click', async () => {
    try {
      await api(`projects/${proj.id}/gates/3/approve`, { method: 'POST' });
      await loadProjectSnapshot(proj.id, false);
      scrollChatToBottom(true);
      toast('Đã duyệt QA (Cổng #3) → Đang đóng gói & khởi chạy Docker Preview');
    } catch (err) { toast(err.message); }
  });

  $('#rerunDeployBtn')?.addEventListener('click', async () => {
    try {
      await api(`projects/${proj.id}/dispatch-deploy`, { method: 'POST' });
      await loadProjectSnapshot(proj.id, false);
      scrollChatToBottom(true);
      toast('Đã yêu cầu phòng Deploy đóng gói lại');
    } catch (err) { toast(err.message); }
  });

  $('#approveGate1Btn')?.addEventListener('click', async () => {
    try {
      await api(`projects/${proj.id}/artifacts/requirement/approve`, { method: 'POST' });
      await loadProjectSnapshot(proj.id, false);
      toast('Đã duyệt Requirement (Gate #1)');
    } catch (err) { toast(err.message); }
  });

  const triggerArchitect = async () => {
    try {
      await api(`projects/${proj.id}/dispatch-architect`, { method: 'POST' });
      await loadProjectSnapshot(proj.id, false);
      toast('Đã giao việc thiết kế cho phòng Architect');
    } catch (err) { toast(err.message); }
  };
  $('#startArchBtn')?.addEventListener('click', triggerArchitect);
  $('#rerunArchBtn')?.addEventListener('click', triggerArchitect);

  $('#approveGate2Btn')?.addEventListener('click', async () => {
    try {
      await api(`projects/${proj.id}/gates/2/approve`, { method: 'POST' });
      await loadProjectSnapshot(proj.id, false);
      toast('Đã chốt Thiết kế (Gate #2)');
    } catch (err) { toast(err.message); }
  });

  $$('[data-tech-save]').forEach((btn) => {
    btn.onclick = async () => {
      try {
        await api(`projects/${proj.id}/tech-constraints`, { method: 'POST', body: JSON.stringify({ constraints: btn.dataset.techSave }) });
        await loadProjectSnapshot(proj.id, false);
        toast('Đã lưu định hướng kỹ thuật');
      } catch (err) { toast(err.message); }
    };
  });

  $$('[data-resolve-obj]').forEach((btn) => {
    btn.onclick = async () => {
      try {
        await api(`projects/${proj.id}/objections/${btn.dataset.resolveObj}/resolve`, {
          method: 'POST',
          body: JSON.stringify({ option_id: btn.dataset.opt })
        });
        await loadProjectSnapshot(proj.id, false);
        toast('Đã chốt Option ' + btn.dataset.opt);
      } catch (err) { toast(err.message); }
    };
  });

  $$('[data-open-job-log]').forEach((btn) => {
    btn.onclick = () => {
      const job = (snapshot?.jobs || []).find((j) => j.id === btn.dataset.openJobLog);
      if (job) openJobModal(job);
    };
  });

  $$('[data-cancel-job]').forEach((btn) => {
    btn.onclick = async () => {
      try {
        await api(`projects/${proj.id}/jobs/${btn.dataset.cancelJob}/cancel`, { method: 'POST' });
        await loadProjectSnapshot(proj.id, false);
        toast('Đã hủy ticket');
      } catch (err) { toast(err.message); }
    };
  });

  const prompts = proj.stage === 0
    ? ['Thông tin đã đủ, giao phòng BA lập Requirement v1 ngay', 'Ưu tiên bản MVP gọn nhẹ, chạy hoàn toàn offline']
    : proj.stage === 1
      ? ['Bổ sung thêm trường hợp lỗi và sơ đồ trạng thái', 'Cắt bớt tính năng phụ sang Phase 2']
      : ['Giao phòng Architect bắt đầu thiết kế hệ thống', 'Tối ưu chia Task để chạy song song nhiều tài khoản CLI'];
  $('#quickPrompts').innerHTML = prompts.map((p) => `<button type="button" class="quick-chip">${esc(p)}</button>`).join('');
  $$('.quick-chip').forEach((c) => {
    c.onclick = () => { $('#pmInput').value = c.textContent; resizePmInput(); $('#pmInput').focus(); };
  });

  // ChatGPT / Gemini auto-scroll behavior: land on newest message immediately when opening/switching,
  // stay anchored at bottom while chatting, and never yank user if they scrolled up to read history.
  const isNewProjectView = lastScrolledProjectId !== proj.id;
  if (opts.forceScrollBottom || isNewProjectView) {
    lastScrolledProjectId = proj.id;
    scrollChatToBottom(false);
  } else if (wasNearBottom) {
    scrollChatToBottom(Boolean(opts.smoothScroll));
  } else if (sc) {
    sc.scrollTop = prevScrollTop;
    updateScrollBottomBtn();
  }
}

function resizePmInput() {
  const ta = $('#pmInput');
  ta.style.height = 'auto';
  ta.style.height = Math.min(200, Math.max(28, ta.scrollHeight)) + 'px';
}
$('#pmInput').addEventListener('input', resizePmInput);
$('#pmInput').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    $('#pmForm').requestSubmit();
  }
});

$('#pmForm').onsubmit = async (e) => {
  e.preventDefault();
  if (!snapshot) return;
  const content = $('#pmInput').value.trim();
  if (!content) return;
  $('#pmInput').value = '';
  resizePmInput();
  pendingUserTurn = { content, sentAt: new Date().toISOString() };
  renderWorkspace({ smoothScroll: true });
  try {
    await api(`projects/${snapshot.project.id}/messages`, { method: 'POST', body: JSON.stringify({ content }) });
    pendingUserTurn = null;
    await loadProjectSnapshot(snapshot.project.id, false);
    scrollChatToBottom(true);
  } catch (err) {
    pendingUserTurn = null;
    renderWorkspace();
    toast(err.message);
  }
};

$('#dispatchBaBtn').onclick = async () => {
  if (!snapshot) return;
  try {
    await api(`projects/${snapshot.project.id}/dispatch-ba`, { method: 'POST' });
    await loadProjectSnapshot(snapshot.project.id, false);
    scrollChatToBottom(true);
    toast('Đã giao ticket lập Requirement cho phòng BA');
  } catch (err) { toast(err.message); }
};

$('#dispatchArchBtn').onclick = async () => {
  if (!snapshot) return;
  try {
    await api(`projects/${snapshot.project.id}/dispatch-architect`, { method: 'POST' });
    await loadProjectSnapshot(snapshot.project.id, false);
    scrollChatToBottom(true);
    toast('Đã giao ticket thiết kế cho phòng Architect');
  } catch (err) { toast(err.message); }
};

/* Evidence Dialog */
const EV_MAX_CHARS = 38000;
function openEvidenceDialog() {
  if (!snapshot) { toast('Tạo hoặc chọn dự án trước'); return; }
  $('#evidenceForm').reset();
  if ($('#evFileInput')) $('#evFileInput').value = '';
  if ($('#evFileStatus')) $('#evFileStatus').textContent = 'Hỗ trợ .md, .txt, .csv, .json, .yaml, mã nguồn (tối đa 38.000 ký tự)';
  $('#evidenceDialog').showModal();
}
$('#evPickFileBtn')?.addEventListener('click', () => $('#evFileInput')?.click());
$('#evFileInput')?.addEventListener('change', async (e) => {
  const file = e.target.files?.[0];
  if (!file) return;
  try {
    const raw = await file.text();
    if (raw.slice(0, 2048).includes('\u0000')) {
      toast('Tệp nhị phân không đọc được dạng văn bản; hãy chọn tệp .md, .txt, .csv, .json hoặc tệp mã nguồn.');
      e.target.value = '';
      if ($('#evFileStatus')) $('#evFileStatus').textContent = 'Tệp nhị phân không được hỗ trợ. Vui lòng chọn tệp văn bản.';
      return;
    }
    const truncated = raw.length > EV_MAX_CHARS;
    const text = truncated ? raw.slice(0, EV_MAX_CHARS) : raw;
    if ($('#evContent')) $('#evContent').value = text;
    if ($('#evTitle') && !$('#evTitle').value.trim()) {
      $('#evTitle').value = file.name.slice(0, 240);
    }
    const ext = (file.name.split('.').pop() || '').toLowerCase();
    if ($('#evKind')) {
      if (['csv', 'json', 'sql', 'xml'].includes(ext)) {
        $('#evKind').value = 'Mẫu dữ liệu / CSV';
      } else if (['py', 'js', 'ts', 'tsx', 'jsx', 'dart', 'html', 'css', 'yaml', 'yml'].includes(ext)) {
        $('#evKind').value = 'Repo cục bộ';
      } else {
        $('#evKind').value = 'Spec / Tài liệu';
      }
    }
    if ($('#evFileStatus')) {
      $('#evFileStatus').textContent = truncated
        ? `Đã nạp ${file.name} (rút gọn ${EV_MAX_CHARS.toLocaleString('vi-VN')}/${raw.length.toLocaleString('vi-VN')} ký tự)`
        : `Đã nạp ${file.name} (${raw.length.toLocaleString('vi-VN')} ký tự)`;
    }
  } catch (err) {
    toast('Không đọc được tệp: ' + err.message);
  }
});
$('#addEvidenceBtn').onclick = openEvidenceDialog;
$('#addEvidenceSideBtn').onclick = openEvidenceDialog;
$('#cancelEvBtn').onclick = () => $('#evidenceDialog').close();
$('#evidenceForm').onsubmit = async (e) => {
  e.preventDefault();
  if (!snapshot) return;
  try {
    const ev = await api(`projects/${snapshot.project.id}/evidence`, {
      method: 'POST',
      body: JSON.stringify({ kind: $('#evKind').value, title: $('#evTitle').value.trim(), content: $('#evContent').value.trim() })
    });
    $('#evidenceDialog').close();
    await loadProjectSnapshot(snapshot.project.id, false);
    toast(`Đã lưu ${ev.code}`);
  } catch (err) { toast(err.message); }
};

