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

function renderDecisionCards() {
  if (!snapshot) return '';
  const proj = snapshot.project;
  const reqArt = snapshot.artifacts.find((a) => a.kind === 'requirement');
  const adrArt = snapshot.artifacts.find((a) => a.kind === 'adr');
  const taskArt = snapshot.artifacts.find((a) => a.kind === 'task_contract');
  const openObjs = snapshot.objections.filter((o) => o.status !== 'resolved');
  const activeJobs = snapshot.jobs.filter((j) => j.status === 'running' || j.status === 'pending');
  const blocks = [];

  if (activeJobs.length) {
    blocks.push(`
      <section class="decision-card">
        <div class="decision-head">
          <h3>Đang xử lý (${activeJobs.length} ticket)</h3>
          <span class="tag warn" id="activeJobTimer" ${activeJobs[0].status === 'running' ? `data-elapsed-since="${esc(activeJobs[0].started_at || activeJobs[0].created_at)}"` : ''}>${activeJobs[0].status === 'running' ? 'Đang chạy · ' + elapsedSince(activeJobs[0].started_at || activeJobs[0].created_at) : 'Trong hàng đợi'}</span>
        </div>
        ${activeJobs.map((j) => {
          const evs = getJobEvents(j);
          const latest = evs.length ? evs[evs.length - 1] : null;
          return `
            <div style="padding:6px 0;border-top:1px solid var(--surface-hover)">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;font-size:13px">
                <span><code>${esc(j.task_id)}</code> (${esc(j.role)} · Lần ${j.attempt}/${j.max_attempts}): <strong>${esc(j.title)}</strong></span>
                <div style="display:flex;gap:6px;flex-shrink:0">
                  <button class="btn sm" type="button" data-open-job-log="${esc(j.id)}">Xem log</button>
                  <button class="btn sm ghost-danger" type="button" data-cancel-job="${esc(j.id)}">Hủy</button>
                </div>
              </div>
              ${latest ? `<div class="muted" style="margin-top:4px;font-size:12px">↳ <code>${esc(fmtTime(latest.created_at))}</code> ${esc(latest.summary)}</div>` : ''}
            </div>`;
        }).join('')}
      </section>
    `);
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
    return `
      <article class="msg-block ${esc(m.sender)}">
        <div class="msg-meta">
          ${avatar}
          <strong>${isUser ? 'Bạn' : esc(m.role || 'PM')}</strong>
          <time>${esc(fmtTime(m.created_at))}</time>
        </div>
        <div class="msg-text">${formatMessageHtml(m.content)}</div>
        ${(m.actions_json || []).length ? `<div class="trace-line">${m.actions_json.map((a) => `<span class="trace-pill">${esc(a)}</span>`).join('')}</div>` : ''}
      </article>
    `;
  }).join('') + renderDecisionCards();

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
  try {
    await api(`projects/${snapshot.project.id}/messages`, { method: 'POST', body: JSON.stringify({ content }) });
    await loadProjectSnapshot(snapshot.project.id, false);
    scrollChatToBottom(true);
  } catch (err) { toast(err.message); }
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
function openEvidenceDialog() {
  if (!snapshot) { toast('Tạo hoặc chọn dự án trước'); return; }
  $('#evidenceForm').reset();
  $('#evidenceDialog').showModal();
}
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

