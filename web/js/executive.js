/**
 * Domain: Executive Outsource Org Dashboard, Multi-AI Org Chart, Token/KV-Cache Economics & 1-Click Client Handover.
 * Defines: loadExecutiveOverview, renderExecutiveOverview
 * LoadedBy: web/index.html
 */
let executiveCache = null;

function fmtNum(n) {
  return Number(n || 0).toLocaleString('vi-VN');
}

function fmtCompactTok(n) {
  const v = Number(n || 0);
  if (v >= 1_000_000) return (v / 1_000_000).toFixed(2) + 'M';
  if (v >= 1_000) return (v / 1_000).toFixed(1) + 'k';
  return String(v);
}

async function loadExecutiveOverview() {
  const root = $('#executiveBody');
  if (root && !executiveCache) {
    root.innerHTML = '<div class="card-surface"><p class="muted" style="margin:0">Đang tổng hợp dữ liệu công ty AI…</p></div>';
  }
  try {
    executiveCache = await api('executive/overview');
    const navExec = $('#navExecCount');
    if (navExec) navExec.textContent = String((executiveCache.summary || {}).total_projects || 0);
    if (activeTab === 'executive') renderExecutiveOverview();
  } catch (err) {
    if (root) root.innerHTML = `<div class="errorbox" style="display:block">Không tải được bảng Executive: ${esc(err.message)}</div>`;
  }
}

function renderExecutiveOverview() {
  const root = $('#executiveBody');
  if (!root || !executiveCache) return;
  const s = executiveCache.summary || {};
  const roster = executiveCache.org_roster || [];
  const pairs = executiveCache.cross_ai_pairs || {};
  const projects = executiveCache.projects || [];
  const playbooks = (executiveCache.playbooks || {}).domain_playbooks || [];

  const cachePct = Math.max(0, Math.min(100, Number(s.cache_efficiency_pct || 0)));
  const estDirectCost = ((Number(s.total_tokens || 0) / 1_000_000) * 1.25).toFixed(2);
  const estCacheSavedUsd = ((Number(s.cache_read_tokens || 0) / 1_000_000) * 1.1).toFixed(2);

  root.innerHTML = `
    <!-- KPI Executive Strip -->
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px">
      <div class="card-surface" style="padding:14px">
        <div class="muted" style="font-size:11.5px;text-transform:uppercase;letter-spacing:0.04em">Tổng dự án / Ticket</div>
        <div style="font-size:24px;font-weight:800;margin:4px 0">${fmtNum(s.total_projects)} <span class="muted" style="font-size:13px;font-weight:500">/ ${fmtNum(s.completed_jobs)} xong</span></div>
        <div style="font-size:12px"><span class="tag ok">First-Pass ${esc(s.first_pass_pct)}%</span></div>
      </div>

      <div class="card-surface" style="padding:14px">
        <div class="muted" style="font-size:11.5px;text-transform:uppercase;letter-spacing:0.04em">Hiệu suất KV-Cache</div>
        <div style="font-size:24px;font-weight:800;margin:4px 0">${fmtCompactTok(s.cache_read_tokens)} <span class="muted" style="font-size:13px;font-weight:500">tok tiết kiệm</span></div>
        <div style="height:6px;background:var(--surface-subtle);border-radius:99px;overflow:hidden;margin:6px 0">
          <div style="height:100%;width:${cachePct}%;background:#16a34a"></div>
        </div>
        <div class="muted" style="font-size:11.5px">Tỷ lệ Cache ${cachePct}% · ~\$${estCacheSavedUsd} tiết kiệm</div>
      </div>

      <div class="card-surface" style="padding:14px">
        <div class="muted" style="font-size:11.5px;text-transform:uppercase;letter-spacing:0.04em">Phản biện Đa-AI &amp; 0-Token Gate</div>
        <div style="font-size:24px;font-weight:800;margin:4px 0">${fmtNum(s.cross_ai_reviews)} <span class="muted" style="font-size:13px;font-weight:500">Cross-AI</span></div>
        <div style="font-size:12px;display:flex;gap:6px;flex-wrap:wrap">
          <span class="tag ok">${fmtNum(s.zero_token_gates)} cổng 0-token</span>
          ${s.pr_critical_caught ? `<span class="tag warn">Chặn ${s.pr_critical_caught} lỗi CRITICAL</span>` : ''}
        </div>
      </div>

      <div class="card-surface" style="padding:14px">
        <div class="muted" style="font-size:11.5px;text-transform:uppercase;letter-spacing:0.04em">Bộ nhớ Công ty &amp; Chi phí</div>
        <div style="font-size:24px;font-weight:800;margin:4px 0">${fmtNum(s.active_lessons)} <span class="muted" style="font-size:13px;font-weight:500">bài học (${fmtNum(s.lessons_applied)}×)</span></div>
        <div class="muted" style="font-size:11.5px">Token mới: ${fmtCompactTok(s.total_tokens)} (~ước tính \$${estDirectCost}) · Hao phí: ${fmtCompactTok(s.wasted_tokens)}</div>
      </div>
    </div>

    <!-- Multi-AI Org Chart & Cross-AI Pairing -->
    <section class="card-surface">
      <div class="drawer-section-head" style="margin-bottom:10px">
        <h4>Sơ đồ Tổ chức Đa-AI (Multi-AI Software House Roster)</h4>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          ${Object.entries(pairs).map(([author, info]) => `
            <span class="tag ${info.cross_provider ? 'ok' : ''}" title="Cặp phản biện chéo tự động">
              ${esc(author)} ⇄ ${esc(info.reviewer_role)} (${esc(info.reviewer_connection || 'Auto')}${info.cross_provider ? ' · Cross-AI' : ''})
            </span>`).join('')}
        </div>
      </div>
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px">
        ${roster.map((r) => `
          <div style="padding:10px 12px;border:1px solid var(--border);border-radius:8px;background:var(--surface-subtle)">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px">
              <strong style="font-size:13px">${esc(r.role)}</strong>
              <span class="dot ${r.assigned ? 'ok' : 'danger'}"></span>
            </div>
            <div style="font-size:12.5px;font-weight:600">${esc(r.connection_name || 'Chưa gắn AI')}</div>
            <div class="muted" style="font-size:11.5px;margin-top:2px">${esc(r.cli_tool || r.provider || '—')} · ${esc(r.model || '—')}</div>
          </div>`).join('')}
      </div>
      ${playbooks.length ? `
        <div style="margin-top:12px;display:flex;gap:6px;flex-wrap:wrap;align-items:center">
          <span class="muted" style="font-size:12px">Playbook chuyên ngành tự động kích hoạt (${playbooks.length}):</span>
          ${playbooks.map((pb) => `<span class="tag">${esc(pb.domain_id)}</span>`).join('')}
        </div>` : ''}
    </section>

    <!-- Client Delivery Portfolio -->
    <section class="card-surface">
      <div class="drawer-section-head" style="margin-bottom:10px">
        <h4>Danh mục Dự án &amp; Bàn giao Khách hàng (${projects.length})</h4>
        <button class="btn sm primary" id="execNewProjectBtn" type="button">＋ Nhận dự án / Import Repo</button>
      </div>
      ${projects.length ? `
        <div style="overflow-x:auto">
          <table class="clean-table">
            <thead>
              <tr>
                <th>Dự án</th>
                <th>Stack / Chế độ</th>
                <th>Tiến độ</th>
                <th>Chất lượng</th>
                <th>Token · KV-Cache</th>
                <th>Bàn giao 1-Click</th>
              </tr>
            </thead>
            <tbody>
              ${projects.map((p) => `
                <tr>
                  <td>
                    <a href="#" data-open-proj="${esc(p.id)}" style="font-weight:700;color:inherit;text-decoration:none">${esc(p.name)}</a>
                    <div class="muted" style="font-size:11.5px">${esc(p.product_type)}</div>
                  </td>
                  <td>
                    <code>${esc(p.runtime_stack)}</code>
                    <div style="margin-top:3px"><span class="tag ${p.mode === 'brownfield' ? 'warn' : ''}">${p.mode === 'brownfield' ? 'Brownfield Repo' : 'Greenfield'}</span></div>
                  </td>
                  <td>
                    <span class="tag ${p.stage >= 5 ? 'ok' : 'warn'}">Stage ${esc(p.stage)}/5</span>
                    <div class="muted" style="font-size:11.5px;margin-top:3px">${p.completed_jobs} xong · FP ${p.first_pass_pct}%</div>
                  </td>
                  <td>
                    ${p.visual_ux_score != null ? `<span class="tag ${p.visual_ux_score >= 6 ? 'ok' : 'danger'}">UX ${p.visual_ux_score}/10</span>` : '<span class="muted">—</span>'}
                    ${p.cross_ai_reviews ? `<div class="muted" style="font-size:11.5px;margin-top:3px">${p.cross_ai_reviews} Cross-AI</div>` : ''}
                  </td>
                  <td>
                    <div style="font-size:12px">${fmtCompactTok(p.total_tokens)} tok</div>
                    <div class="muted" style="font-size:11.5px">Cache: ${fmtCompactTok(p.cache_read_tokens)} · ${p.zero_token_gates}× 0-tok</div>
                  </td>
                  <td>
                    <div style="display:flex;gap:6px;flex-wrap:wrap">
                      <a class="btn sm btn-preview-cta" href="${esc(p.handover_url)}" download>📦 Handover ZIP</a>
                      ${p.preview_url ? `<a class="btn sm ghost" href="${esc(p.preview_url)}" target="_blank" rel="noopener">Preview ↗</a>` : ''}
                      ${p.apk_available ? `<a class="btn sm ghost" href="/api/projects/${esc(p.id)}/artifacts/apk/download" download>APK (${esc(p.apk_size_mb)}MB)</a>` : ''}
                    </div>
                  </td>
                </tr>`).join('')}
            </tbody>
          </table>
        </div>` : '<p class="muted" style="margin:0">Chưa có dự án nào.</p>'}
    </section>
  `;

  $('#execNewProjectBtn')?.addEventListener('click', () => {
    $('#newProjectForm')?.reset();
    $('#projectDialog')?.showModal();
  });

  root.querySelectorAll('[data-open-proj]').forEach((a) => {
    a.addEventListener('click', async (e) => {
      e.preventDefault();
      const pid = a.dataset.openProj;
      if (!pid) return;
      activeProjectId = pid;
      localStorage.setItem('ai_orch_active_project', pid);
      renderProjectSwitcher();
      await loadProjectSnapshot(pid, true);
      switchTab('workspace');
    });
  });
}

$('#reloadExecutiveBtn')?.addEventListener('click', () => loadExecutiveOverview());

window.loadExecutiveOverview = loadExecutiveOverview;
loadExecutiveOverview();
