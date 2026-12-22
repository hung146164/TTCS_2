/**
 * Domain: Tab 2 — Structured Artifact Viewers (Req, ADR, API, Task, Code, Test, Bug) & Deployment Manifest (Preview + APK/GitHub CI).
 * Defines: renderRequirementView..renderDeploymentManifestView, refreshPreviewStatusUI, renderArtifacts
 * LoadedBy: web/index.html (4/6)
 */
function renderScreenBlueprintsSection(screens) {
  const list = Array.isArray(screens) ? screens : [];
  if (!list.length) return '';
  return `
    <div class="section-block">
      <h4>📱 Phác thảo Màn hình &amp; Bố cục UX (${list.length} màn hình — duyệt trước khi code)</h4>
      <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:14px">
        ${list.map((sc) => {
          const zones = sc.layout_zones || [];
          const acts = sc.primary_actions || [];
          const nexts = sc.next_screens || [];
          return `
            <div class="card-surface" style="padding:0;overflow:hidden;border:1px solid var(--border);display:flex;flex-direction:column">
              <div style="padding:9px 12px;background:#f8f8f6;border-bottom:1px solid var(--border);display:flex;justify-content:space-between;align-items:center;gap:8px">
                <strong style="font-size:12.5px">${esc(sc.id || 'SCR')} · ${esc(sc.name || '')}</strong>
                ${(sc.requirement_ids || []).length ? `<code style="font-size:10.5px">${esc(sc.requirement_ids.join(', '))}</code>` : ''}
              </div>
              <div style="padding:11px 12px;display:flex;flex-direction:column;gap:8px;flex:1">
                ${sc.purpose ? `<div class="muted" style="font-size:11.5px;line-height:1.45">${esc(sc.purpose)}</div>` : ''}
                ${zones.length ? `
                  <div style="display:flex;flex-direction:column;gap:5px">
                    ${zones.map((z, idx) => `
                      <div style="padding:6px 8px;border:1px dashed #cbd5e1;border-radius:6px;background:#fcfcfb;font-size:11.5px;color:var(--ink)">
                        <span class="muted" style="font-family:var(--font-mono);font-size:10px;margin-right:4px">Z${idx + 1}</span>${esc(z)}
                      </div>`).join('')}
                  </div>` : ''}
                ${acts.length ? `
                  <div style="display:flex;flex-wrap:wrap;gap:5px;margin-top:2px">
                    ${acts.map((a) => `<span class="tag" style="font-size:11px;background:#fff5f2;color:#9a3412;border:1px solid #fed7aa">▶ ${esc(a)}</span>`).join('')}
                  </div>` : ''}
                ${nexts.length ? `<div class="muted" style="font-size:11px;margin-top:auto;padding-top:6px;border-top:1px solid var(--border)">Điều hướng → <code>${esc(nexts.join(' · '))}</code></div>` : ''}
              </div>
            </div>`;
        }).join('')}
      </div>
    </div>`;
}

function renderStageReviewBanner(kind) {
  const evs = (snapshot && Array.isArray(snapshot.events)) ? snapshot.events : [];
  if (!evs.length) return '';
  let matched = [];
  if (kind === 'requirement') {
    matched = evs.filter((e) => ['pm.review_ba_revise', 'pm.review_ba_confirmed', 'ba.challenger_revise', 'ba.challenger_confirmed'].includes(e.event_type));
  } else if (kind === 'adr') {
    matched = evs.filter((e) => [
      'architect.tech_review_issues',
      'architect.tech_review_passed',
      'pm.review_architect_revise',
      'pm.review_architect_confirmed',
    ].includes(e.event_type));
  }
  if (!matched.length) return '';
  const recent = matched.slice(0, 4);
  return `
    <div class="card-surface" style="padding:12px 14px;margin-bottom:16px;border-left:3px solid #bf4520;background:#fffaf8">
      <div style="font-weight:600;font-size:12.5px;margin-bottom:6px">🛡️ Nhật ký Kiểm duyệt chéo (${recent.length} bước gần nhất)</div>
      <div style="display:flex;flex-direction:column;gap:5px;font-size:12px;color:var(--ink-secondary)">
        ${recent.map((e) => {
          const isPass = e.event_type.endsWith('passed') || e.event_type.endsWith('confirmed');
          const badge = isPass ? '<span class="tag ok" style="font-size:10.5px">PASS</span>' : '<span class="tag warn" style="font-size:10.5px">REV</span>';
          return `<div style="display:flex;align-items:flex-start;gap:7px">${badge}<span>${esc(e.summary || e.event_type)}</span></div>`;
        }).join('')}
      </div>
    </div>`;
}

function renderRequirementView(data) {
  const users = data.target_users || [];
  const inScope = data.in_scope || [];
  const outScope = data.out_of_scope || [];
  const reqs = data.requirements || [];
  const interfaces = data.interfaces || [];
  const screens = data.screen_blueprints || [];
  const constraints = data.constraints || [];
  const edgeCases = data.edge_cases || [];
  const questions = data.open_questions || [];

  return `
    ${renderStageReviewBanner('requirement')}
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

    ${renderScreenBlueprintsSection(screens)}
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
  const screens = data.screen_blueprints || [];
  return `
    ${renderStageReviewBanner('adr')}
    <div class="card-surface" style="padding:16px;margin-bottom:16px">
      <div style="display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap">
        <div><strong>Stack:</strong> ${esc(data.stack_summary || '—')}</div>
        <span class="tag">${esc(data.architecture_style || 'Modular')}</span>
      </div>
      ${data.data_strategy ? `<p class="muted" style="margin:8px 0 0;color:var(--ink-secondary)"><b>Chiến lược dữ liệu:</b> ${esc(data.data_strategy)}</p>` : ''}
    </div>
    ${renderScreenBlueprintsSection(screens)}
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
  const waveCounts = {};
  tasks.forEach((t) => { const w = t.wave || 1; waveCounts[w] = (waveCounts[w] || 0) + 1; });
  const maxParallel = Math.max(1, ...Object.values(waveCounts));
  return `
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px">
      <span class="tag ok">Độ phủ FR: ${esc(data.fr_coverage_percent ?? 100)}%</span>
      <span class="tag">${tasks.length} Task · ${(data.waves || []).length} Wave</span>
      ${maxParallel > 1 ? `<span class="tag ok">⚡ Song song tối đa ${maxParallel} Dev cùng lúc</span>` : '<span class="tag">Tuần tự (1 Dev)</span>'}
      ${(data.uncovered_frs || []).length ? `<span class="tag warn">Chưa phủ: ${esc(data.uncovered_frs.join(', '))}</span>` : ''}
    </div>
    ${warnings.length ? `<div class="card-surface" style="padding:12px;margin-bottom:14px;font-size:12px;color:var(--warn)">${warnings.map((w) => `<div>• ${esc(w)}</div>`).join('')}</div>` : ''}
    <table class="clean-table">
      <thead><tr><th>Task</th><th>Wave</th><th>Mục tiêu &amp; Phụ thuộc</th><th>Phạm vi file (allowed_files)</th><th>Lệnh Verify</th></tr></thead>
      <tbody>${tasks.map((t) => {
        const w = t.wave || 1;
        const isPar = (waveCounts[w] || 1) > 1;
        return `
        <tr>
          <td><code>${esc(t.id)}</code><div class="muted">${esc(t.estimated_effort || 'M')}</div></td>
          <td><span class="tag ${isPar ? 'ok' : ''}">Wave ${w}${isPar ? ' ⚡' : ''}</span></td>
          <td>
            <strong>${esc(t.title)}</strong>
            <div class="muted">${esc(t.objective)}</div>
            <div class="muted" style="margin-top:2px">Phụ thuộc: <code>${esc((t.depends_on || []).join(', ') || '—')}</code> · FR: <code>${esc((t.requirement_ids || []).join(', ') || '—')}</code></div>
          </td>
          <td><code style="font-size:11.5px">${esc((t.allowed_files || []).join(', '))}</code></td>
          <td><code style="font-size:11.5px">${esc((t.verify_commands || []).join(' && '))}</code></td>
        </tr>`;
      }).join('')}
      </tbody>
    </table>
  `;
}

function renderSpecAnalysisView(data) {
  const status = String(data.status || 'pass').toLowerCase();
  const statusCls = status === 'pass' ? 'ok' : (status === 'warn' ? 'warn' : 'danger');
  const score = data.score ?? 100;
  const frTotal = Number(data.fr_total || 0);
  const frUncovered = Array.isArray(data.fr_uncovered) ? data.fr_uncovered : [];
  const frCovered = Math.max(0, frTotal - frUncovered.length);
  const acTotal = Number(data.ac_total || 0);
  const acCovered = Number(data.ac_covered_estimate || 0);
  const crits = Array.isArray(data.critical_findings) ? data.critical_findings : [];
  const warns = Array.isArray(data.warnings) ? data.warnings : [];
  const lifeRisks = Array.isArray(data.lifecycle_risks) ? data.lifecycle_risks : [];
  const constViol = Array.isArray(data.constitution_violations) ? data.constitution_violations : [];
  const acMatrix = Array.isArray(data.ac_matrix) ? data.ac_matrix : [];

  return `
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px">
      <span class="tag ${statusCls}">Spec-Kit: ${esc(status.toUpperCase())} (${esc(score)}/100)</span>
      ${data.preset ? `<span class="tag">Preset: ${esc(data.preset)}</span>` : ''}
      <span class="tag ${frUncovered.length ? 'warn' : 'ok'}">FR phủ Task: ${frCovered}/${frTotal}</span>
      <span class="tag">AC ước tính phủ: ${acCovered}/${acTotal}</span>
      <span class="tag ${crits.length ? 'danger' : 'ok'}">${crits.length} lỗi chặn</span>
      <span class="tag ${warns.length ? 'warn' : ''}">${warns.length} cảnh báo</span>
    </div>
    ${crits.length ? `
      <div class="section-block" style="margin-top:0">
        <h4>Lỗi chặn cần xử lý trước khi Code (${crits.length})</h4>
        <div class="card-surface" style="padding:12px 14px;border-left:3px solid var(--danger)">
          <ul style="margin:0;padding-left:16px;font-size:12.5px;color:var(--ink)">${crits.map((c) => `<li>${esc(c)}</li>`).join('')}</ul>
        </div>
      </div>` : ''}
    ${warns.length ? `
      <div class="section-block">
        <h4>Cảnh báo nhất quán &amp; Hiến pháp Studio (${warns.length})</h4>
        <div class="card-surface" style="padding:12px 14px;border-left:3px solid var(--warn)">
          <ul style="margin:0;padding-left:16px;font-size:12.5px;color:var(--ink-secondary)">${warns.map((w) => `<li>${esc(w)}</li>`).join('')}</ul>
        </div>
      </div>` : ''}
    ${(!crits.length && !warns.length) ? `
      <div class="card-surface" style="padding:12px 14px;margin-bottom:14px;border-left:3px solid var(--ok);font-size:13px">
        Spec ↔ ADR ↔ Interface Contract ↔ Task Plan nhất quán 100% và tuân thủ Hiến pháp Studio.
      </div>` : ''}
    ${(lifeRisks.length || constViol.length) ? `
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:16px">
        <div class="card-surface" style="padding:12px 14px">
          <div class="drawer-section-head"><h4>Rủi ro vòng đời (Lifecycle)</h4></div>
          <ul style="margin:0;padding-left:16px;font-size:12.5px;color:var(--ink-secondary)">${lifeRisks.map((x) => `<li>${esc(x)}</li>`).join('') || '<li>Không phát hiện</li>'}</ul>
        </div>
        <div class="card-surface" style="padding:12px 14px">
          <div class="drawer-section-head"><h4>Vi phạm Hiến pháp Studio</h4></div>
          <ul style="margin:0;padding-left:16px;font-size:12.5px;color:var(--ink-secondary)">${constViol.map((x) => `<li>${esc(x)}</li>`).join('') || '<li>Tuân thủ đầy đủ</li>'}</ul>
        </div>
      </div>` : ''}
    ${acMatrix.length ? `
      <div class="section-block">
        <h4>Bảng đối chiếu FR → Task (${acMatrix.length})</h4>
        <table class="clean-table">
          <thead><tr><th>FR</th><th>Số AC</th><th>Task đảm nhận</th><th>Trạng thái</th></tr></thead>
          <tbody>${acMatrix.map((row) => `
            <tr>
              <td><code>${esc(row.fr_id || row.id || '')}</code></td>
              <td>${esc(row.ac_count ?? 0)}</td>
              <td><code>${esc((row.task_ids || []).join(', ') || 'Chưa gắn')}</code></td>
              <td><span class="tag ${(row.covered !== false && (row.task_ids || []).length) ? 'ok' : 'warn'}">${(row.covered !== false && (row.task_ids || []).length) ? 'Đã phủ' : 'Thiếu task'}</span></td>
            </tr>`).join('')}
          </tbody>
        </table>
      </div>` : ''}
  `;
}

function formatDevSummary(text) {
  const raw = String(text || '').trim();
  if (!raw) return '';
  const cleaned = raw
    .replace(/\[([^\]]+)\]\(file:\/\/\/[^)]*?(?:#(L\d+(?:-L?\d+)?))?\)/g, (_, name, lines) => (
      lines ? `\`${name}:${lines}\`` : `\`${name}\``
    ))
    .replace(/\/workspaces\/[a-f0-9]+\/\.worktrees\/[^/\s]+\//gi, '')
    .replace(/\s+(\d+\.\s+)/g, '\n$1');
  return esc(cleaned)
    .replace(/`([^`\n]+)`/g, '<code>$1</code>')
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,!?]|$)/g, '$1<em>$2</em>')
    .replace(/\n/g, '<br>');
}

function cleanSandboxLogs(logs) {
  return String(logs || '')
    .replace(/\/workspaces\/[a-f0-9]+\/\.worktrees\/[^/\s]+\//gi, '')
    .replace(/\/app\/data\/workspaces\/[a-f0-9]+\//gi, '');
}

function renderColoredUnifiedDiff(diffText) {
  const lines = String(diffText || '').split('\n');
  if (!lines.length || (lines.length === 1 && !lines[0])) {
    return '<div class="muted" style="padding:12px">Commit này không có thay đổi nội dung văn bản.</div>';
  }
  return lines.map((line) => {
    let cls = 'diff-ctx';
    if (line.startsWith('diff --git ') || line.startsWith('index ') || line.startsWith('--- ') || line.startsWith('+++ ')) {
      cls = 'diff-file';
    } else if (line.startsWith('@@')) {
      cls = 'diff-hunk';
    } else if (line.startsWith('+')) {
      cls = 'diff-add';
    } else if (line.startsWith('-')) {
      cls = 'diff-del';
    }
    return `<div class="diff-line ${cls}">${esc(line || ' ')}</div>`;
  }).join('');
}

async function openCommitDiffModal(projId, commitSha, taskLabel) {
  const dlg = $('#diffDialog');
  if (!dlg) return;
  $('#diffDialogTitle').textContent = `Git Diff · ${commitSha}${taskLabel ? ` (${taskLabel})` : ''}`;
  $('#diffDialogMeta').textContent = 'Đang đọc git show từ Git Workspace…';
  $('#diffDialogStat').textContent = '';
  $('#diffDialogStat').hidden = true;
  $('#diffDialogBody').innerHTML = '<div class="muted" style="padding:14px">Đang tải diff…</div>';
  dlg.dataset.rawDiff = '';
  dlg.showModal();
  try {
    const res = await api(`projects/${encodeURIComponent(projId)}/git/commit/${encodeURIComponent(commitSha)}`);
    $('#diffDialogMeta').textContent = `${res.subject || commitSha} · ${res.author || 'Coding'} · ${(res.date || '').slice(0, 19)}`;
    if (res.stat) {
      $('#diffDialogStat').textContent = res.stat;
      $('#diffDialogStat').hidden = false;
    }
    dlg.dataset.rawDiff = res.diff || '';
    $('#diffDialogBody').innerHTML = renderColoredUnifiedDiff(res.diff || '');
  } catch (err) {
    $('#diffDialogMeta').textContent = 'Không tải được Git Diff';
    $('#diffDialogBody').innerHTML = `<div class="error-detail" style="padding:12px">${esc(err.message)}</div>`;
  }
}

function renderChangedFilesChips(files) {
  const list = Array.isArray(files) ? files : [];
  if (!list.length) return '';
  const visible = list.slice(0, 6);
  const rest = list.slice(6);
  const chip = (f) => `<button type="button" class="file-chip-btn" data-view-file="${esc(f)}" title="Bấm xem nội dung tệp ${esc(f)}">${esc(f)}</button>`;
  return `
    <div class="file-chip-list">
      ${visible.map(chip).join('')}
      ${rest.length ? `<details class="file-chip-more"><summary>+${rest.length} tệp khác</summary><div class="file-chip-list" style="margin-top:4px">${rest.map(chip).join('')}</div></details>` : ''}
    </div>`;
}

function renderSourceCodeView(data, projId) {
  const done = data.completed_tasks || [];
  const total = data.total_tasks || done.length;
  const files = data.file_tree || [];
  const latestVerify = data.latest_verify || {};
  const ownershipMap = data.module_ownership || {};
  const ownershipRows = Object.values(ownershipMap);
  const evs = (snapshot && Array.isArray(snapshot.events)) ? snapshot.events : [];
  const prEvents = evs.filter((e) => [
    'coding.parallel_wave_dispatched',
    'coding.owner_routed_bugfix',
    'coding.pr_review_passed',
    'coding.pr_review_changes_requested',
    'coding.pr_owner_defended',
    'coding.pr_lead_ruling',
  ].includes(e.event_type)).slice(0, 12);

  return `
    <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:14px">
      <span class="tag ok">Tiến độ: ${done.length}/${total} Task</span>
      <span class="tag">Git Workspace cô lập trong Docker</span>
      <span class="tag ${latestVerify.ok !== false ? 'ok' : 'danger'}">Sandbox Verify: ${latestVerify.ok !== false ? 'PASS' : 'FAIL'}</span>
      ${ownershipRows.length ? `<span class="tag">🎯 ${ownershipRows.length} Module đã gắn Chính chủ</span>` : ''}
      <a class="btn sm" href="/api/projects/${esc(projId)}/workspace/download" style="margin-left:auto">Tải mã nguồn (.zip)</a>
    </div>
    ${done.length ? `
      <div class="section-block">
        <h4>Các Task đã hoàn tất &amp; Merge vào main (${done.length})</h4>
        <table class="clean-table">
          <thead><tr><th>Task</th><th>Wave · Chính chủ</th><th>Commit</th><th>Tóm tắt &amp; Tệp tin</th><th>Thời gian</th></tr></thead>
          <tbody>${done.map((t) => `
            <tr>
              <td><code>${esc(t.task_id)}</code></td>
              <td>
                <span class="tag">Wave ${t.wave || 1}</span>
                ${t.owner_seat ? `<div style="margin-top:3px"><span class="tag ok" style="font-size:10.5px">${esc(t.owner_seat)}</span></div>` : ''}
              </td>
              <td>
                ${t.commit_sha && /^[0-9a-fA-F]{6,40}$/.test(String(t.commit_sha).trim())
                  ? `<button type="button" class="btn sm commit-diff-btn" data-view-commit="${esc(t.commit_sha)}" data-commit-task="${esc(t.task_id || '')}" title="Xem thay đổi mã nguồn (git diff) của commit này"><code>${esc(String(t.commit_sha).slice(0, 7))}</code> · Diff</button>`
                  : `<code>${esc(t.commit_sha || '-')}</code>`}
              </td>
              <td>
                <strong>${esc(t.title || t.task_id)}</strong>
                <div class="muted dev-summary">${formatDevSummary(t.summary || '')}</div>
                ${renderChangedFilesChips(t.changed_files || [])}
              </td>
              <td class="muted">${esc(t.duration_s ?? '-')}s</td>
            </tr>`).join('')}
          </tbody>
        </table>
      </div>` : ''}
    ${ownershipRows.length ? `
      <div class="section-block">
        <h4>🎯 Sổ Sở Hữu Module (Module Ownership — Định tuyến Fix &amp; Phản biện)</h4>
        <table class="clean-table">
          <thead><tr><th>Module / Task</th><th>Chính chủ</th><th>Tệp sở hữu</th><th>Session</th></tr></thead>
          <tbody>${ownershipRows.map((o) => `
            <tr>
              <td><code>${esc(o.task_id)}</code><div class="muted">${esc(o.title || '')}</div></td>
              <td>
                <span class="tag ok">${esc(o.owner_seat || 'dev_1')}</span>
                ${o.connection_name ? `<div class="muted" style="font-size:11px;margin-top:2px">${esc(o.connection_name)}</div>` : ''}
              </td>
              <td><code style="font-size:11px">${esc((o.owned_files || []).slice(0, 8).join(', '))}${(o.owned_files || []).length > 8 ? ` (+${o.owned_files.length - 8})` : ''}</code></td>
              <td>${o.cli_session_id ? `<span class="tag ok" style="font-size:10.5px">Hot Cache</span>` : `<span class="muted">—</span>`}</td>
            </tr>`).join('')}
          </tbody>
        </table>
      </div>` : ''}
    ${prEvents.length ? `
      <div class="section-block">
        <h4>⚖️ Nhật ký Điều phối Song song, PR Review &amp; Phản biện Chính chủ (${prEvents.length})</h4>
        <div class="card-surface" style="padding:12px;display:flex;flex-direction:column;gap:6px;font-size:12px">
          ${prEvents.map((e) => {
            const cls = e.event_type.includes('passed') || e.event_type.includes('parallel') ? 'ok'
              : (e.event_type.includes('defended') || e.event_type.includes('ruling') || e.event_type.includes('changes') ? 'warn' : '');
            return `<div style="display:flex;align-items:flex-start;gap:8px"><span class="tag ${cls}" style="font-size:10.5px;flex-shrink:0">${esc(e.event_type.replace('coding.', ''))}</span><span style="color:var(--ink-secondary)">${esc(e.summary || '')}</span></div>`;
          }).join('')}
        </div>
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
        <div class="diff-viewer" style="max-height:360px">${renderColoredUnifiedDiff(data.latest_diff)}</div>
      </div>` : ''}
    ${latestVerify.logs ? `
      <div class="section-block">
        <h4>Log chạy Verify trong Docker Sandbox (<code>--network none</code>)</h4>
        <pre class="code-view" style="max-height:240px">${esc(cleanSandboxLogs(latestVerify.logs))}</pre>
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
  const vpMatrix = br.viewport_matrix && !br.viewport_matrix.skipped ? br.viewport_matrix : null;
  const vpRows = vpMatrix?.viewports || [];
  const visScore = data.visual_ux_score;
  const visNotes = data.visual_ux_notes || '';
  const uatList = data.human_uat_checklist || [];
  return `
    <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:14px">
      <span class="tag ${passed ? 'ok' : 'danger'}">Kết luận QA: ${passed ? 'PASS' : 'FAIL'}</span>
      <span class="tag ${sb.ok ? 'ok' : 'danger'}">Coding Tests: exit ${esc(sb.exit_code ?? 0)} (${esc(sb.duration_s ?? 0)}s)</span>
      <span class="tag ${adv.skipped ? '' : (adv.ok ? 'ok' : 'danger')}">QA Cấp 2 (Phản biện): ${adv.skipped ? 'SKIP' : (adv.ok ? 'PASS' : 'FAIL')}${adv.duration_s ? ` (${esc(adv.duration_s)}s)` : ''}</span>
      <span class="tag ${br.skipped ? '' : (br.ok ? 'ok' : 'danger')}">BrowserEnv (Playwright): ${br.skipped ? 'SKIP' : (br.ok ? 'PASS' : `${brIssues.length} lỗi`)}${br.pages_checked ? ` · ${br.pages_checked} trang` : ''}</span>
      ${br.auto_login && br.auto_login.attempted ? `<span class="tag ${(br.auto_login.succeeded || br.auto_login.ok) ? 'ok' : 'warn'}">🔐 Auto-Login: ${(br.auto_login.succeeded || br.auto_login.ok) ? `PASS (${esc(br.auto_login.username || 'seed')})` : 'Chưa vào được'}</span>` : ''}
      ${vpMatrix ? `<span class="tag ${vpMatrix.total_issues === 0 ? 'ok' : 'warn'}">Ma trận Độ phân giải: ${esc(vpMatrix.viewports_passed)}/${esc(vpMatrix.viewports_checked)} PASS</span>` : ''}
      ${visScore != null ? `<span class="tag ${visScore >= 7 ? 'ok' : (visScore >= 6 ? 'warn' : 'danger')}">Visual/UX: ${esc(visScore)}/10</span>` : ''}
      <span class="tag">${esc(data.bug_count ?? 0)} Bug</span>
      <button class="btn sm" type="button" id="artRerunQaBtn" style="margin-left:auto">Chạy lại QA Cấp 2 &amp; BrowserEnv</button>
    </div>
    ${typeof renderReadableQaSummary === 'function' ? renderReadableQaSummary(data.summary || '') : `<p style="margin:0 0 14px;font-size:13.5px;color:var(--ink-secondary)">${esc(data.summary || '')}</p>`}
    ${visNotes ? `<div class="card-surface" style="padding:10px 14px;margin-bottom:14px;font-size:13px"><strong>Đánh giá Visual &amp; UX (${visScore != null ? `${esc(visScore)}/10` : '—'}):</strong> ${esc(visNotes)}</div>` : ''}
    ${uatList.length ? `
      <div class="card-surface" style="padding:10px 14px;margin-bottom:14px">
        <strong style="display:block;font-size:12.5px;margin-bottom:6px">Phiếu Nghiệm Thu Con Người · Tầng T3 (${uatList.length} mục)</strong>
        ${uatList.map((u) => `<div style="font-size:12.5px;margin:4px 0"><span class="tag">${esc(u.tier || 'T3')}</span> <strong>${esc(u.fr_id || '')}</strong>: ${esc(u.check || '')}</div>`).join('')}
      </div>` : ''}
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
    ${vpRows.length ? `
      <div class="section-block">
        <h4>Ma trận Độ phân giải Web · 0-Token Responsive QA (${vpRows.length} viewports)</h4>
        <table class="clean-table">
          <thead><tr><th>Viewport</th><th>Kết quả</th><th>Tràn ngang</th><th>Cắt chữ / Nút nhỏ / Canvas mờ / Console</th></tr></thead>
          <tbody>${vpRows.map((v) => `
            <tr>
              <td><strong>${esc(v.label || v.name)}</strong> <span class="muted">(@${esc(v.dpr || 1)}x)</span></td>
              <td><span class="tag ${v.ok ? 'ok' : 'warn'}">${v.ok ? 'PASS' : 'Cần chỉnh'}</span></td>
              <td>${v.overflow_px > 4 ? `<span class="tag danger">+${esc(v.overflow_px)}px</span>` : '0px'}</td>
              <td class="muted">${v.clipped_count || 0} cắt chữ · ${v.tiny_tap_count || 0} nút nhỏ · ${v.blurry_canvas_count || 0} canvas mờ · ${v.console_error_count || 0} console</td>
            </tr>`).join('')}
          </tbody>
        </table>
      </div>` : ''}
    ${(br.interactions && Array.isArray(br.interactions.details) && br.interactions.details.length) ? `
      <div class="section-block">
        <h4>Luồng bấm thử tương tác đa màn hình (${br.interactions.flows_passed || 0}/${br.interactions.flows_run || br.interactions.details.length} đạt)</h4>
        <table class="clean-table">
          <thead><tr><th>Luồng thao tác</th><th>Loại</th><th>Kết quả</th><th>Chi tiết</th></tr></thead>
          <tbody>${br.interactions.details.map((it) => `
            <tr>
              <td><strong>${esc(it.name)}</strong></td>
              <td><span class="tag">${esc(it.type === 'scenario' ? 'Kịch bản E2E' : 'Auto-Explore')}</span></td>
              <td><span class="tag ${it.ok ? 'ok' : 'danger'}">${it.ok ? 'PASS' : 'FAIL'}</span></td>
              <td class="muted">${it.error ? esc(it.error) : (it.ui_changed ? 'UI chuyển trạng thái sạch (0 lỗi console)' : '0 lỗi runtime')}</td>
            </tr>`).join('')}
          </tbody>
        </table>
      </div>` : ''}
    ${brShots.length && projId ? `
      <div class="section-block">
        <h4>Ảnh chụp bằng chứng từ Playwright (${brShots.length})</h4>
        <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:12px">
          ${brShots.map((s) => `
            <a class="card-surface" href="/api/projects/${esc(projId)}/qa-evidence/${encodeURIComponent(s.filename)}" target="_blank" rel="noopener" style="padding:8px;text-decoration:none;color:inherit;display:block">
              <img src="/api/projects/${esc(projId)}/qa-evidence/${encodeURIComponent(s.filename)}" alt="${esc(s.route)}" style="width:100%;height:130px;object-fit:cover;border-radius:6px;border:1px solid var(--border)">
              <div style="margin-top:6px;display:flex;justify-content:space-between;font-size:11.5px">
                <code>${esc(s.route)}</code>
                <span class="tag ${(s.status === 'interact' || s.status === 'flow' || Number(s.status) < 400) ? 'ok' : 'danger'}">${esc(s.status)}</span>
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
        <pre class="code-view" style="max-height:280px">${esc(cleanSandboxLogs(adv.logs))}</pre>
      </div>` : ''}
    ${sb.logs ? `
      <div class="section-block">
        <h4>Kết quả chạy lệnh kiểm thử nền (${sb.ok ? 'PASS' : 'FAIL'} · ${esc(sb.duration_s ?? 0)}s)</h4>
        ${(data.commands || []).length ? `
          <details class="cmd-collapse">
            <summary>Xem lệnh đã chạy (${(data.commands || []).length} bước)</summary>
            <pre class="code-view" style="margin-top:6px;max-height:140px;white-space:pre-wrap;word-break:break-word">${esc((data.commands || []).join(' &&\n'))}</pre>
          </details>` : ''}
        <pre class="code-view" style="max-height:280px">${esc(cleanSandboxLogs(sb.logs))}</pre>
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
  const aqa = data.android_qa || null;
  const ghCfg = aiState?.github_ci || {};
  const ghReady = Boolean(ghCfg.configured);
  const managerUrl = (aiState?.manager_url || 'http://127.0.0.1:8060/').replace(/\/+$/, '') + '/#github-ci';
  const isFlutter = data.runtime_stack === 'flutter-mobile' || Boolean(apk.available) || Boolean(data.flutter_build) || Boolean(ci);
  const aqaShots = (aqa?.screenshots || []).map((rel) => rel.split('/').pop()).filter(Boolean);
  const aqaCardHtml = aqa ? `
    <div class="card-surface" style="padding:14px;margin-bottom:14px;border-left:3px solid ${aqa.passed ? 'var(--ok)' : 'var(--danger)'}">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px">
        <strong>🤖 Android Device QA (${esc(aqa.device_model || aqa.target || 'ADB')} · Android ${esc(aqa.android_version || '—')})</strong>
        <span class="tag ${aqa.passed ? 'ok' : 'err'}">${aqa.passed ? 'PASS · 0 Crash' : `FAIL · ${(aqa.crashes || []).length} Crash`}</span>
      </div>
      <p style="margin:0 0 8px;font-size:12.5px;color:var(--ink-secondary)">${esc(aqa.summary || '')}</p>
      <div style="display:flex;gap:10px;flex-wrap:wrap;font-size:11.5px;color:var(--ink-muted);margin-bottom:${aqaShots.length ? '10px' : '0'}">
        <span>Package: <code>${esc(aqa.package_name || '—')}</code></span>
        <span>ABIs: <code>${esc((aqa.device_abis || []).join(', ') || '—')}</code></span>
        <span>UI Nodes: <strong>${esc(aqa.ui_nodes_count ?? 0)}</strong></span>
        ${(aqa.tapped_actions || []).length ? `<span>Đã bấm: ${aqa.tapped_actions.map((t) => `<code>${esc(t.label)}</code>`).join(', ')}</span>` : ''}
      </div>
      ${aqaShots.length ? `
        <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:10px;margin-top:8px">
          ${aqaShots.map((fname) => `
            <a href="/api/projects/${esc(projId)}/qa-evidence/${encodeURIComponent(fname)}" target="_blank" rel="noopener" style="display:block;border:1px solid var(--border);border-radius:8px;overflow:hidden;text-decoration:none">
              <img src="/api/projects/${esc(projId)}/qa-evidence/${encodeURIComponent(fname)}?t=${Date.now()}" alt="${esc(fname)}" style="width:100%;height:auto;display:block">
              <div style="padding:4px 8px;font-size:11px;color:var(--ink-secondary);background:var(--surface-2)">${esc(fname)}</div>
            </a>
          `).join('')}
        </div>` : ''}
      ${(aqa.crashes || []).length ? `<pre class="code-view" style="margin-top:10px;max-height:180px;color:#fecaca">${esc(aqa.crashes.map((c) => `[${c.kind}] ${c.summary}\n${c.snippet}`).join('\n\n'))}</pre>` : ''}
      ${aqa.logcat_tail ? `<details style="margin-top:8px"><summary style="cursor:pointer;font-size:12px;color:var(--ink-secondary)">Xem logcat Android (${esc(aqa.duration_s)}s)</summary><pre class="code-view" style="margin-top:6px;max-height:200px">${esc(aqa.logcat_tail)}</pre></details>` : ''}
    </div>
  ` : '';
  const url = prev.url || '';
  const running = Boolean(prev.running);
  const apkTime = apk.built_at ? ` · ${fmtTime(apk.built_at)}` : '';
  const apkBadgeLabel = apk.source === 'github_ci'
    ? `GitHub CI · ${apk.build_mode === 'release' ? 'Release' : 'Debug'} APK · ${esc(apk.size_mb)} MB${apkTime}`
    : `Local APK · ${esc(apk.size_mb)} MB${apkTime}`;
  const apkQuery = apk.built_at ? `?t=${encodeURIComponent(apk.built_at)}` : '';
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
        ${apk.available ? `<a class="btn sm brand" href="/api/projects/${esc(projId)}/artifacts/apk/download${apkQuery}">⬇ Tải file Android (.apk · ${esc(apk.size_mb)} MB${apkTime})</a>` : ''}
        ${isFlutter ? (ghReady
          ? `<button class="btn sm primary" type="button" id="flutterCiApkBtn" title="Build Release APK ~20MB trên GitHub Actions (0% CPU máy bạn)">☁️ Build Release APK (GitHub CI)</button>`
          : `<a class="btn sm" href="${esc(managerUrl)}" target="_blank" rel="noopener" title="Nhập GitHub PAT 1 lần tại Manager để build APK trên cloud">☁️ Cài GitHub CI Build APK ↗</a>`
        ) : ''}
        ${isFlutter ? `<button class="btn sm" type="button" id="flutterRebuildApkBtn">📱 Build APK (Local)</button>` : ''}
        ${apk.available ? `<button class="btn sm" type="button" id="androidDeviceQaBtn" title="Cài APK lên Docker Android Emulator (hoặc điện thoại ADB Wi-Fi), bấm UI, chụp màn hình thật &amp; kiểm tra logcat">🤖 Chạy Android Device QA</button>` : ''}
        <button class="btn sm" type="button" id="previewStartBtn">Khởi động / Chạy lại</button>
        <button class="btn sm ghost-danger" type="button" id="previewStopBtn">Dừng container</button>
        <button class="btn sm ghost" type="button" id="previewRefreshBtn">Làm mới Logs</button>
        <a class="btn sm" href="/api/projects/${esc(projId)}/workspace/download" style="margin-left:auto">Tải mã nguồn (.zip)</a>
      </div>
      <pre class="code-view" id="previewLogsBox" style="margin-top:12px;max-height:220px">${esc(prev.logs || 'Đang tải trạng thái container…')}</pre>
      ${ci?.logs ? `<details style="margin-top:10px"><summary style="cursor:pointer;font-size:12px;color:var(--ink-secondary)">Xem log GitHub Actions CI (${ci.ok ? 'PASS' : 'FAIL'} · ${esc(ci.duration_s)}s)</summary><pre class="code-view" style="margin-top:6px;max-height:220px">${esc(ci.logs)}</pre></details>` : ''}
      ${data.flutter_build?.logs ? `<details style="margin-top:10px"><summary style="cursor:pointer;font-size:12px;color:var(--ink-secondary)">Xem log biên dịch Flutter Local (${data.flutter_build.ok ? 'PASS' : 'FAIL'} · ${esc(data.flutter_build.duration_s)}s)</summary><pre class="code-view" style="margin-top:6px;max-height:220px">${esc(data.flutter_build.logs)}</pre></details>` : ''}
    </div>
    ${aqaCardHtml}
    ${typeof renderReadableQaSummary === 'function' ? renderReadableQaSummary(data.summary || '') : `<p style="margin:0 0 14px;font-size:13.5px;color:var(--ink-secondary)">${esc(data.summary || '')}</p>`}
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
    else if (selectedArtifactKind === 'spec_analysis') body.innerHTML = renderSpecAnalysisView(real.data_json || {});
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
        viewer.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        try {
          const res = await api(`projects/${snapshot.project.id}/workspace/files?path=${encodeURIComponent(btn.dataset.viewFile)}`);
          viewer.textContent = res.content;
        } catch (err) { viewer.textContent = 'Lỗi đọc tệp: ' + err.message; }
      };
    });

    $$('[data-view-commit]').forEach((btn) => {
      btn.onclick = () => {
        if (!snapshot) return;
        openCommitDiffModal(snapshot.project.id, btn.dataset.viewCommit, btn.dataset.commitTask || '');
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
      $('#androidDeviceQaBtn')?.addEventListener('click', async () => {
        const btn = $('#androidDeviceQaBtn');
        if (btn) { btn.disabled = true; btn.textContent = '🤖 Đang cài APK & chạy ADB QA…'; }
        try {
          toast('🤖 Đang cài APK lên Android Emulator / ADB và chụp ảnh màn hình thật (~20–40s)…');
          const r = await api(`projects/${snapshot.project.id}/android-qa/run`, {
            method: 'POST',
            body: JSON.stringify({ max_taps: 2 }),
          });
          await loadProjectSnapshot(snapshot.project.id, false);
          renderArtifacts();
          toast(r.passed ? `✅ Android Device QA PASS (${r.screenshots?.length || 0} ảnh · 0 crash)!` : `⚠️ ${r.summary || 'Android Device QA chưa đạt'}`);
        } catch (err) { toast(err.message); }
        finally { if (btn) { btn.disabled = false; btn.textContent = '🤖 Chạy Android Device QA'; } }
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
$('#closeDiffDialog')?.addEventListener('click', () => $('#diffDialog')?.close());
$('#copyDiffBtn')?.addEventListener('click', async () => {
  const txt = $('#diffDialog')?.dataset?.rawDiff || '';
  if (!txt) return;
  try { await navigator.clipboard.writeText(txt); toast('Đã copy toàn bộ Git Diff'); }
  catch { toast('Không copy tự động được'); }
});

