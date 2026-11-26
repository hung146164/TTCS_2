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
let drawerOpen = true;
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

if (window.mermaid) {
  mermaid.initialize({
    startOnLoad: false,
    securityLevel: 'strict',
    theme: 'base',
    themeVariables: {
      primaryColor: '#f4f4f2',
      primaryBorderColor: '#18181b',
      primaryTextColor: '#18181b',
      lineColor: '#71717a',
      secondaryColor: '#fafaf9',
      tertiaryColor: '#ffffff',
      fontFamily: '-apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif',
      fontSize: '12.5px'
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

function formatMessageHtml(text) {
  return esc(text)
    .replace(/`([^`\n]+)`/g, '<code>$1</code>')
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
}

function switchTab(tab) {
  activeTab = tab;
  $$('.nav-item').forEach((btn) => btn.classList.toggle('active', btn.dataset.tab === tab));
  $$('.tab-view').forEach((view) => { view.hidden = view.id !== 'tab-' + tab; });
  if (tab === 'workspace') {
    renderWorkspace({ forceScrollBottom: true });
  }
  if (tab === 'artifacts') renderArtifacts();
  if (tab === 'board') renderBoard();
  if (tab === 'events') renderEvents();
  if (tab === 'ai') {
    renderAI();
    syncAndRefreshAI(false).catch(() => {});
  }
}

$$('.nav-item').forEach((btn) => { btn.onclick = () => switchTab(btn.dataset.tab); });
$$('[data-goto-tab]').forEach((btn) => { btn.onclick = () => switchTab(btn.dataset.gotoTab); });

$('#toggleDrawerBtn').onclick = () => {
  drawerOpen = !drawerOpen;
  $('#workspaceShell').classList.toggle('drawer-closed', !drawerOpen);
  $('#toggleDrawerBtn').textContent = drawerOpen ? 'Ẩn ngữ cảnh' : 'Ngữ cảnh';
  $('#toggleDrawerBtn').setAttribute('aria-pressed', String(drawerOpen));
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

function openSSE(projectId) {
  closeSSE();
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
      loadProjectSnapshot(projectId, false).catch(() => {});
    }
    openedOnce = true;
  };
  es.addEventListener('ready', () => {
    setSseStatus('live');
  });
  es.onerror = () => {
    setSseStatus(es.readyState === EventSource.CLOSED ? 'offline' : 'reconnecting');
  };
  es.addEventListener('domain_event', async (e) => {
    setSseStatus('live');
    try {
      const ev = JSON.parse(e.data);
      if (ev.seq && ev.seq > lastEventSeq) lastEventSeq = ev.seq;
      const nearBottom = isChatNearBottom(140);
      await loadProjectSnapshot(projectId, false);
      if (activeTab === 'workspace' && nearBottom) {
        scrollChatToBottom(true);
      } else {
        updateScrollBottomBtn();
      }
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
  snapshot = await api('projects/' + projectId);
  const seqs = (snapshot.events || []).map((e) => Number(e.seq || 0));
  lastEventSeq = seqs.length ? Math.max(...seqs) : 0;
  if (reconnectSSE) {
    selectedArtifactVersion = null;
    openSSE(projectId);
  }
  updateNavBadges();
  renderAllViews();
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
  if (openJobModalId && $('#jobDialog')?.open) {
    const fresh = (snapshot?.jobs || []).find((j) => j.id === openJobModalId);
    if (fresh) renderJobModalContent(fresh);
  }
}

/* Create & Delete Project */
$('#newProjectBtn').onclick = () => { $('#newProjectForm').reset(); $('#projectDialog').showModal(); };
$('#cancelProjectBtn').onclick = () => $('#projectDialog').close();
$('#newProjType')?.addEventListener('change', () => {
  if ($('#newProjType').value === 'Mobile / Desktop App' && $('#newProjRuntimeStack')) {
    $('#newProjRuntimeStack').value = 'flutter-mobile';
  }
});
$('#newProjectForm').onsubmit = async (e) => {
  e.preventDefault();
  const btn = $('#newProjectForm button[type="submit"]');
  btn.disabled = true;
  try {
    const created = await api('projects', {
      method: 'POST',
      body: JSON.stringify({
        name: $('#newProjName').value.trim(),
        product_type: $('#newProjType').value,
        oversight_mode: $('#newProjOversight')?.value || 'steer',
        policy_json: { runtime_stack: $('#newProjRuntimeStack')?.value || 'python-fastapi' },
        workspace_path: $('#newProjPath').value.trim(),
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

/* ==================== TAB 1: WORKSPACE & PM ==================== */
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
  $('#evidenceList').innerHTML = list.map((ev) => `
    <div class="evidence-row">
      <div style="display:flex;justify-content:space-between;gap:8px;align-items:baseline">
        <strong>${esc(ev.code)} · ${esc(ev.title)}</strong>
        <span class="muted">${esc(fmtTime(ev.created_at))}</span>
      </div>
      <p>${esc(ev.content.slice(0, 260))}${ev.content.length > 260 ? '…' : ''}</p>
    </div>
  `).join('') || '<div class="muted">Chưa có bằng chứng đầu vào.</div>';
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

  if (taskArt && taskArt.status === 'approved' && proj.stage === 3) {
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
    blocks.push(`
      <section class="decision-card ${passed ? 'done' : 'objection'}">
        <div class="decision-head">
          <h3>Cổng duyệt #3 · Kiểm thử độc lập (QA v${testArt.version})</h3>
          <span class="tag ${passed ? 'ok' : 'warn'}">${passed ? 'QA PASS' : `${bugCount || 1} lỗi cần xem`}</span>
        </div>
        <p>${esc(testArt.data_json?.summary || 'Phòng QA đã chạy kiểm thử thật trong Docker Sandbox.')}</p>
        <div class="decision-actions">
          <button class="btn sm primary" type="button" id="approveGate3Btn">Duyệt QA &amp; Chạy thử Docker (Cổng #3)</button>
          ${!passed && bugArt && !codingRunning ? `<button class="btn sm" type="button" id="dispatchBugfixBtn">Giao Coding sửa Bug</button>` : ''}
          <button class="btn sm" type="button" id="openTestArtifactBtn">Xem Test Result</button>
          ${bugArt ? `<button class="btn sm ghost" type="button" id="openBugArtifactBtn">Xem Bug Ticket</button>` : ''}
          ${!qaRunning ? `<button class="btn sm ghost" type="button" id="startQaBtn">Chạy lại QA</button>` : ''}
        </div>
      </section>
    `);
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
  $('#projectDesc').textContent = proj.description;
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

/* ==================== TAB 2: ARTIFACTS & MERMAID ==================== */
function replaceNonEntitySemicolons(str, repl = ' · ') {
  return String(str).replace(/&[A-Za-z0-9#]+;|;/g, (m) => (m.startsWith('&') ? m : repl));
}

function sanitizeMermaidClient(kind, source) {
  let text = String(source || '').replace(/\r\n/g, '\n').trim();
  const fence = text.match(/^```(?:mermaid)?\s*\n([\s\S]*)\n```$/i);
  if (fence) text = fence[1].trim();
  const lines = text.split('\n');
  if (!lines.length) return text;
  const header = lines[0].trim();
  if (kind === 'sequenceDiagram' || header.startsWith('sequenceDiagram')) {
    const out = [lines[0]];
    if (!lines.slice(1, 4).some((l) => l.trim() === 'autonumber')) out.push('  autonumber');
    for (const line of lines.slice(1)) {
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
    const out = [lines[0]];
    let inBlock = false;
    for (const line of lines.slice(1)) {
      const s = line.trim();
      if (s.endsWith('{')) { inBlock = true; out.push(line); continue; }
      if (s === '}') { inBlock = false; out.push(line); continue; }
      if (inBlock && s && !s.startsWith('%%')) {
        out.push(replaceNonEntitySemicolons(line.replace(/^(\s*)([A-Za-z_][A-Za-z0-9_]*)\([^)]*\)/, '$1$2'), ''));
      } else {
        const idx = line.indexOf(':');
        if (idx >= 0 && !s.startsWith('%%')) {
          const left = line.slice(0, idx);
          const label = replaceNonEntitySemicolons(line.slice(idx + 1).trim(), ',');
          if (label && !(label.startsWith('"') && label.endsWith('"')) && !/^[A-Za-z0-9_-]+$/.test(label)) {
            out.push(`${left}: "${label}"`);
            continue;
          }
        }
        out.push(line);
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
    try {
      const uid = 'mmd-' + (++diagramRenderSeq);
      const { svg } = await mermaid.render(uid, cleanSource);
      stage.innerHTML = svg;
    } catch (err) {
      stage.innerHTML = `<div class="error-detail">Lỗi render Mermaid: ${esc(err.message)}</div><pre class="code-view" style="margin-top:8px;width:100%">${esc(cleanSource)}</pre>`;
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
  try {
    const uid = 'mmd-modal-' + (++diagramRenderSeq);
    const { svg } = await mermaid.render(uid, diag.source);
    $('#diagramDialogStage').innerHTML = `<div class="mermaid-zoom-inner">${svg}</div>`;
    applyDiagramZoom();
  } catch (err) {
    $('#diagramDialogStage').innerHTML = `<div class="error-detail">${esc(err.message)}</div>`;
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

function renderRequirementView(data) {
  const users = data.target_users || [];
  const inScope = data.in_scope || [];
  const outScope = data.out_of_scope || [];
  const reqs = data.requirements || [];
  const interfaces = data.interfaces || [];
  const constraints = data.constraints || [];
  const edgeCases = data.edge_cases || [];
  const questions = data.open_questions || [];

  return `
    ${data.problem_statement ? `<p style="margin:0 0 14px;font-size:13.5px;color:var(--ink-secondary)">${esc(data.problem_statement)}</p>` : ''}
    ${users.length ? `<div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:16px"><span class="muted" style="align-self:center">Đối tượng:</span>${users.map((u) => `<span class="tag">${esc(u)}</span>`).join('')}</div>` : ''}
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:18px">
      <div class="card-surface" style="padding:14px">
        <div class="drawer-section-head"><h4>Trong phạm vi (In Scope)</h4></div>
        <ul style="margin:0;padding-left:16px;font-size:12.5px;color:var(--ink-secondary)">${inScope.map((x) => `<li>${esc(x)}</li>`).join('') || '<li>—</li>'}</ul>
      </div>
      <div class="card-surface" style="padding:14px">
        <div class="drawer-section-head"><h4>Ngoài phạm vi (Out of Scope)</h4></div>
        <ul style="margin:0;padding-left:16px;font-size:12.5px;color:var(--ink-secondary)">${outScope.map((x) => `<li>${esc(x)}</li>`).join('') || '<li>—</li>'}</ul>
      </div>
    </div>

    <div class="section-block">
      <h4>Yêu cầu chức năng (${reqs.length} FR)</h4>
      <table class="clean-table">
        <thead><tr><th>ID</th><th>Ưu tiên</th><th>Yêu cầu chức năng</th><th>Tiêu chí nghiệm thu (AC)</th><th>Nguồn</th></tr></thead>
        <tbody>${reqs.map((r) => `
          <tr>
            <td><code>${esc(r.id)}</code></td>
            <td>${esc(r.priority || 'P0')}</td>
            <td><strong>${esc(r.title)}</strong>${r.description ? `<div class="muted">${esc(r.description)}</div>` : ''}</td>
            <td style="color:var(--ink-secondary)">${(r.acceptance_criteria || []).map((a) => `<div>• ${esc(a)}</div>`).join('')}</td>
            <td><code>${esc((r.evidence_refs || []).join(', ') || '—')}</code></td>
          </tr>`).join('')}
        </tbody>
      </table>
    </div>

    ${interfaces.length ? `
      <div class="section-block">
        <h4>Giao diện / Interfaces (${interfaces.length})</h4>
        <table class="clean-table">
          <thead><tr><th>Loại</th><th>Tên giao diện</th><th>Mô tả</th><th>FR</th></tr></thead>
          <tbody>${interfaces.map((it) => `<tr><td><span class="tag">${esc(it.kind)}</span></td><td><strong>${esc(it.name)}</strong></td><td style="color:var(--ink-secondary)">${esc(it.summary)}</td><td><code>${esc((it.requirement_ids || []).join(', ') || '—')}</code></td></tr>`).join('')}</tbody>
        </table>
      </div>` : ''}

    ${(constraints.length || edgeCases.length) ? `
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:18px">
        <div class="card-surface" style="padding:14px">
          <div class="drawer-section-head"><h4>Ràng buộc &amp; Phi chức năng (${constraints.length})</h4></div>
          <ul style="margin:0;padding-left:16px;font-size:12.5px;color:var(--ink-secondary)">${constraints.map((x) => `<li>${esc(x)}</li>`).join('') || '<li>—</li>'}</ul>
        </div>
        <div class="card-surface" style="padding:14px">
          <div class="drawer-section-head"><h4>Tình huống biên / Edge Cases (${edgeCases.length})</h4></div>
          <ul style="margin:0;padding-left:16px;font-size:12.5px;color:var(--ink-secondary)">${edgeCases.map((x) => `<li>${esc(x)}</li>`).join('') || '<li>—</li>'}</ul>
        </div>
      </div>` : ''}

    ${questions.length ? `
      <div class="section-block">
        <h4>Câu hỏi mở (${questions.length})</h4>
        <div class="card-surface" style="padding:14px">
          ${questions.map((q) => `
            <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:10px;padding:8px 0;border-top:1px solid var(--border);font-size:12.5px">
              <div>
                <code>${esc(q.id)}</code> ${q.blocking ? '<span class="tag warn">Blocking</span>' : ''} ${esc(q.question)}
                ${q.suggested_default ? `<div class="muted" style="margin-top:2px">Gợi ý mặc định: ${esc(q.suggested_default)}</div>` : ''}
              </div>
              ${q.suggested_default ? `<button class="btn sm" type="button" data-accept-q="${esc(`Chốt câu hỏi ${q.id}: đồng ý phương án mặc định — ${q.suggested_default}`)}">Chọn gợi ý</button>` : ''}
            </div>`).join('')}
        </div>
      </div>` : ''}
  `;
}

function renderAdrView(data) {
  const decisions = data.decisions || [];
  const folders = data.folder_structure || [];
  const sec = data.security_rules || [];
  return `
    <div class="card-surface" style="padding:16px;margin-bottom:16px">
      <div style="display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap">
        <div><strong>Stack:</strong> ${esc(data.stack_summary || '—')}</div>
        <span class="tag">${esc(data.architecture_style || 'Modular')}</span>
      </div>
      ${data.data_strategy ? `<p class="muted" style="margin:8px 0 0;color:var(--ink-secondary)"><b>Chiến lược dữ liệu:</b> ${esc(data.data_strategy)}</p>` : ''}
    </div>
    <div class="section-block">
      <h4>Quyết định kiến trúc (${decisions.length} ADR)</h4>
      <div style="display:flex;flex-direction:column;gap:10px">
        ${decisions.map((d) => `
          <div class="card-surface" style="padding:15px">
            <strong style="display:block;margin-bottom:5px">${esc(d.id)} · ${esc(d.title)}</strong>
            <div style="font-size:13px;color:var(--ink)">${esc(d.decision)}</div>
            <div style="font-size:12.5px;color:var(--ink-secondary);margin-top:5px"><b>Lý do:</b> ${esc(d.rationale)}</div>
            ${d.tradeoffs ? `<div style="font-size:12px;color:var(--ink-muted);margin-top:4px"><b>Đánh đổi:</b> ${esc(d.tradeoffs)}</div>` : ''}
          </div>`).join('')}
      </div>
    </div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:18px">
      <div class="card-surface" style="padding:14px">
        <div class="drawer-section-head"><h4>Cấu trúc thư mục</h4></div>
        <pre class="code-view" style="max-height:240px">${esc(folders.join('\n') || '—')}</pre>
      </div>
      <div class="card-surface" style="padding:14px">
        <div class="drawer-section-head"><h4>Quy tắc bảo mật</h4></div>
        <ul style="margin:0;padding-left:16px;font-size:12.5px;color:var(--ink-secondary)">${sec.map((x) => `<li>${esc(x)}</li>`).join('') || '<li>—</li>'}</ul>
      </div>
    </div>
  `;
}

function renderApiContractView(data) {
  const endpoints = data.endpoints || [];
  const entities = data.data_entities || [];
  const events = data.events_or_jobs || [];
  return `
    <div class="section-block" style="margin-top:0">
      <h4>Endpoints / Interfaces (${endpoints.length})</h4>
      <table class="clean-table">
        <thead><tr><th>Method</th><th>Path / Interface</th><th>Mục đích &amp; Auth</th><th>Request / Response</th><th>FR</th></tr></thead>
        <tbody>${endpoints.map((e) => `
          <tr>
            <td><code>${esc(e.method)}</code></td>
            <td><code>${esc(e.path)}</code></td>
            <td><strong>${esc(e.purpose)}</strong><div class="muted">Auth: ${esc(e.auth || '—')}</div></td>
            <td style="font-size:12px;color:var(--ink-secondary)"><div><b>In:</b> ${esc(e.request_summary || '—')}</div><div><b>Out:</b> ${esc(e.response_summary || '—')}</div></td>
            <td><code>${esc((e.requirement_ids || []).join(', ') || '—')}</code></td>
          </tr>`).join('') || '<tr><td colspan="5" class="muted">Chưa có endpoints</td></tr>'}
        </tbody>
      </table>
    </div>
    ${entities.length ? `
      <div class="section-block">
        <h4>Mô hình dữ liệu / Entities (${entities.length})</h4>
        <table class="clean-table">
          <thead><tr><th>Entity</th><th>Trường dữ liệu</th><th>Ràng buộc &amp; Index</th></tr></thead>
          <tbody>${entities.map((en) => `
            <tr>
              <td><strong><code>${esc(en.name)}</code></strong><div class="muted">${esc(en.purpose)}</div></td>
              <td><code style="font-size:11.5px">${esc((en.fields || []).join(', '))}</code></td>
              <td style="font-size:12px;color:var(--ink-secondary)">${[...(en.constraints || []), ...(en.indexes || [])].map((x) => `<div>• ${esc(x)}</div>`).join('') || '—'}</td>
            </tr>`).join('')}
          </tbody>
        </table>
      </div>` : ''}
    ${events.length ? `<div class="section-block"><h4>Events / Background Jobs</h4><div class="card-surface" style="padding:12px"><ul style="margin:0;padding-left:16px;font-size:12.5px">${events.map((x) => `<li><code>${esc(x)}</code></li>`).join('')}</ul></div></div>` : ''}
  `;
}

function renderTaskContractView(data) {
  const tasks = data.tasks || [];
  const warnings = data.warnings || [];
  return `
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px">
      <span class="tag ok">Độ phủ FR: ${esc(data.fr_coverage_percent ?? 100)}%</span>
      <span class="tag">${tasks.length} Task · ${(data.waves || []).length} Wave</span>
      ${(data.uncovered_frs || []).length ? `<span class="tag warn">Chưa phủ: ${esc(data.uncovered_frs.join(', '))}</span>` : ''}
    </div>
    ${warnings.length ? `<div class="card-surface" style="padding:12px;margin-bottom:14px;font-size:12px;color:var(--warn)">${warnings.map((w) => `<div>• ${esc(w)}</div>`).join('')}</div>` : ''}
    <table class="clean-table">
      <thead><tr><th>Task</th><th>Wave</th><th>Mục tiêu &amp; Phụ thuộc</th><th>Phạm vi file (allowed_files)</th><th>Lệnh Verify</th></tr></thead>
      <tbody>${tasks.map((t) => `
        <tr>
          <td><code>${esc(t.id)}</code><div class="muted">${esc(t.estimated_effort || 'M')}</div></td>
          <td><span class="tag">Wave ${t.wave || 1}</span></td>
          <td>
            <strong>${esc(t.title)}</strong>
            <div class="muted">${esc(t.objective)}</div>
            <div class="muted" style="margin-top:2px">Phụ thuộc: <code>${esc((t.depends_on || []).join(', ') || '—')}</code> · FR: <code>${esc((t.requirement_ids || []).join(', ') || '—')}</code></div>
          </td>
          <td><code style="font-size:11.5px">${esc((t.allowed_files || []).join(', '))}</code></td>
          <td><code style="font-size:11.5px">${esc((t.verify_commands || []).join(' && '))}</code></td>
        </tr>`).join('')}
      </tbody>
    </table>
  `;
}

function renderSourceCodeView(data, projId) {
  const done = data.completed_tasks || [];
  const total = data.total_tasks || done.length;
  const files = data.file_tree || [];
  const latestVerify = data.latest_verify || {};
  return `
    <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:14px">
      <span class="tag ok">Tiến độ: ${done.length}/${total} Task</span>
      <span class="tag">Git Workspace cô lập trong Docker</span>
      <span class="tag ${latestVerify.ok !== false ? 'ok' : 'danger'}">Sandbox Verify: ${latestVerify.ok !== false ? 'PASS' : 'FAIL'}</span>
      <a class="btn sm" href="/api/projects/${esc(projId)}/workspace/download" style="margin-left:auto">Tải mã nguồn (.zip)</a>
    </div>
    ${done.length ? `
      <div class="section-block">
        <h4>Các Task đã hoàn tất &amp; Merge vào main (${done.length})</h4>
        <table class="clean-table">
          <thead><tr><th>Task</th><th>Wave</th><th>Commit</th><th>Tóm tắt &amp; Tệp tin</th><th>Thời gian</th></tr></thead>
          <tbody>${done.map((t) => `
            <tr>
              <td><code>${esc(t.task_id)}</code></td>
              <td><span class="tag">Wave ${t.wave || 1}</span></td>
              <td><code>${esc(t.commit_sha || '—')}</code></td>
              <td>
                <strong>${esc(t.title || t.task_id)}</strong>
                <div class="muted">${esc(t.summary || '')}</div>
                <div style="margin-top:3px"><code style="font-size:11px">${esc((t.changed_files || []).join(', '))}</code></div>
              </td>
              <td class="muted">${esc(t.duration_s ?? '—')}s</td>
            </tr>`).join('')}
          </tbody>
        </table>
      </div>` : ''}
    <div class="section-block">
      <h4>Cây thư mục mã nguồn (${files.length} tệp — bấm vào tệp để xem nội dung)</h4>
      <div style="display:grid;grid-template-columns:240px minmax(0,1fr);gap:12px">
        <div class="card-surface" style="padding:8px;max-height:360px;overflow-y:auto;display:flex;flex-direction:column;gap:2px">
          ${files.map((f) => `<button type="button" class="btn sm ghost" data-view-file="${esc(f)}" style="justify-content:flex-start;text-align:left;font-family:var(--font-mono);font-size:11.5px;overflow:hidden;text-overflow:ellipsis">${esc(f)}</button>`).join('') || '<span class="muted">Chưa có tệp nào</span>'}
        </div>
        <pre class="code-view" id="workspaceFileViewer" style="margin:0;min-height:220px;max-height:360px">Chọn một tệp bên trái để xem nội dung mã nguồn…</pre>
      </div>
    </div>
    ${data.latest_diff ? `
      <div class="section-block">
        <h4>Diff gần nhất (${esc(data.latest_task_id || '')})</h4>
        <pre class="code-view" style="max-height:320px">${esc(data.latest_diff)}</pre>
      </div>` : ''}
    ${latestVerify.logs ? `
      <div class="section-block">
        <h4>Log chạy Verify trong Docker Sandbox (<code>--network none</code>)</h4>
        <pre class="code-view" style="max-height:240px">${esc(latestVerify.logs)}</pre>
      </div>` : ''}
  `;
}

function renderTestResultView(data, projId) {
  const passed = Boolean(data.passed);
  const checks = data.fr_checks || [];
  const recs = data.recommendations || [];
  const sb = data.sandbox_run || {};
  const adv = data.adversarial_run || {};
  const br = data.browser_qa || {};
  const brIssues = br.issues || [];
  const brPages = br.pages || [];
  const brShots = br.screenshots || [];
  return `
    <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:14px">
      <span class="tag ${passed ? 'ok' : 'danger'}">Kết luận QA: ${passed ? 'PASS' : 'FAIL'}</span>
      <span class="tag ${sb.ok ? 'ok' : 'danger'}">Coding Pytest: exit ${esc(sb.exit_code ?? 0)} (${esc(sb.duration_s ?? 0)}s)</span>
      <span class="tag ${adv.skipped ? '' : (adv.ok ? 'ok' : 'danger')}">QA Cấp 2 (Phản biện): ${adv.skipped ? 'SKIP' : (adv.ok ? 'PASS' : 'FAIL')}${adv.duration_s ? ` (${esc(adv.duration_s)}s)` : ''}</span>
      <span class="tag ${br.skipped ? '' : (br.ok ? 'ok' : 'danger')}">BrowserEnv (Playwright): ${br.skipped ? 'SKIP' : (br.ok ? 'PASS' : `${brIssues.length} lỗi`)}${br.pages_checked ? ` · ${br.pages_checked} trang` : ''}</span>
      <span class="tag">${esc(data.bug_count ?? 0)} Bug</span>
      <button class="btn sm" type="button" id="artRerunQaBtn" style="margin-left:auto">Chạy lại QA Cấp 2 &amp; BrowserEnv</button>
    </div>
    <p style="margin:0 0 14px;font-size:13.5px;color:var(--ink-secondary)">${esc(data.summary || '')}</p>
    ${brIssues.length ? `
      <div class="section-block">
        <h4>Lỗi phát hiện bởi Trình duyệt thật · Playwright BrowserEnv (${brIssues.length})</h4>
        <table class="clean-table">
          <thead><tr><th>Mức độ</th><th>Loại</th><th>Route</th><th>Chi tiết lỗi</th></tr></thead>
          <tbody>${brIssues.map((i) => `
            <tr>
              <td><span class="tag ${i.severity === 'critical' || i.severity === 'high' ? 'danger' : 'warn'}">${esc(i.severity || 'high')}</span></td>
              <td><code>${esc(i.kind || 'browser')}</code></td>
              <td><code>${esc(i.route || '/')}</code></td>
              <td><strong>${esc(i.title || '')}</strong><div class="muted">${esc(i.detail || '')}</div></td>
            </tr>`).join('')}
          </tbody>
        </table>
      </div>` : ''}
    ${brPages.length ? `
      <div class="section-block">
        <h4>Các trang Playwright đã kiểm định (${brPages.length})</h4>
        <table class="clean-table">
          <thead><tr><th>Route</th><th>HTTP</th><th>Form / Input / Nút</th><th>Ảnh vỡ / Đè chữ / Console</th></tr></thead>
          <tbody>${brPages.map((p) => `
            <tr>
              <td><code>${esc(p.route)}</code>${p.final_path && p.final_path !== p.route ? ` <span class="muted">→ ${esc(p.final_path)}</span>` : ''}</td>
              <td><span class="tag ${p.status < 400 ? 'ok' : 'danger'}">${esc(p.status)}</span></td>
              <td class="muted">${p.forms || 0} form · ${p.inputs || 0} input · ${p.buttons || 0} nút</td>
              <td>${p.broken_images || 0} ảnh vỡ · ${p.overlaps || 0} đè chữ · ${p.console_errors || 0} console</td>
            </tr>`).join('')}
          </tbody>
        </table>
      </div>` : (br.reason ? `<div class="muted" style="margin-bottom:12px">BrowserEnv: ${esc(br.reason)}</div>` : '')}
    ${brShots.length && projId ? `
      <div class="section-block">
        <h4>Ảnh chụp bằng chứng từ Playwright (${brShots.length})</h4>
        <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:12px">
          ${brShots.map((s) => `
            <a class="card-surface" href="/api/projects/${esc(projId)}/qa-evidence/${encodeURIComponent(s.filename)}" target="_blank" rel="noopener" style="padding:8px;text-decoration:none;color:inherit;display:block">
              <img src="/api/projects/${esc(projId)}/qa-evidence/${encodeURIComponent(s.filename)}" alt="${esc(s.route)}" style="width:100%;height:130px;object-fit:cover;border-radius:6px;border:1px solid var(--border)">
              <div style="margin-top:6px;display:flex;justify-content:space-between;font-size:11.5px">
                <code>${esc(s.route)}</code>
                <span class="tag ${Number(s.status) < 400 ? 'ok' : 'danger'}">${esc(s.status)}</span>
              </div>
            </a>`).join('')}
        </div>
      </div>` : ''}
    ${checks.length ? `
      <div class="section-block">
        <h4>Đối chiếu từng yêu cầu chức năng (${checks.length} FR)</h4>
        <table class="clean-table">
          <thead><tr><th>FR</th><th>Kết quả</th><th>Bằng chứng từ code / test</th></tr></thead>
          <tbody>${checks.map((c) => `
            <tr>
              <td><code>${esc(c.fr_id)}</code></td>
              <td><span class="tag ${c.status === 'pass' ? 'ok' : (c.status === 'partial' ? 'warn' : 'danger')}">${esc(c.status)}</span></td>
              <td style="color:var(--ink-secondary)">${esc(c.evidence)}</td>
            </tr>`).join('')}
          </tbody>
        </table>
      </div>` : ''}
    ${adv.logs ? `
      <div class="section-block">
        <h4>Log bộ test phản biện độc lập QA Cấp 2 (<code>tests_qa_adversarial</code>)</h4>
        <pre class="code-view" style="max-height:280px">${esc(adv.logs)}</pre>
      </div>` : ''}
    ${sb.logs ? `
      <div class="section-block">
        <h4>Kết quả chạy lệnh kiểm thử nền (<code>${esc((data.commands || []).join(' && '))}</code>)</h4>
        <pre class="code-view" style="max-height:280px">${esc(sb.logs)}</pre>
      </div>` : ''}
    ${recs.length ? `<div class="section-block"><h4>Gợi ý cải thiện</h4><div class="card-surface" style="padding:12px"><ul style="margin:0;padding-left:16px;font-size:12.5px">${recs.map((x) => `<li>${esc(x)}</li>`).join('')}</ul></div></div>` : ''}
  `;
}

function renderBugTicketView(data) {
  const bugs = data.bugs || [];
  return `
    <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:14px">
      <span class="tag warn">${bugs.length} phiếu lỗi từ phòng QA</span>
      <button class="btn sm primary" type="button" id="artDispatchBugfixBtn">Giao Coding sửa toàn bộ Bug</button>
    </div>
    ${bugs.map((b) => `
      <div class="card-surface" style="padding:14px;margin-bottom:12px">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px">
          <strong><code>${esc(b.id)}</code> · ${esc(b.title)}</strong>
          <span class="tag ${b.severity === 'critical' || b.severity === 'high' ? 'danger' : 'warn'}">${esc(b.severity)}</span>
        </div>
        <div style="font-size:12.5px;color:var(--ink-secondary);margin-bottom:6px"><strong>Tái hiện:</strong> ${esc(b.repro_steps)}</div>
        ${b.expected ? `<div style="font-size:12px;color:var(--ink-secondary)"><strong>Kỳ vọng:</strong> ${esc(b.expected)}</div>` : ''}
        ${b.actual ? `<div style="font-size:12px;color:var(--danger);margin-top:2px"><strong>Thực tế:</strong> ${esc(b.actual)}</div>` : ''}
        ${(b.affected_files || []).length ? `<div style="margin-top:6px"><code style="font-size:11.5px">${esc(b.affected_files.join(', '))}</code></div>` : ''}
      </div>
    `).join('') || '<div class="muted">Không có phiếu lỗi nào.</div>'}
  `;
}

function renderDeploymentManifestView(data, projId) {
  const prev = data.preview || {};
  const apk = data.apk || {};
  const ci = data.ci_build || null;
  const ghCfg = aiState?.github_ci || {};
  const ghReady = Boolean(ghCfg.configured);
  const managerUrl = (aiState?.manager_url || 'http://127.0.0.1:8060/').replace(/\/+$/, '') + '/#github-ci';
  const isFlutter = data.runtime_stack === 'flutter-mobile' || Boolean(apk.available) || Boolean(data.flutter_build) || Boolean(ci);
  const url = prev.url || '';
  const running = Boolean(prev.running);
  const apkBadgeLabel = apk.source === 'github_ci'
    ? `GitHub CI · ${apk.build_mode === 'release' ? 'Release' : 'Debug'} APK · ${esc(apk.size_mb)} MB`
    : `Local APK · ${esc(apk.size_mb)} MB`;
  return `
    <div class="decision-card ${running ? 'done' : ''}" id="livePreviewCard" style="margin-bottom:18px">
      <div class="decision-head">
        <h3>Chạy thử cục bộ trong Docker cô lập (Local Preview)</h3>
        <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
          ${apk.available ? `<span class="tag ok">${apkBadgeLabel}</span>` : ''}
          <span class="tag ${running ? 'ok' : 'warn'}" id="previewStatusTag">${running ? 'Đang chạy' : esc(prev.status || 'Đã dừng')}</span>
        </div>
      </div>
      <p style="margin-bottom:10px">
        Runtime: <strong>${esc(data.stack_runtime || 'Docker Sandbox')}</strong> · Lệnh chạy: <code>${esc(data.start_command || '—')}</code>
        ${apk.run_url ? ` · <a href="${esc(apk.run_url)}" target="_blank" rel="noopener">Xem GitHub Actions Run ↗</a>` : ''}
      </p>
      <div class="decision-actions">
        <a class="btn sm primary" id="previewOpenLink" href="${esc(url || '#')}" target="_blank" rel="noopener" ${running ? '' : 'style="opacity:0.5;pointer-events:none"'}>Mở ứng dụng (${esc(url || '—')}) ↗</a>
        ${apk.available ? `<a class="btn sm brand" href="/api/projects/${esc(projId)}/artifacts/apk/download">⬇ Tải file Android (.apk · ${esc(apk.size_mb)} MB)</a>` : ''}
        ${isFlutter ? (ghReady
          ? `<button class="btn sm primary" type="button" id="flutterCiApkBtn" title="Build Release APK ~20MB trên GitHub Actions (0% CPU máy bạn)">☁️ Build Release APK (GitHub CI)</button>`
          : `<a class="btn sm" href="${esc(managerUrl)}" target="_blank" rel="noopener" title="Nhập GitHub PAT 1 lần tại Manager để build APK trên cloud">☁️ Cài GitHub CI Build APK ↗</a>`
        ) : ''}
        ${isFlutter ? `<button class="btn sm" type="button" id="flutterRebuildApkBtn">📱 Build APK (Local)</button>` : ''}
        <button class="btn sm" type="button" id="previewStartBtn">Khởi động / Chạy lại</button>
        <button class="btn sm ghost-danger" type="button" id="previewStopBtn">Dừng container</button>
        <button class="btn sm ghost" type="button" id="previewRefreshBtn">Làm mới Logs</button>
        <a class="btn sm" href="/api/projects/${esc(projId)}/workspace/download" style="margin-left:auto">Tải mã nguồn (.zip)</a>
      </div>
      <pre class="code-view" id="previewLogsBox" style="margin-top:12px;max-height:220px">${esc(prev.logs || 'Đang tải trạng thái container…')}</pre>
      ${ci?.logs ? `<details style="margin-top:10px"><summary style="cursor:pointer;font-size:12px;color:var(--ink-secondary)">Xem log GitHub Actions CI (${ci.ok ? 'PASS' : 'FAIL'} · ${esc(ci.duration_s)}s)</summary><pre class="code-view" style="margin-top:6px;max-height:220px">${esc(ci.logs)}</pre></details>` : ''}
      ${data.flutter_build?.logs ? `<details style="margin-top:10px"><summary style="cursor:pointer;font-size:12px;color:var(--ink-secondary)">Xem log biên dịch Flutter Local (${data.flutter_build.ok ? 'PASS' : 'FAIL'} · ${esc(data.flutter_build.duration_s)}s)</summary><pre class="code-view" style="margin-top:6px;max-height:220px">${esc(data.flutter_build.logs)}</pre></details>` : ''}
    </div>
    <p style="margin:0 0 14px;font-size:13.5px;color:var(--ink-secondary)">${esc(data.summary || '')}</p>
    ${(data.run_instructions || []).length ? `
      <div class="section-block">
        <h4>Hướng dẫn chạy độc lập</h4>
        <div class="card-surface" style="padding:12px"><ol style="margin:0;padding-left:18px;font-size:12.5px;line-height:1.7">${data.run_instructions.map((s) => `<li>${esc(s)}</li>`).join('')}</ol></div>
      </div>` : ''}
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:14px">
      <div class="section-block"><h4>Dockerfile</h4><pre class="code-view" style="max-height:320px">${esc(data.dockerfile || '')}</pre></div>
      <div class="section-block"><h4>compose.yaml</h4><pre class="code-view" style="max-height:320px">${esc(data.compose_yaml || '')}</pre></div>
    </div>
  `;
}

async function refreshPreviewStatusUI(projId) {
  try {
    const info = await api(`projects/${projId}/preview/status`);
    const tag = $('#previewStatusTag');
    const link = $('#previewOpenLink');
    const logs = $('#previewLogsBox');
    if (tag) {
      tag.textContent = info.running ? 'Đang chạy' : (info.status || 'Đã dừng');
      tag.className = 'tag ' + (info.running ? 'ok' : 'warn');
    }
    if (link && info.url) {
      link.href = info.url;
      link.textContent = `Mở ứng dụng (${info.url}) ↗`;
      link.style.opacity = info.running ? '1' : '0.5';
      link.style.pointerEvents = info.running ? 'auto' : 'none';
    }
    if (logs) logs.textContent = info.logs || (info.running ? '(Container đang chạy — chưa có log mới)' : '(Container chưa chạy)');
  } catch (err) {
    const logs = $('#previewLogsBox');
    if (logs) logs.textContent = 'Lỗi kiểm tra trạng thái Docker Preview: ' + err.message;
  }
}

async function renderArtifacts() {
  const byKind = new Map((snapshot?.artifacts || []).map((a) => [a.kind, a]));
  $('#artifactNav').innerHTML = ARTIFACT_CATALOG.map((meta) => {
    const real = byKind.get(meta.kind);
    const status = meta.kind === 'evidence' ? (snapshot?.evidence?.length ? 'approved' : '') : (real?.status || '');
    const ver = meta.kind === 'evidence' ? `${snapshot?.evidence?.length || 0} mục` : (real ? 'v' + real.version : 'chưa có');
    return `
      <button type="button" class="art-item ${meta.kind === selectedArtifactKind ? 'active' : ''}" data-art="${meta.kind}">
        <div>
          <strong>${esc(meta.title)}</strong>
          <small>${esc(meta.stage)} · ${esc(ver)}</small>
        </div>
        ${statusDot(status)}
      </button>`;
  }).join('');

  $$('[data-art]').forEach((btn) => {
    btn.onclick = () => {
      selectedArtifactKind = btn.dataset.art;
      selectedArtifactVersion = null;
      renderArtifacts();
    };
  });

  const meta = ARTIFACT_CATALOG.find((m) => m.kind === selectedArtifactKind) || ARTIFACT_CATALOG[1];
  const body = $('#artifactBody');

  if (selectedArtifactKind === 'evidence') {
    const items = snapshot?.evidence || [];
    $('#artifactHeading').textContent = meta.title;
    $('#artifactSub').textContent = `${meta.stage} · ${items.length} bằng chứng đã nạp`;
    $('#artifactStatusWrap').innerHTML = statusTag(items.length ? 'approved' : '');
    $('#artifactVersionSelect').hidden = true;
    $('#exportArtifactBtn').hidden = true;
    $('#approveArtifactBtn').hidden = true;
    $('#editArtifactBtn').hidden = true;
    $('#toggleJsonBtn').hidden = false;
    $('#toggleJsonBtn').textContent = showRawJson ? 'Dạng bảng' : 'Raw JSON';
    body.innerHTML = showRawJson
      ? `<pre class="code-view">${esc(JSON.stringify(items, null, 2))}</pre>`
      : (items.length
        ? `<table class="clean-table"><thead><tr><th>Mã</th><th>Loại</th><th>Tiêu đề</th><th>Nội dung</th></tr></thead><tbody>${items.map((e) => `<tr><td><code>${esc(e.code)}</code></td><td>${esc(e.kind)}</td><td><strong>${esc(e.title)}</strong></td><td style="white-space:pre-wrap;color:var(--ink-secondary)">${esc(e.content)}</td></tr>`).join('')}</tbody></table>`
        : '<div class="muted">Chưa có bằng chứng đầu vào nào.</div>');
    return;
  }

  // Fetch version history for real artifact
  let versions = [];
  if (snapshot && byKind.has(selectedArtifactKind)) {
    try {
      versions = await api(`projects/${snapshot.project.id}/artifacts/${selectedArtifactKind}/versions`);
    } catch { versions = [byKind.get(selectedArtifactKind)]; }
  }
  artifactVersionsCache = versions;
  const real = (selectedArtifactVersion && versions.find((v) => v.version === selectedArtifactVersion)) || versions[0] || null;

  $('#artifactHeading').textContent = meta.title;
  $('#artifactSub').textContent = real ? `${meta.stage} · ${real.created_by} · Phiên bản v${real.version}` : `${meta.stage} · Phòng ${meta.role}`;
  $('#artifactStatusWrap').innerHTML = statusTag(real?.status || '');

  const verSel = $('#artifactVersionSelect');
  if (versions.length > 1) {
    verSel.hidden = false;
    verSel.innerHTML = versions.map((v) => `<option value="${v.version}" ${v.version === real.version ? 'selected' : ''}>v${v.version} (${v.status})</option>`).join('');
  } else {
    verSel.hidden = true;
  }

  const isLatest = real && versions[0] && real.version === versions[0].version;
  $('#exportArtifactBtn').hidden = !real;
  $('#approveArtifactBtn').hidden = !real || !isLatest || real.status === 'approved';
  $('#editArtifactBtn').hidden = !real || !isLatest;
  $('#toggleJsonBtn').hidden = !real;
  $('#toggleJsonBtn').textContent = showRawJson ? 'Dạng bảng' : 'Raw JSON';

  if (!real) {
    body.innerHTML = `<div class="card-surface"><p class="muted" style="margin:0">Hồ sơ <b>${esc(meta.title)}</b> chưa được sinh cho dự án hiện tại.</p></div>`;
    return;
  }

  if (showRawJson) {
    body.innerHTML = `<pre class="code-view">${esc(JSON.stringify({ data: real.data_json, diagrams: real.diagrams_json }, null, 2))}</pre>`;
  } else {
    if (selectedArtifactKind === 'requirement') body.innerHTML = renderRequirementView(real.data_json || {});
    else if (selectedArtifactKind === 'adr') body.innerHTML = renderAdrView(real.data_json || {});
    else if (selectedArtifactKind === 'api_contract') body.innerHTML = renderApiContractView(real.data_json || {});
    else if (selectedArtifactKind === 'task_contract') body.innerHTML = renderTaskContractView(real.data_json || {});
    else if (selectedArtifactKind === 'source_code') body.innerHTML = renderSourceCodeView(real.data_json || {}, snapshot.project.id);
    else if (selectedArtifactKind === 'test_result') body.innerHTML = renderTestResultView(real.data_json || {}, snapshot.project.id);
    else if (selectedArtifactKind === 'bug_ticket') body.innerHTML = renderBugTicketView(real.data_json || {});
    else if (selectedArtifactKind === 'deployment_manifest') body.innerHTML = renderDeploymentManifestView(real.data_json || {}, snapshot.project.id);
    else body.innerHTML = `<pre class="code-view">${esc(JSON.stringify(real.data_json, null, 2))}</pre>`;

    $$('[data-view-file]').forEach((btn) => {
      btn.onclick = async () => {
        const viewer = $('#workspaceFileViewer');
        if (!viewer || !snapshot) return;
        viewer.textContent = 'Đang đọc tệp…';
        try {
          const res = await api(`projects/${snapshot.project.id}/workspace/files?path=${encodeURIComponent(btn.dataset.viewFile)}`);
          viewer.textContent = res.content;
        } catch (err) { viewer.textContent = 'Lỗi đọc tệp: ' + err.message; }
      };
    });

    $('#artDispatchBugfixBtn')?.addEventListener('click', async () => {
      if (!snapshot) return;
      try {
        await api(`projects/${snapshot.project.id}/dispatch-bugfix`, { method: 'POST' });
        await loadProjectSnapshot(snapshot.project.id, false);
        switchTab('workspace');
        toast('Đã giao phòng Coding sửa Bug');
      } catch (err) { toast(err.message); }
    });

    $('#artRerunQaBtn')?.addEventListener('click', async () => {
      if (!snapshot) return;
      try {
        await api(`projects/${snapshot.project.id}/dispatch-qa`, { method: 'POST' });
        await loadProjectSnapshot(snapshot.project.id, false);
        switchTab('workspace');
        toast('Đã giao phòng QA chạy lại kiểm thử 3 lớp (QA Cấp 2 + Playwright)');
      } catch (err) { toast(err.message); }
    });

    if (selectedArtifactKind === 'deployment_manifest' && snapshot) {
      refreshPreviewStatusUI(snapshot.project.id);
      $('#flutterCiApkBtn')?.addEventListener('click', async () => {
        const btn = $('#flutterCiApkBtn');
        if (btn) { btn.disabled = true; btn.textContent = 'Đang đẩy lên GitHub CI…'; }
        try {
          const r = await api(`projects/${snapshot.project.id}/flutter/build-apk-ci`, { method: 'POST' });
          await loadProjectSnapshot(snapshot.project.id, false);
          toast(`☁️ Đã đẩy ticket ${r.job?.task_id || 'CI-APK'} lên GitHub Actions (${r.repo}) — theo dõi trực tiếp ở Workspace!`);
          switchTab('workspace');
        } catch (err) { toast(err.message); }
        finally { if (btn) { btn.disabled = false; btn.textContent = '☁️ Build Release APK (GitHub CI)'; } }
      });
      $('#flutterRebuildApkBtn')?.addEventListener('click', async () => {
        const btn = $('#flutterRebuildApkBtn');
        if (btn) { btn.disabled = true; btn.textContent = 'Đang đưa vào hàng đợi…'; }
        try {
          const r = await api(`projects/${snapshot.project.id}/flutter/build-apk?async_job=true`, { method: 'POST' });
          await loadProjectSnapshot(snapshot.project.id, false);
          toast(`📱 Đã đưa ticket ${r.job?.task_id || 'LOCAL-APK'} vào chạy nền — bạn vẫn dùng Web Preview bình thường!`);
          switchTab('workspace');
        } catch (err) { toast(err.message); }
        finally { if (btn) { btn.disabled = false; btn.textContent = '📱 Build APK (Local)'; } }
      });
      $('#previewStartBtn')?.addEventListener('click', async () => {
        try {
          toast('Đang khởi động Docker Preview…');
          await api(`projects/${snapshot.project.id}/preview/start`, { method: 'POST' });
          await refreshPreviewStatusUI(snapshot.project.id);
          toast('Docker Preview đã khởi động');
        } catch (err) { toast(err.message); }
      });
      $('#previewStopBtn')?.addEventListener('click', async () => {
        try {
          await api(`projects/${snapshot.project.id}/preview/stop`, { method: 'POST' });
          await refreshPreviewStatusUI(snapshot.project.id);
          toast('Đã dừng Docker Preview');
        } catch (err) { toast(err.message); }
      });
      $('#previewRefreshBtn')?.addEventListener('click', () => refreshPreviewStatusUI(snapshot.project.id));
    }

    $$('[data-accept-q]').forEach((btn) => {
      btn.onclick = async () => {
        if (!snapshot) return;
        try {
          await api(`projects/${snapshot.project.id}/messages`, { method: 'POST', body: JSON.stringify({ content: btn.dataset.acceptQ }) });
          await loadProjectSnapshot(snapshot.project.id, false);
          switchTab('workspace');
          toast('Đã gửi lựa chọn mặc định cho PM');
        } catch (err) { toast(err.message); }
      };
    });

    if (real.diagrams_json?.length) {
      await renderMermaidBlocks(body, real.diagrams_json);
    }
  }
}

$('#artifactVersionSelect').onchange = () => {
  selectedArtifactVersion = Number($('#artifactVersionSelect').value) || null;
  renderArtifacts();
};
$('#exportArtifactBtn').onclick = () => {
  if (!snapshot) return;
  window.open(`/api/projects/${snapshot.project.id}/artifacts/${selectedArtifactKind}/export`, '_blank');
};
$('#toggleJsonBtn').onclick = () => { showRawJson = !showRawJson; renderArtifacts(); };
$('#approveArtifactBtn').onclick = async () => {
  if (!snapshot) return;
  try {
    await api(`projects/${snapshot.project.id}/artifacts/${selectedArtifactKind}/approve`, { method: 'POST' });
    await loadProjectSnapshot(snapshot.project.id, false);
    toast('Đã duyệt hồ sơ');
  } catch (err) { toast(err.message); }
};
$('#editArtifactBtn').onclick = () => {
  const real = (snapshot?.artifacts || []).find((a) => a.kind === selectedArtifactKind);
  if (!real) return;
  $('#editArtifactTitle').textContent = `Chỉnh sửa · ${real.title} (v${real.version})`;
  $('#editArtifactTextarea').value = JSON.stringify(real.data_json, null, 2);
  $('#editArtifactError').textContent = '';
  $('#editArtifactDialog').showModal();
};
$('#cancelEditArtifact').onclick = () => $('#editArtifactDialog').close();
$('#saveEditArtifact').onclick = async () => {
  if (!snapshot) return;
  try {
    const data = JSON.parse($('#editArtifactTextarea').value);
    const saved = await api(`projects/${snapshot.project.id}/artifacts/${selectedArtifactKind}`, {
      method: 'PUT',
      body: JSON.stringify({ data })
    });
    $('#editArtifactDialog').close();
    selectedArtifactVersion = null;
    await loadProjectSnapshot(snapshot.project.id, false);
    toast(`Đã lưu phiên bản v${saved.version}`);
  } catch (err) {
    $('#editArtifactError').textContent = err.message;
  }
};

/* ==================== TAB 3: EXECUTION JOBS & LIVE LOGS ==================== */
let openJobModalId = null;

function getJobEvents(job) {
  if (!job || !snapshot?.events) return [];
  return [...snapshot.events]
    .filter((ev) => {
      const p = ev.payload_json || {};
      return p.job_id === job.id || p.task_id === job.task_id;
    })
    .sort((a, b) => Number(a.seq || 0) - Number(b.seq || 0));
}

function renderJobModalContent(job, { resetScroll = false } = {}) {
  $('#jobDialogTitle').textContent = `${job.task_id} · ${job.title}`;
  const isRunning = job.status === 'running';
  const elapsedAttr = isRunning ? `data-elapsed-since="${esc(job.started_at || job.created_at)}"` : '';
  const totalAttr = isRunning ? `data-elapsed-total="${esc(job.created_at)}"` : '';
  $('#jobDialogMeta').innerHTML = `
    <span class="tag">${esc(job.role)}</span>
    <span class="tag">${esc(job.worker_name || 'Đang điều phối')}</span>
    <span class="tag">${esc(job.model_used || '—')}</span>
    <span class="tag ${job.status === 'completed' ? 'ok' : (isRunning ? 'warn' : (job.status === 'failed' || job.status === 'blocked' ? 'danger' : ''))}">${esc(job.status)}</span>
    <span class="tag">Lần ${job.attempt}/${job.max_attempts}</span>
    ${isRunning ? `<span class="tag warn" ${elapsedAttr}>Lượt này · ${elapsedSince(job.started_at || job.created_at)}</span>` : ''}
    ${isRunning && job.attempt > 1 ? `<span class="tag" ${totalAttr}>Tổng · ${elapsedSince(job.created_at)}</span>` : ''}
  `;

  const evs = getJobEvents(job);
  const logsHost = $('#jobDialogLogs');
  const lastSeq = evs.length ? (evs[evs.length - 1].seq || evs.length) : 0;
  const logSig = `${job.id}:${evs.length}:${lastSeq}:${job.status}:${job.last_error || ''}`;

  // Skip re-rendering log DOM when nothing changed (eliminates 5s scroll jumps!)
  if (resetScroll || logsHost.dataset.logSig !== logSig) {
    const prevScroller = logsHost.querySelector('.job-log-scroll');
    const prevScrollTop = prevScroller ? prevScroller.scrollTop : 0;
    const wasAtBottom = resetScroll || !prevScroller
      ? true
      : (prevScroller.scrollHeight - prevScroller.scrollTop - prevScroller.clientHeight < 36);
    const prevPreScroll = new Map();
    if (!resetScroll && prevScroller) {
      prevScroller.querySelectorAll('pre[data-ev-seq]').forEach((pre) => {
        prevPreScroll.set(pre.dataset.evSeq, { top: pre.scrollTop, left: pre.scrollLeft });
      });
    }

    const logsHtml = evs.length
      ? evs.map((ev, idx) => {
          const p = ev.payload_json || {};
          const detail = p.detail || p.logs || p.error || '';
          const seqKey = String(ev.seq || idx);
          return `
            <div style="padding:8px 10px;border-bottom:1px solid var(--border);font-size:12.5px">
              <div style="display:flex;justify-content:space-between;gap:8px;align-items:baseline">
                <span><code style="font-size:11px">${esc(ev.event_type)}</code> <strong>${esc(ev.summary)}</strong></span>
                <span class="muted" style="flex-shrink:0">${esc(fmtTime(ev.created_at))}</span>
              </div>
              ${detail ? `<pre class="code-view" data-ev-seq="${esc(seqKey)}" style="margin:6px 0 0;max-height:180px;font-size:11.5px">${esc(detail)}</pre>` : ''}
            </div>`;
        }).join('')
      : '<div class="muted" style="padding:12px">Chưa có dòng log sự kiện nào cho ticket này.</div>';

    const showJumpBtn = !resetScroll && !wasAtBottom && logsHost.dataset.logSig && logsHost.dataset.logSig !== logSig;
    logsHost.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;gap:8px">
        <strong style="font-size:12.5px">Nhật ký tiến trình trực tiếp (${evs.length} bước)</strong>
        <div style="display:flex;align-items:center;gap:8px">
          ${showJumpBtn ? '<button type="button" class="btn sm" id="jobLogJumpBottomBtn" style="padding:2px 8px;font-size:11.5px">↓ Dòng mới nhất</button>' : ''}
          ${isRunning ? '<span class="muted">Tự động cập nhật qua SSE…</span>' : ''}
        </div>
      </div>
      <div class="card-surface job-log-scroll" style="padding:0;max-height:360px;overflow-y:auto;overflow-anchor:none">${logsHtml}</div>
      ${job.last_error ? `<div class="error-detail" style="margin-top:8px"><strong>Lỗi gần nhất:</strong> ${esc(job.last_error)}</div>` : ''}
    `;
    logsHost.dataset.logSig = logSig;

    const nextScroller = logsHost.querySelector('.job-log-scroll');
    if (nextScroller) {
      nextScroller.querySelectorAll('pre[data-ev-seq]').forEach((pre) => {
        const saved = prevPreScroll.get(pre.dataset.evSeq);
        if (saved) {
          pre.scrollTop = saved.top;
          pre.scrollLeft = saved.left;
        }
      });
      nextScroller.scrollTop = wasAtBottom ? nextScroller.scrollHeight : prevScrollTop;
      logsHost.querySelector('#jobLogJumpBottomBtn')?.addEventListener('click', () => {
        nextScroller.scrollTop = nextScroller.scrollHeight;
        logsHost.querySelector('#jobLogJumpBottomBtn')?.remove();
      });
    }
  }

  const bodyText = JSON.stringify({
    payload: job.payload_json,
    result: job.result_json,
    last_error: job.last_error || null,
    created_at: job.created_at,
    started_at: job.started_at,
    finished_at: job.finished_at
  }, null, 2);
  if ($('#jobDialogBody').textContent !== bodyText) {
    $('#jobDialogBody').textContent = bodyText;
  }
}

function openJobModal(job) {
  openJobModalId = job.id;
  renderJobModalContent(job, { resetScroll: true });
  if (!$('#jobDialog').open) $('#jobDialog').showModal();
}

$('#jobDialog')?.addEventListener('close', () => {
  openJobModalId = null;
  if ($('#jobDialogLogs')) delete $('#jobDialogLogs').dataset.logSig;
});

function fmtTokens(n) {
  const num = Number(n || 0);
  if (!num) return '0';
  if (num >= 1_000_000) return (num / 1_000_000).toFixed(2) + 'M';
  if (num >= 1_000) return (num / 1_000).toFixed(1) + 'k';
  return String(num);
}

function renderTelemetryPanel() {
  const host = $('#telemetryPanel');
  if (!host) return;
  const tel = snapshot?.telemetry;
  if (!tel || !tel.totals || !tel.totals.jobs) {
    host.innerHTML = '';
    return;
  }
  const t = tel.totals;
  const activeRoles = (tel.by_role || []).filter((r) => r.jobs > 0);
  host.innerHTML = `
    <div class="telemetry-panel">
      <div class="kpi-strip">
        <div class="kpi-card">
          <small>Tổng Token đã dùng</small>
          <strong>${esc(fmtTokens(t.total_tokens))}</strong>
          <span>In ${esc(fmtTokens(t.input_tokens))} · Out ${esc(fmtTokens(t.output_tokens))}${t.thinking_tokens ? ' · Think ' + esc(fmtTokens(t.thinking_tokens)) : ''}</span>
        </div>
        <div class="kpi-card">
          <small>Tổng thời gian xử lý AI</small>
          <strong>${esc(t.duration_s)}s</strong>
          <span>Trung bình ${esc(t.avg_duration_s)}s / ticket</span>
        </div>
        <div class="kpi-card">
          <small>Tỉ lệ đạt lần đầu (First-Pass)</small>
          <strong>${esc(t.first_pass_rate)}%</strong>
          <span>${t.first_pass}/${t.completed} không cần sửa · ${t.autofix_rounds || 0} vòng tự sửa</span>
        </div>
        <div class="kpi-card">
          <small>Chế độ &amp; Runtime Stack</small>
          <strong>${esc(snapshot.project.oversight_mode || 'steer')}</strong>
          <span>${esc(snapshot.project.policy_json?.runtime_stack || 'python-fastapi')} · ${t.completed}/${t.jobs} pass</span>
        </div>
      </div>
      ${activeRoles.length ? `
        <details class="card-surface" style="padding:10px 14px">
          <summary style="cursor:pointer;font-size:12.5px;font-weight:600">Chi tiết Token &amp; Hiệu suất theo 6 vai trò (${activeRoles.length} phòng ban đã chạy)</summary>
          <table class="clean-table" style="margin-top:10px">
            <thead><tr><th>Vai trò</th><th>Ticket (Pass/Lỗi)</th><th>Tokens (In / Out / Think)</th><th>Tổng thời gian</th><th>TB / ticket</th><th>First-Pass</th></tr></thead>
            <tbody>${activeRoles.map((r) => `
              <tr>
                <td><strong>${esc(r.role)}</strong></td>
                <td>${r.completed}/${r.jobs}${r.failed ? ` <span class="tag danger">${r.failed} lỗi</span>` : ''}</td>
                <td><code>${esc(fmtTokens(r.total_tokens))}</code> <span class="muted">(${esc(fmtTokens(r.input_tokens))} / ${esc(fmtTokens(r.output_tokens))}${r.thinking_tokens ? ' / ' + esc(fmtTokens(r.thinking_tokens)) : ''})</span></td>
                <td>${esc(r.duration_s)}s</td>
                <td class="muted">${esc(r.avg_duration_s)}s</td>
                <td><span class="tag ${r.first_pass_rate >= 80 ? 'ok' : 'warn'}">${esc(r.first_pass_rate)}%</span></td>
              </tr>`).join('')}
            </tbody>
          </table>
        </details>` : ''}
    </div>
  `;
}

function renderBoard() {
  renderTelemetryPanel();
  const paused = Boolean(snapshot?.project?.paused);
  const jobs = snapshot?.jobs || [];
  $('#togglePauseJobsBtn').textContent = paused ? 'Tiếp tục' : 'Tạm dừng';
  $('#boardViewToggle').textContent = boardView === 'list' ? 'Dạng Kanban' : 'Dạng Danh sách';

  $('#boardSummaryPills').innerHTML = `
    <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
      <span class="tag ${paused ? 'warn' : 'ok'}">${paused ? 'Hàng đợi đang tạm dừng' : 'Dispatcher đang hoạt động (SKIP LOCKED)'}</span>
      <span class="muted">${jobs.length} tickets · ${liveWorkers.filter((w) => w.container_status === 'running').length} CLI workers online</span>
    </div>
  `;

  const container = $('#boardContainer');
  if (!jobs.length) {
    container.innerHTML = '<div class="card-surface"><span class="muted">Chưa có ticket nào trong bảng `execution_jobs`.</span></div>';
    return;
  }

  if (boardView === 'list') {
    container.innerHTML = `
      <div class="job-list">
        <div class="job-row head">
          <span>ID</span><span>Vai trò</span><span>Công việc</span><span class="hide-md">Worker / Model / Token</span><span>Trạng thái</span><span></span>
        </div>
        ${jobs.map((j) => {
          const m = j.metrics_json || {};
          const tok = m.total_tokens ? ` · ${fmtTokens(m.total_tokens)} tok` : '';
          const dur = (m.duration_s || j.result_json?.duration_s) ? ` · ${m.duration_s || j.result_json?.duration_s}s` : '';
          return `
          <div class="job-row">
            <code>${esc(j.task_id)}</code>
            <span class="muted">${esc(j.role)}</span>
            <div style="min-width:0">
              <strong style="display:block;font-weight:550">${esc(j.title)}</strong>
              ${j.last_error ? `<div class="error-detail" style="margin-top:2px">${esc(j.last_error.slice(0, 180))}</div>` : ''}
            </div>
            <span class="muted hide-md">${esc(j.worker_name || '—')}${j.model_used ? ' · ' + esc(j.model_used) : ''}${esc(tok)}${esc(dur)}</span>
            <span class="status-indicator">${statusDot(j.status)}<span>${esc(j.status)}${j.status === 'running' ? ' · ' + elapsedSince(j.started_at) : ''}</span></span>
            <div style="display:flex;gap:4px;justify-content:flex-end">
              ${['pending', 'running'].includes(j.status) ? `<button class="btn sm ghost-danger" type="button" data-job-cancel="${esc(j.id)}">Hủy</button>` : ''}
              ${['failed', 'blocked'].includes(j.status) ? `<button class="btn sm" type="button" data-job-retry="${esc(j.id)}">Thử lại</button>` : ''}
              <button class="btn sm ghost" type="button" data-job-view="${esc(j.id)}">Chi tiết</button>
            </div>
          </div>`;
        }).join('')}
      </div>`;
  } else {
    const cols = [
      { key: 'pending', label: 'Pending' },
      { key: 'running', label: 'Running' },
      { key: 'blocked', label: 'Blocked / Failed' },
      { key: 'completed', label: 'Completed' }
    ];
    container.innerHTML = `<div class="kanban-cols">${cols.map((col) => {
      const items = jobs.filter((j) => col.key === 'blocked' ? ['blocked', 'failed'].includes(j.status) : j.status === col.key);
      return `<section class="k-col">
        <div class="k-col-head"><span>${col.label}</span><span class="muted">${items.length}</span></div>
        ${items.map((j) => `
          <article class="k-card" data-job-view="${esc(j.id)}">
            <div style="display:flex;justify-content:space-between;align-items:center">
              <code style="font-size:11.5px">${esc(j.task_id)}</code>
              <span class="muted">${esc(j.role)}</span>
            </div>
            <h4>${esc(j.title)}</h4>
            <div class="muted">${esc(j.worker_name || '—')} · Lần ${j.attempt}/${j.max_attempts}</div>
          </article>
        `).join('') || '<div class="muted" style="text-align:center;padding:24px 0">Trống</div>'}
      </section>`;
    }).join('')}</div>`;
  }

  $$('[data-job-view]').forEach((el) => {
    el.onclick = () => {
      const job = jobs.find((j) => j.id === el.dataset.jobView);
      if (job) openJobModal(job);
    };
  });
  $$('[data-job-retry]').forEach((el) => {
    el.onclick = async (e) => {
      e.stopPropagation();
      try {
        await api(`projects/${snapshot.project.id}/jobs/${el.dataset.jobRetry}/retry`, { method: 'POST' });
        await loadProjectSnapshot(snapshot.project.id, false);
        toast('Đã đưa ticket vào hàng đợi chạy lại');
      } catch (err) { toast(err.message); }
    };
  });
  $$('[data-job-cancel]').forEach((el) => {
    el.onclick = async (e) => {
      e.stopPropagation();
      try {
        await api(`projects/${snapshot.project.id}/jobs/${el.dataset.jobCancel}/cancel`, { method: 'POST' });
        await loadProjectSnapshot(snapshot.project.id, false);
        toast('Đã hủy ticket');
      } catch (err) { toast(err.message); }
    };
  });
}

$('#closeJobDialog').onclick = () => $('#jobDialog').close();
$('#boardViewToggle').onclick = () => { boardView = boardView === 'list' ? 'kanban' : 'list'; renderBoard(); };
$('#togglePauseJobsBtn').onclick = async () => {
  if (!snapshot) return;
  try {
    await api(`projects/${snapshot.project.id}/jobs/pause`, {
      method: 'POST',
      body: JSON.stringify({ paused: !snapshot.project.paused })
    });
    await loadProjectSnapshot(snapshot.project.id, false);
  } catch (err) { toast(err.message); }
};

/* ==================== TAB 4: DOMAIN EVENTS ==================== */
function renderEvents() {
  const filter = $('#eventRoleFilter').value;
  const rows = (snapshot?.events || []).filter((ev) => filter === 'all' || ev.role === filter);
  $('#eventList').innerHTML = rows.map((ev) => `
    <button type="button" class="ev-item ${ev.seq === selectedEventSeq ? 'active' : ''}" data-ev="${ev.seq}">
      <div style="min-width:0">
        <code>#${ev.seq} ${esc(ev.event_type)}</code>
        <small>${esc(ev.summary)}</small>
      </div>
      <div style="text-align:right;flex-shrink:0">
        <span class="tag">${esc(ev.role)}</span>
        <div class="muted" style="margin-top:4px;font-variant-numeric:tabular-nums">${esc(fmtTime(ev.created_at))}</div>
      </div>
    </button>
  `).join('') || '<div class="muted" style="padding:20px">Chưa có sự kiện nào.</div>';

  $$('[data-ev]').forEach((btn) => {
    btn.onclick = () => { selectedEventSeq = Number(btn.dataset.ev); renderEvents(); };
  });

  const selected = rows.find((e) => e.seq === selectedEventSeq) || rows[0];
  if (selected) {
    $('#eventDetailBadge').textContent = `#${selected.seq} · ${selected.role} · ${fmtTime(selected.created_at)}`;
    $('#eventDetailPre').textContent = JSON.stringify(selected, null, 2);
  } else {
    $('#eventDetailBadge').textContent = '';
    $('#eventDetailPre').textContent = 'Chưa có sự kiện.';
  }
}
$('#eventRoleFilter').onchange = renderEvents;

/* ==================== TAB 5: LIVE AI MANAGEMENT ==================== */
function renderLiveSidebars() {
  if (!aiState) return;
  const assignedCount = aiState.roles.filter((r) => aiState.assignments[r]).length;
  const okCount = aiState.roles.filter((r) => {
    const cid = aiState.assignments[r];
    return aiState.connections.find((c) => c.id === cid && c.status === 'ok');
  }).length;
  $('#teamSummary').textContent = `${assignedCount}/${aiState.roles.length} vai trò (${okCount} ✓)`;
  $('#teamDot').className = 'dot ' + (okCount >= 2 ? 'ok' : assignedCount > 0 ? 'warn' : '');

  $('#liveRoleRoster').innerHTML = aiState.roles.map((role) => {
    const cid = aiState.assignments[role];
    const conn = aiState.connections.find((c) => c.id === cid);
    return `
      <div class="roster-row">
        <div>
          <strong>${esc(role)}</strong>
          <small>${conn ? esc(conn.name) : 'Chưa gắn'}</small>
        </div>
        ${statusDot(conn?.status || '')}
      </div>`;
  }).join('');

  if (!liveWorkers.length) {
    $('#liveWorkerQuotas').innerHTML = '<span class="muted">Chưa có worker đang chạy.</span>';
    return;
  }

  $('#liveWorkerQuotas').innerHTML = liveWorkers.map((w) => {
    const limits = w.account?.quota?.limits || [];
    const bars = limits.slice(0, 2).map((lim) => {
      const rem = typeof lim.remaining_percent === 'number' ? lim.remaining_percent : (typeof lim.used_percent === 'number' ? 100 - lim.used_percent : null);
      const val = rem === null ? null : Math.max(0, Math.min(100, rem));
      const lvl = val === null ? '' : val <= 10 ? 'critical' : val <= 25 ? 'low' : '';
      const win = lim.window_label || (lim.window_minutes === 300 ? '5 giờ' : lim.window_minutes === 10080 ? '7 ngày' : 'Hạn mức');
      return `<div class="wq-cell">${esc(win)} <b>${val === null ? '—' : Math.round(val) + '%'}</b><div class="wq-track"><div class="wq-fill ${lvl}" style="width:${val ?? 0}%"></div></div></div>`;
    }).join('');
    return `
      <div class="worker-quota-card">
        <div class="wq-head">
          <strong>${esc(w.name)}</strong>
          <span class="status-indicator">${statusDot(w.container_status === 'running' ? 'ok' : '')}<span class="muted">${esc(w.provider)}</span></span>
        </div>
        <div class="muted" style="font-family:var(--font-mono);font-size:11px">${esc(w.selected_model || 'CLI default')}</div>
        ${bars ? `<div class="wq-bars">${bars}</div>` : ''}
      </div>`;
  }).join('');
}

let draftRoleAssignments = null;

function isRolesDirty() {
  if (!aiState || !draftRoleAssignments) return false;
  return aiState.roles.some((r) => (draftRoleAssignments[r] || '') !== (aiState.assignments[r] || ''));
}

function updateRolesSaveControls() {
  const dirty = isRolesDirty();
  const badge = $('#rolesDirtyBadge');
  const saveBtn = $('#saveRolesBtn');
  if (badge) {
    badge.hidden = !dirty;
    badge.className = 'tag warn';
  }
  if (saveBtn) saveBtn.disabled = !dirty;
}

function renderAI() {
  if (!aiState) return;
  if (!draftRoleAssignments) {
    draftRoleAssignments = { ...aiState.assignments };
  }
  $('#aiCount').textContent = aiState.connections.length;
  $('#connections').innerHTML = aiState.connections.map((c) => {
    const waiting = busyConnections.has(c.id);
    const provName = aiState.catalog.find((p) => p.id === c.provider)?.name || c.provider;
    const statusLabel = c.status === 'ok' ? 'Sẵn sàng' : (c.status === 'error' ? 'Lỗi / Chết' : 'Chưa kiểm tra');
    const statusCls = c.status === 'ok' ? 'ok' : (c.status === 'error' ? 'danger' : 'warn');
    return `
      <div class="conn-row">
        <div style="padding-top:6px">${statusDot(waiting ? '' : c.status)}</div>
        <div class="conn-copy">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
            <strong>${esc(c.name)}</strong>
            <span class="tag ${statusCls}" style="font-size:11px">${esc(statusLabel)}</span>
          </div>
          <small>${esc(provName)} · <code>${esc(c.model || 'CLI default')}</code></small>
          <small>${c.checked ? 'Kiểm tra: ' + new Date(c.checked * 1000).toLocaleString('vi-VN') : 'Chưa kiểm tra'} ${c.has_secret ? '· Key đã mã hóa' : ''}</small>
          ${c.status === 'error' ? `<details class="error-detail" open><summary>Chi tiết lỗi</summary>${esc(c.detail)}</details>` : ''}
        </div>
        <div style="display:flex;gap:6px">
          <button class="btn sm" data-test="${c.id}" ${waiting ? 'disabled' : ''}>${waiting ? 'Đang test…' : 'Kiểm tra'}</button>
          <button class="btn sm ghost-danger" data-delete="${c.id}" ${waiting ? 'disabled' : ''}>Gỡ</button>
        </div>
      </div>`;
  }).join('') || '<div class="muted" style="padding:12px 0">Chưa có kết nối nào. Hãy mở <b>Quản lý Worker &amp; API (:8060)</b> để tạo Worker hoặc thêm API Key, rồi bấm <b>Tải lại kết nối</b>.</div>';

  $('#roles').innerHTML = aiState.roles.map((role) => {
    const selected = draftRoleAssignments[role] || '';
    const c = aiState.connections.find((x) => x.id === selected);
    const deadAssigned = Boolean(c && c.status === 'error');
    return `
      <div class="role-assign-row">
        <div>
          <b>${esc(role)}</b>
          <small>${esc(ROLE_DESC[role] || '')}</small>
          ${deadAssigned ? `<div style="color:var(--danger);font-size:11.5px;margin-top:2px">⚠ Kết nối đang lỗi — hãy kiểm tra lại hoặc chọn model khác!</div>` : ''}
        </div>
        <select data-role="${esc(role)}">
          <option value="">Chưa gắn AI</option>
          ${aiState.connections.map((x) => {
            const isDead = x.status === 'error';
            const prefix = x.status === 'ok' ? '✓ ' : (isDead ? '✕ [LỖI] ' : '○ ');
            const label = `${prefix}${x.name} (${x.model || 'CLI default'})`;
            return `<option value="${x.id}" ${x.id === selected ? 'selected' : ''} ${isDead && x.id !== selected ? 'disabled' : ''}>${esc(label)}</option>`;
          }).join('')}
        </select>
        <div style="display:grid;place-items:center">${statusDot(c?.status || '')}</div>
      </div>`;
  }).join('');

  $$('[data-test]').forEach((b) => { b.onclick = () => testConnection(b.dataset.test); });
  $$('[data-delete]').forEach((b) => { b.onclick = () => openRemoveDialog(b.dataset.delete); });
  $$('[data-role]').forEach((s) => {
    s.onchange = () => {
      draftRoleAssignments[s.dataset.role] = s.value;
      if ($('#rolesSaveError')) $('#rolesSaveError').style.display = 'none';
      renderAI();
      updateRolesSaveControls();
    };
  });
  updateRolesSaveControls();
}

async function refreshWorkersLive() {
  try {
    liveWorkers = await api('workers');
  } catch {
    liveWorkers = [];
  }
  renderLiveSidebars();
  if (activeTab === 'board') renderBoard();
}

async function refreshAI(resetDraft = true) {
  aiState = await api('state');
  if (resetDraft) {
    draftRoleAssignments = { ...aiState.assignments };
  }
  $('#managerLink').href = aiState.manager_url;
  $('#managerInlineLink').href = aiState.manager_url;
  updateNavBadges();
  renderLiveSidebars();
  renderAI();
}

async function syncAndRefreshAI(showToast = true) {
  const btn = $('#reloadAiConnectionsBtn');
  if (btn) { btn.disabled = true; btn.textContent = 'Đang đồng bộ…'; }
  try {
    aiState = await api('connections/sync-workers', { method: 'POST' });
    draftRoleAssignments = { ...aiState.assignments };
    $('#managerLink').href = aiState.manager_url;
    $('#managerInlineLink').href = aiState.manager_url;
    updateNavBadges();
    await refreshWorkersLive();
    renderAI();
    if (showToast) toast('Đã đồng bộ kết nối từ Worker Manager & API');
  } catch (err) {
    await refreshAI(true).catch(() => {});
    if (showToast) toast(err.message);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '↻ Tải lại kết nối'; }
  }
}

async function testConnection(id) {
  busyConnections.add(id);
  renderAI();
  try {
    const r = await api('connections/' + id + '/test', { method: 'POST' });
    toast(r.status === 'ok' ? 'Kết nối hoạt động tốt' : 'Kiểm tra thất bại: ' + (r.detail || ''));
  } catch (e) { toast(e.message); }
  finally { busyConnections.delete(id); await refreshAI(false); }
}

$('#reloadAiConnectionsBtn')?.addEventListener('click', () => syncAndRefreshAI(true));

$('#testAllConnectionsBtn')?.addEventListener('click', async () => {
  const btn = $('#testAllConnectionsBtn');
  if (btn) { btn.disabled = true; btn.textContent = 'Đang kiểm tra…'; }
  try {
    const r = await api('connections/test-all', { method: 'POST' });
    if (r.state) {
      aiState = r.state;
      draftRoleAssignments = { ...aiState.assignments };
    } else {
      await refreshAI(true);
    }
    const vals = Object.values(r.results || {});
    const okCount = vals.filter((x) => x.status === 'ok').length;
    updateNavBadges();
    renderLiveSidebars();
    renderAI();
    toast(`Đã kiểm tra ${vals.length} kết nối: ${okCount} hoạt động, ${vals.length - okCount} lỗi`);
  } catch (err) {
    toast(err.message);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = 'Kiểm tra toàn bộ'; }
  }
});

$('#saveRolesBtn')?.addEventListener('click', async () => {
  if (!aiState || !draftRoleAssignments) return;
  const errBox = $('#rolesSaveError');
  if (errBox) errBox.style.display = 'none';
  // Client-side guard against assigning dead/error connections
  const deadRoles = aiState.roles.filter((r) => {
    const cid = draftRoleAssignments[r];
    if (!cid) return false;
    const c = aiState.connections.find((x) => x.id === cid);
    return c && c.status === 'error';
  });
  if (deadRoles.length) {
    const msg = `Không thể lưu: các vai trò (${deadRoles.join(', ')}) đang gắn kết nối lỗi/ngưng hoạt động. Hãy đổi sang kết nối đang hoạt động hoặc bấm Kiểm tra lại.`;
    if (errBox) { errBox.textContent = msg; errBox.style.display = 'block'; }
    toast(msg);
    return;
  }
  const btn = $('#saveRolesBtn');
  if (btn) { btn.disabled = true; btn.textContent = 'Đang lưu…'; }
  try {
    await api('roles', {
      method: 'PUT',
      body: JSON.stringify({ assignments: draftRoleAssignments })
    });
    await refreshAI(true);
    toast('Đã lưu cấu hình phân công 6 vai trò');
  } catch (err) {
    if (errBox) { errBox.textContent = err.message; errBox.style.display = 'block'; }
    toast(err.message);
  } finally {
    if (btn) btn.textContent = 'Lưu cấu hình';
    updateRolesSaveControls();
  }
});

$('#refreshLiveWorkers')?.addEventListener('click', async () => { await refreshWorkersLive(); toast('Đã làm mới CLI Workers'); });

function openRemoveDialog(id) {
  const conn = aiState.connections.find((c) => c.id === id);
  if (!conn) return;
  removingId = id;
  $('#removeTarget').textContent = conn.name + ' · ' + (conn.model || 'CLI default');
  $('#removeError').textContent = '';
  $('#removeDialog').showModal();
}
$('#cancelRemove').onclick = () => { if (!removingBusy) $('#removeDialog').close(); };
$('#confirmRemove').onclick = async () => {
  if (!removingId || removingBusy) return;
  removingBusy = true;
  $('#confirmRemove').disabled = true;
  try {
    await api('connections/' + removingId, { method: 'DELETE' });
    $('#removeDialog').close();
    removingId = null;
    await refreshAI(true);
    toast('Đã gỡ kết nối AI');
  } catch (err) {
    $('#removeError').textContent = err.message;
  } finally {
    removingBusy = false;
    $('#confirmRemove').disabled = false;
  }
};

/* Live elapsed timer tick for active jobs (never resets or closes modals) */
setInterval(() => {
  $$('[data-elapsed-since]').forEach((el) => {
    const iso = el.dataset.elapsedSince;
    if (!iso) return;
    const prefix = el.id === 'activeJobTimer' ? 'Đang chạy · ' : 'Lượt này · ';
    el.textContent = prefix + elapsedSince(iso);
  });
  $$('[data-elapsed-total]').forEach((el) => {
    const iso = el.dataset.elapsedTotal;
    if (iso) el.textContent = 'Tổng · ' + elapsedSince(iso);
  });
}, 1000);

/* ==================== BOOT ==================== */
Promise.all([syncAndRefreshAI(false), loadProjects()]).catch((e) => toast(e.message));
setInterval(() => { if (!document.hidden) refreshWorkersLive(); }, 15000);
