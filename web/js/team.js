/**
 * Domain: Tab 5 — Live AI Team Management (Worker Sync, Test All, Dead-Model Guard, Role Assignment Save) & App Boot.
 * Defines: renderLiveSidebars, isRolesDirty, updateRolesSaveControls, renderAI, refreshAI, syncAndRefreshAI, testConnection
 * LoadedBy: web/index.html (6/6)
 */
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

const SEAT_DESC = {
  'Coding:lead': 'Tech Lead cứu hộ khi Dev gặp stagnation / review rủi ro (fallback về Coding nếu bỏ trống)',
  'Coding:dev_1': 'Dev chính thi công Task Worktree #1 (fallback về Coding)',
  'Coding:dev_2': 'Dev song song thi công Task Worktree #2 (fallback về Coding)',
  'Coding:reviewer': 'Peer Reviewer rà diff + AC + evidence (fallback về Coding)',
  'BA:challenger': 'Phản biện kiểm tra mâu thuẫn & AC chưa đo được (fallback về BA)',
  'Architect:auditor': 'Kiểm tra dependency ngữ nghĩa & bootstrap convention (fallback về Architect)',
  'QA:triage': 'Phân loại APP_FAIL / TEST_FAIL / ENV_FAIL tránh bug giả (fallback về QA)',
  'Deploy:reviewer': 'Chỉ kích hoạt chẩn đoán khi build/smoke FAIL (fallback về Deploy)',
};

function isRolesDirty() {
  if (!aiState || !draftRoleAssignments) return false;
  const allKeys = [...(aiState.roles || []), ...(aiState.seats || [])];
  return allKeys.some((r) => (draftRoleAssignments[r] || '') !== (aiState.assignments[r] || ''));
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

  const seats = Array.isArray(aiState.seats) ? aiState.seats : [];
  const renderRoleSelect = (roleKey, desc, isSeat = false) => {
    const selected = draftRoleAssignments[roleKey] || '';
    const c = aiState.connections.find((x) => x.id === selected);
    const deadAssigned = Boolean(c && c.status === 'error');
    const baseRole = roleKey.split(':')[0];
    const defaultOpt = isSeat ? `Mặc định dùng chung (${baseRole})` : 'Chưa gắn AI';
    return `
      <div class="role-assign-row">
        <div>
          <b>${esc(roleKey)}</b>
          <small>${esc(desc || '')}</small>
          ${deadAssigned ? `<div style="color:var(--danger);font-size:11.5px;margin-top:2px">⚠ Kết nối đang lỗi — hãy kiểm tra lại hoặc chọn model khác!</div>` : ''}
        </div>
        <select data-role="${esc(roleKey)}">
          <option value="">${esc(defaultOpt)}</option>
          ${aiState.connections.map((x) => {
            const isDead = x.status === 'error';
            const prefix = x.status === 'ok' ? '✓ ' : (isDead ? '✕ [LỖI] ' : '○ ');
            const label = `${prefix}${x.name} (${x.model || 'CLI default'})`;
            return `<option value="${x.id}" ${x.id === selected ? 'selected' : ''} ${isDead && x.id !== selected ? 'disabled' : ''}>${esc(label)}</option>`;
          }).join('')}
        </select>
        <div style="display:grid;place-items:center">${statusDot(c?.status || (isSeat ? 'ok' : ''))}</div>
      </div>`;
  };

  const seatAssignedCount = seats.filter((s) => draftRoleAssignments[s]).length;
  $('#roles').innerHTML =
    aiState.roles.map((role) => renderRoleSelect(role, ROLE_DESC[role] || '', false)).join('') +
    (seats.length
      ? `<details style="margin-top:16px;padding-top:12px;border-top:1px dashed var(--border)" ${seatAssignedCount ? 'open' : ''}>
           <summary style="cursor:pointer;font-weight:600;font-size:13px;color:var(--accent)">⚡ Phân vai đội hình nâng cao (Squad Seats · ${seatAssignedCount}/${seats.length} gắn riêng)</summary>
           <div class="muted" style="font-size:12px;margin:6px 0 10px">Gắn model mạnh riêng cho <code>Coding:lead</code> (cứu hộ) trong khi giữ model rẻ cho <code>Coding</code>. Bỏ trống sẽ tự fallback về vai trò gốc và ghi rõ trong telemetry.</div>
           ${seats.map((s) => renderRoleSelect(s, SEAT_DESC[s] || '', true)).join('')}
         </details>`
      : '');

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
  const allAssignKeys = [...(aiState.roles || []), ...(aiState.seats || [])];
  const deadRoles = allAssignKeys.filter((r) => {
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
