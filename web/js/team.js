/**
 * Domain: Tab 5 — Per-Role Drag-and-Drop Agent Pool, Active/Fallback Boundary, Worker Sync & App Boot.
 * Defines: renderLiveSidebars, isRolesDirty, updateRolesSaveControls, renderAI, refreshAI, syncAndRefreshAI, testConnection
 * LoadedBy: web/index.html (6/6)
 */
/* ==================== TAB 5: LIVE AI MANAGEMENT ==================== */
/* ==================== PROVIDER BRAND SVG HELPERS (100% OFFLINE) ==================== */
let activeRoleFilter = 'all';

function getProviderBrand(connOrProvider, modelHint = '') {
  const conn = typeof connOrProvider === 'object' && connOrProvider ? connOrProvider : null;
  let rawProv = String(conn ? (conn.cli_tool || conn.provider || '') : (connOrProvider || '')).toLowerCase();
  const model = String(conn ? (conn.model || modelHint || '') : modelHint).toLowerCase();
  if (conn && conn.provider === 'managed' && Array.isArray(liveWorkers)) {
    const w = liveWorkers.find((x) => x.id === conn.endpoint);
    if (w && w.provider) rawProv = String(w.provider).toLowerCase();
  }
  if (rawProv.includes('codex') || rawProv.includes('openai') || model.startsWith('gpt-') || model.startsWith('o1') || model.startsWith('o3') || model.startsWith('o4')) {
    return {
      key: 'openai',
      label: 'OpenAI',
      family: 'openai',
      svg: '<svg class="prov-svg" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3.2c2.2 0 4.1 1.2 5.1 3a5.7 5.7 0 0 1 3.7 7.1 5.7 5.7 0 0 1-4.8 7.5 5.7 5.7 0 0 1-7.8 0 5.7 5.7 0 0 1-4.8-7.5 5.7 5.7 0 0 1 3.7-7.1c1-1.8 2.9-3 5.1-3z"/><circle cx="12" cy="12" r="2.6"/></svg>',
    };
  }
  if (rawProv.includes('antigravity') || rawProv.includes('gemini') || rawProv.includes('google') || model.includes('gemini')) {
    return {
      key: 'google',
      label: 'Google',
      family: 'google',
      svg: '<svg class="prov-svg" viewBox="0 0 24 24" width="15" height="15" fill="currentColor" aria-hidden="true"><path d="M12 2.2c.4 4.8 4.4 8.8 9.2 9.8-4.8 1-8.8 5-9.2 9.8-.4-4.8-4.4-8.8-9.2-9.8 4.8-1 8.8-5 9.2-9.8z"/></svg>',
    };
  }
  if (rawProv.includes('claude') || rawProv.includes('anthropic') || model.includes('claude')) {
    return {
      key: 'anthropic',
      label: 'Anthropic',
      family: 'anthropic',
      svg: '<svg class="prov-svg" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M12 3v18M3 12h18M5.6 5.6l12.8 12.8M18.4 5.6L5.6 18.4"/></svg>',
    };
  }
  return {
    key: 'api',
    label: rawProv.includes('groq') ? 'Groq' : 'API',
    family: rawProv || 'api',
    svg: '<svg class="prov-svg" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13 2L4.5 13H11l-1 9L19.5 11H13l1-9z"/></svg>',
  };
}

function getWorkerQuotaValue(conn) {
  if (!conn || conn.provider !== 'managed' || !Array.isArray(liveWorkers)) return null;
  const w = liveWorkers.find((x) => x.id === conn.endpoint);
  if (!w) return null;
  const limits = w.account?.quota?.limits || [];
  const first = limits[0];
  if (!first) return null;
  const rem = typeof first.remaining_percent === 'number'
    ? first.remaining_percent
    : (typeof first.used_percent === 'number' ? 100 - first.used_percent : null);
  return rem === null ? null : Math.round(Math.max(0, Math.min(100, rem)));
}

function getWorkerQuotaShort(conn) {
  const val = getWorkerQuotaValue(conn);
  return val === null ? '' : ` · ${val}%`;
}

function renderLiveSidebars() {
  if (!aiState) return;
  const pools = aiState.role_pools || {};
  const assignedCount = aiState.roles.filter((r) => {
    const p = pools[r];
    return p ? (p.active || []).length > 0 : Boolean(aiState.assignments[r]);
  }).length;
  const okCount = aiState.roles.filter((r) => {
    const p = pools[r];
    const cid = p ? (p.active || [])[0] : aiState.assignments[r];
    return aiState.connections.find((c) => c.id === cid && c.status === 'ok');
  }).length;
  $('#teamSummary').textContent = `${assignedCount}/${aiState.roles.length} vai trò (${okCount} ✓)`;
  if (typeof renderOnboardingBanner === 'function') renderOnboardingBanner();
  $('#teamDot').className = 'dot ' + (okCount >= 2 ? 'ok' : assignedCount > 0 ? 'warn' : '');

  $('#liveRoleRoster').innerHTML = aiState.roles.map((role) => {
    const p = pools[role];
    const activeIds = p ? (p.active || []) : (aiState.assignments[role] ? [aiState.assignments[role]] : []);
    const fbCount = p ? (p.fallback || []).length : 0;
    const primaryConn = aiState.connections.find((c) => c.id === activeIds[0]);
    const extraTags = [];
    if (activeIds.length > 1) extraTags.push(`${activeIds.length} Dev`);
    if (fbCount > 0) extraTags.push(`+${fbCount} FB`);
    const summaryText = primaryConn
      ? `${primaryConn.name}${extraTags.length ? ` (${extraTags.join(' · ')})` : ''}`
      : 'Chưa gắn';
    return `
      <div class="roster-row">
        <div>
          <strong>${esc(role)}</strong>
          <small>${esc(summaryText)}</small>
        </div>
        ${statusDot(primaryConn?.status || '')}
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

/* ==================== PER-ROLE POOL STATE & DRAG-AND-DROP ==================== */
let draftRolePools = null;
let dragState = null;

function getRoleSpec(role) {
  const specs = aiState?.role_specs || {};
  if (specs[role]) return specs[role];
  const isCoding = role === 'Coding';
  return {
    role,
    title: role,
    description: ROLE_DESC[role] || '',
    min_active: 1,
    max_active: isCoding ? 3 : 1,
    default_active: 1,
    max_fallbacks: 5,
    max_total: isCoding ? 8 : 6,
    active_slot_labels: isCoding
      ? ['Dev #1 · UI / Game / Frontend', 'Dev #2 · Native / AI / Hardware', 'Dev #3 · Core / Backend / API']
      : [`Chạy chính (${role})`],
    specialists: [],
  };
}

function buildDraftPoolsFromState(state) {
  const out = {};
  const serverPools = state?.role_pools || {};
  const assignments = state?.assignments || {};
  for (const role of (state?.roles || [])) {
    const spec = getRoleSpec(role);
    const p = serverPools[role];
    let activeLimit = spec.default_active || 1;
    let active = [];
    let fallback = [];
    const specialists = {};
    if (p) {
      activeLimit = Math.max(spec.min_active, Math.min(spec.max_active, Number(p.active_limit || 1)));
      active = Array.isArray(p.active) ? [...p.active] : [];
      fallback = Array.isArray(p.fallback) ? [...p.fallback] : [];
      Object.assign(specialists, p.specialists || {});
    } else {
      const baseCid = assignments[role] || '';
      if (baseCid) active = [baseCid];
      for (const sp of (spec.specialists || [])) {
        specialists[sp.seat] = assignments[sp.seat] || '';
      }
    }
    if (active.length > activeLimit) activeLimit = Math.min(spec.max_active, active.length);
    const paddedActive = [...active];
    while (paddedActive.length < activeLimit) paddedActive.push('');
    out[role] = {
      active_limit: activeLimit,
      slots: [...paddedActive, ...fallback],
      specialists,
    };
  }
  return out;
}

function compileDraftRolePoolsPayload(pools) {
  const payload = {};
  for (const role of (aiState?.roles || [])) {
    const p = pools?.[role];
    if (!p) continue;
    const lim = p.active_limit;
    payload[role] = {
      active_limit: lim,
      active: p.slots.slice(0, lim).map((x) => (x || '').trim()).filter(Boolean),
      fallback: p.slots.slice(lim).map((x) => (x || '').trim()).filter(Boolean),
      specialists: Object.fromEntries(
        Object.entries(p.specialists || {}).map(([k, v]) => [k, (v || '').trim()])
      ),
    };
  }
  return payload;
}

function isRolesDirty() {
  if (!aiState || !draftRolePools) return false;
  const current = compileDraftRolePoolsPayload(draftRolePools);
  const baseline = compileDraftRolePoolsPayload(buildDraftPoolsFromState(aiState));
  return JSON.stringify(current) !== JSON.stringify(baseline);
}

function updateRolesSaveControls() {
  const dirty = isRolesDirty();
  const badge = $('#rolesDirtyBadge');
  const saveBtn = $('#saveRolesBtn');
  if (badge) {
    badge.hidden = !dirty;
    badge.className = 'tag warn';
  }
  if (saveBtn) {
    saveBtn.disabled = !dirty;
    saveBtn.className = dirty ? 'btn sm btn-brand-cta' : 'btn sm primary';
  }
  const stickyBar = $('#stickyRolesSaveBar');
  if (stickyBar) stickyBar.hidden = !dirty;
}

function autoAssignOptimalRoles() {
  if (!aiState || !draftRolePools) return;
  const healthy = (aiState.connections || []).filter((c) => c.status === 'ok');
  const pool = healthy.length ? healthy : (aiState.connections || []).filter((c) => c.status !== 'error');
  if (!pool.length) {
    toast('Chưa có kết nối AI nào khả dụng. Hãy tạo/đăng nhập Worker hoặc thêm API Key trước.');
    return;
  }
  const byFamily = new Map();
  for (const c of pool) {
    const fam = getProviderBrand(c).family;
    if (!byFamily.has(fam)) byFamily.set(fam, []);
    byFamily.get(fam).push(c);
  }
  const families = [...byFamily.keys()];
  const famA = byFamily.get(families[0]) || [];
  const famB = families.length > 1 ? byFamily.get(families[1]) : [];

  const pickWithFallback = (primaryPool, altPool, maxFb = 2) => {
    const ordered = [...primaryPool, ...altPool.filter((c) => !primaryPool.some((x) => x.id === c.id))];
    const main = ordered[0];
    const fbs = ordered.slice(1, 1 + maxFb).map((c) => c.id);
    return { main: main ? main.id : '', fbs };
  };

  for (const role of (aiState.roles || [])) {
    const spec = getRoleSpec(role);
    const target = draftRolePools[role];
    if (!target) continue;
    if (role === 'Coding') {
      const devCount = Math.min(spec.max_active || 3, Math.max(1, Math.min(2, pool.length)));
      const ordered = [...famA, ...famB, ...pool.filter((c) => !famA.includes(c) && !famB.includes(c))];
      const unique = [];
      for (const c of ordered) {
        if (!unique.some((u) => u.id === c.id)) unique.push(c);
      }
      target.active_limit = devCount;
      const actives = unique.slice(0, devCount).map((c) => c.id);
      const fallbacks = unique.slice(devCount, devCount + 2).map((c) => c.id);
      target.slots = [...actives, ...fallbacks];
    } else if (role === 'QA' || role === 'Architect') {
      // Cross-AI preference: pick a distinct model family from Coding primary when available
      const pref = famB.length ? famB : famA;
      const alt = famB.length ? famA : [];
      const res = pickWithFallback(pref, alt, 2);
      target.active_limit = 1;
      target.slots = [res.main, ...res.fbs];
    } else {
      const pref = role === 'PM' && famB.length ? famB : famA;
      const alt = role === 'PM' && famB.length ? famA : famB;
      const res = pickWithFallback(pref, alt, 2);
      target.active_limit = 1;
      target.slots = [res.main, ...res.fbs];
    }
  }
  clearRolesError();
  renderAI();
  toast(
    families.length >= 2
      ? `Đã tự động phân công tối ưu (${families.join(' ↔ ')} Cross-AI). Kiểm tra rồi bấm Lưu cấu hình.`
      : 'Đã tự động phân công đều các kết nối hiện có. Kiểm tra rồi bấm Lưu cấu hình.'
  );
}

function pickUnusedHealthyConnection(role) {
  const pool = draftRolePools?.[role];
  const used = new Set((pool?.slots || []).filter(Boolean));
  const okUnused = (aiState?.connections || []).find((c) => c.status === 'ok' && !used.has(c.id));
  if (okUnused) return okUnused.id;
  const anyHealthyUnused = (aiState?.connections || []).find((c) => c.status !== 'error' && !used.has(c.id));
  return anyHealthyUnused ? anyHealthyUnused.id : '';
}

function setRoleActiveLimit(role, newLimit) {
  const spec = getRoleSpec(role);
  const pool = draftRolePools?.[role];
  if (!pool) return;
  const clamped = Math.max(spec.min_active, Math.min(spec.max_active, Number(newLimit)));
  if (clamped === pool.active_limit) return;
  pool.active_limit = clamped;
  while (pool.slots.length < clamped) {
    pool.slots.push(pickUnusedHealthyConnection(role));
  }
  // Drop trailing empty placeholder slots that fell below the new boundary
  while (pool.slots.length > clamped && !pool.slots[pool.slots.length - 1]) {
    pool.slots.pop();
  }
  clearRolesError();
  renderAI();
}

function addRoleSlot(role) {
  const spec = getRoleSpec(role);
  const pool = draftRolePools?.[role];
  if (!pool) return;
  const currentFallbacks = Math.max(0, pool.slots.length - pool.active_limit);
  if (currentFallbacks >= (spec.max_fallbacks || 5)) {
    toast(`Vai trò ${role} chỉ hỗ trợ tối đa ${spec.max_fallbacks || 5} model dự phòng.`);
    return;
  }
  pool.slots.push(pickUnusedHealthyConnection(role));
  clearRolesError();
  renderAI();
}

function removeRoleSlot(role, index) {
  const spec = getRoleSpec(role);
  const pool = draftRolePools?.[role];
  if (!pool || index < 0 || index >= pool.slots.length) return;
  if (index >= pool.active_limit) {
    // Removing a fallback slot
    pool.slots.splice(index, 1);
  } else if (pool.slots.length > pool.active_limit) {
    // Removing an active slot while fallbacks exist -> promotes Fallback #1 across the boundary
    pool.slots.splice(index, 1);
  } else if (pool.active_limit > spec.min_active) {
    // Coding with >1 active slots and no fallbacks -> shrink active boundary by 1
    pool.slots.splice(index, 1);
    pool.active_limit = Math.max(spec.min_active, pool.active_limit - 1);
  } else {
    // Minimum 1 active slot -> clear selection
    pool.slots[index] = '';
  }
  clearRolesError();
  renderAI();
}

function reorderRoleSlot(role, fromIdx, toIdx) {
  const pool = draftRolePools?.[role];
  if (!pool || fromIdx === toIdx) return;
  if (fromIdx < 0 || fromIdx >= pool.slots.length) return;
  const clampedTo = Math.max(0, Math.min(pool.slots.length - 1, toIdx));
  const [moved] = pool.slots.splice(fromIdx, 1);
  pool.slots.splice(clampedTo, 0, moved);
  clearRolesError();
  renderAI();
}

function demoteActiveToEmptyFallback(role, fromIdx) {
  const spec = getRoleSpec(role);
  const pool = draftRolePools?.[role];
  if (!pool || fromIdx < 0 || fromIdx >= pool.active_limit) return;
  const hasFallbacks = pool.slots.length > pool.active_limit;
  if (hasFallbacks) {
    reorderRoleSlot(role, fromIdx, pool.active_limit);
    return;
  }
  const [moved] = pool.slots.splice(fromIdx, 1);
  if (pool.active_limit > spec.min_active) {
    pool.active_limit -= 1;
    pool.slots.splice(pool.active_limit, 0, moved);
  } else {
    // Keep min_active = 1 placeholder above boundary, move item below as Fallback #1
    pool.slots.unshift('');
    pool.slots.push(moved);
  }
  clearRolesError();
  renderAI();
}

function clearRolesError() {
  const errBox = $('#rolesSaveError');
  if (errBox) errBox.style.display = 'none';
}

function renderConnectionOptions(selectedId, emptyLabel) {
  const opts = [`<option value="">${esc(emptyLabel)}</option>`];
  for (const x of (aiState?.connections || [])) {
    const isDead = x.status === 'error';
    const prefix = x.status === 'ok' ? '✓ ' : (isDead ? '✕ [LỖI] ' : '○ ');
    const quotaHint = getWorkerQuotaShort(x);
    const label = `${prefix}${x.name} (${x.model || 'CLI default'}${quotaHint})`;
    opts.push(
      `<option value="${x.id}" ${x.id === selectedId ? 'selected' : ''} ${isDead && x.id !== selectedId ? 'disabled' : ''}>${esc(label)}</option>`
    );
  }
  return opts.join('');
}

function renderRoleSlotRow(role, idx, cid, pool, spec, dupSet) {
  const isFallback = idx >= pool.active_limit;
  const conn = (aiState?.connections || []).find((x) => x.id === cid);
  const isDead = Boolean(conn && conn.status === 'error');
  const isDup = Boolean(cid && dupSet.has(cid));
  const canMoveUp = idx > 0;
  const canMoveDown = idx < pool.slots.length - 1 || (!isFallback && pool.slots.length === pool.active_limit && Boolean(cid));
  const canRemove = isFallback || pool.slots.length > pool.active_limit || pool.active_limit > spec.min_active || Boolean(cid);

  let badgeMain = '';
  let badgeSub = '';
  if (!isFallback) {
    const label = (spec.active_slot_labels && spec.active_slot_labels[idx]) || `Chạy chính #${idx + 1}`;
    badgeMain = `⚡ #${idx + 1} · ${label.split('·')[0].trim()}`;
    badgeSub = label.includes('·') ? label.split('·').slice(1).join('·').trim() : 'Chạy chính';
  } else {
    const fbOrder = idx - pool.active_limit + 1;
    badgeMain = `🛡️ Dự phòng #${fbOrder}`;
    badgeSub = fbOrder === 1 ? 'Tự lên thay đầu tiên' : `Tự lên thay bậc #${fbOrder}`;
  }

  const rowClasses = [
    'role-slot-row',
    isFallback ? 'is-fallback' : 'is-active',
    isDead ? 'is-dead' : '',
  ].filter(Boolean).join(' ');

  const connBrand = conn ? getProviderBrand(conn) : null;
  const quotaVal = conn ? getWorkerQuotaValue(conn) : null;
  const quotaCls = quotaVal === null ? '' : (quotaVal <= 15 ? 'critical' : quotaVal <= 35 ? 'low' : 'ok');

  return `
    <div class="${rowClasses}" draggable="true" data-slot-row="1" data-role="${esc(role)}" data-index="${idx}">
      <div class="slot-drag-handle" title="Kéo thả để sắp xếp thứ tự hoặc kéo qua ranh giới" aria-label="Kéo thả">⋮⋮</div>
      <div class="slot-badge">
        <span class="slot-badge-main">${esc(badgeMain)}</span>
        <span class="slot-badge-sub">${esc(badgeSub)}</span>
      </div>
      <div class="slot-select-wrap">
        <div class="slot-select-line">
          ${connBrand ? `<span class="prov-badge prov-${esc(connBrand.key)}" title="${esc(connBrand.label)}">${connBrand.svg}</span>` : '<span class="prov-badge prov-empty" aria-hidden="true">○</span>'}
          <select data-pool-select="1" data-role="${esc(role)}" data-index="${idx}">
            ${renderConnectionOptions(cid, isFallback ? 'Chọn model dự phòng…' : 'Chưa gắn AI')}
          </select>
          ${quotaVal !== null ? `<span class="slot-quota-pill ${quotaCls}" title="Hạn mức còn lại">${quotaVal}%</span>` : ''}
        </div>
        ${isDead ? '<div class="slot-warn-note danger">⚠ Kết nối đang lỗi: hãy đổi model khác hoặc bấm Kiểm tra lại.</div>' : ''}
        ${!isDead && isDup ? '<div class="slot-warn-note">⚠ Trùng kết nối trong cùng vai trò: nên chọn model khác để chạy song song / dự phòng thực sự.</div>' : ''}
      </div>
      <div style="display:grid;place-items:center">${statusDot(conn?.status || '')}</div>
      <div class="slot-actions">
        <button class="slot-icon-btn" type="button" data-move-up="1" data-role="${esc(role)}" data-index="${idx}" title="Đẩy lên ưu tiên cao hơn" ${canMoveUp ? '' : 'disabled'}>↑</button>
        <button class="slot-icon-btn" type="button" data-move-down="1" data-role="${esc(role)}" data-index="${idx}" title="Hạ xuống ưu tiên thấp hơn / dự phòng" ${canMoveDown ? '' : 'disabled'}>↓</button>
        <button class="slot-icon-btn danger" type="button" data-remove-slot="1" data-role="${esc(role)}" data-index="${idx}" title="Gỡ slot này" ${canRemove ? '' : 'disabled'}>✕</button>
      </div>
    </div>`;
}

function renderRolePoolCard(role) {
  const spec = getRoleSpec(role);
  const pool = draftRolePools[role];
  const activeSlice = pool.slots.slice(0, pool.active_limit);
  const fallbackSlice = pool.slots.slice(pool.active_limit);
  const filledActive = activeSlice.filter(Boolean).length;
  const filledFallback = fallbackSlice.filter(Boolean).length;

  // Detect duplicate connections inside the same role pool
  const counts = {};
  for (const cid of pool.slots) {
    if (cid) counts[cid] = (counts[cid] || 0) + 1;
  }
  const dupSet = new Set(Object.keys(counts).filter((k) => counts[k] > 1));

  // Detect any dead assigned connection in this role card
  const allIds = [...pool.slots, ...Object.values(pool.specialists || {})].filter(Boolean);
  const hasDead = allIds.some((cid) => {
    const c = aiState.connections.find((x) => x.id === cid);
    return c && c.status === 'error';
  });

  const statusPillCls = hasDead ? 'active-err' : (filledActive >= spec.min_active ? 'active-ok' : 'active-warn');
  const limitLabel = spec.min_active === spec.max_active
    ? `Tối thiểu: ${spec.min_active} · Chạy tối đa: ${spec.max_active}`
    : `Tối thiểu: ${spec.min_active} · Chạy tối đa: ${spec.max_active} song song`;

  const canAddMore = fallbackSlice.length < (spec.max_fallbacks || 5);
  const boundaryBtns = spec.max_active > spec.min_active
    ? `<div class="boundary-seg" role="group" aria-label="Số model chạy song song">
         <span class="boundary-seg-label">Chạy song song:</span>
         ${Array.from({ length: spec.max_active - spec.min_active + 1 }, (_, k) => spec.min_active + k).map((n) => `
           <button type="button" class="${pool.active_limit === n ? 'active' : ''}" data-set-limit="${n}" data-role="${esc(role)}">${n} Dev</button>
         `).join('')}
       </div>`
    : '';

  const specialists = spec.specialists || [];
  const assignedSpecialistsCount = specialists.filter((sp) => (pool.specialists || {})[sp.seat]).length;
  const specialistsHtml = specialists.length
    ? `<details class="role-specialists-box" ${role === 'Coding' || assignedSpecialistsCount > 0 ? 'open' : ''}>
         <summary>⚙ Vai trò phụ chuyên biệt (${assignedSpecialistsCount}/${specialists.length} gắn riêng · tùy chọn)</summary>
         ${specialists.map((sp) => {
           const sel = (pool.specialists || {})[sp.seat] || '';
           const c = aiState.connections.find((x) => x.id === sel);
           const dead = Boolean(c && c.status === 'error');
           return `
             <div class="role-specialist-row">
               <div>
                 <b>${esc(sp.label)}</b>
                 <small>${esc(sp.desc)}</small>
                 ${dead ? '<div class="slot-warn-note danger">⚠ Kết nối đang lỗi!</div>' : ''}
               </div>
               <select data-specialist-select="1" data-role="${esc(role)}" data-seat="${esc(sp.seat)}">
                 ${renderConnectionOptions(sel, `Mặc định dùng chung (${role})`)}
               </select>
               <div style="display:grid;place-items:center">${statusDot(c?.status || 'ok')}</div>
             </div>`;
         }).join('')}
       </details>`
    : '';

  return `
    <div class="role-pool-card ${hasDead ? 'has-error' : ''}" data-role-card="${esc(role)}">
      <div class="role-pool-head">
        <div class="role-pool-title-wrap">
          <div class="role-pool-title-row">
            <span class="role-pool-code role-code-${esc(role.toLowerCase())}">${esc(role)}</span>
            <strong>${esc(spec.title || role)}</strong>
          </div>
          <p class="role-pool-desc">${esc(spec.description || ROLE_DESC[role] || '')}</p>
        </div>
        <div class="role-pool-badges">
          <span class="role-limit-pill">${esc(limitLabel)}</span>
          <span class="role-limit-pill ${statusPillCls}">Đang chạy: ${filledActive}/${pool.active_limit} · Dự phòng: ${filledFallback}</span>
        </div>
      </div>

      <div class="role-pool-body">
        <div class="role-zone-label">
          <span>⚡ Đang chạy chính (${filledActive}/${pool.active_limit})</span>
          <span class="muted" style="font-weight:400;text-transform:none;letter-spacing:0">Kéo thả ⋮⋮ để đổi thứ tự hoặc kéo qua ranh giới</span>
        </div>

        <div class="role-slot-zone" data-drop-zone="active" data-role="${esc(role)}">
          ${activeSlice.map((cid, i) => renderRoleSlotRow(role, i, cid, pool, spec, dupSet)).join('')}
        </div>

        <div class="role-boundary" data-boundary-bar="${esc(role)}">
          <div class="role-boundary-text">
            <span>━━ RANH GIỚI HOẠT ĐỘNG</span>
            <span class="fb-hint">Trên: Chạy chính (${pool.active_limit}) · Dưới: Dự phòng tự động khi lỗi / hết quota</span>
          </div>
          <div class="role-boundary-controls">
            ${boundaryBtns}
            <button class="btn sm" type="button" data-add-slot="1" data-role="${esc(role)}" ${canAddMore ? '' : 'disabled'}>＋ Thêm model dự phòng</button>
          </div>
        </div>

        <div class="role-slot-zone" data-drop-zone="fallback" data-role="${esc(role)}">
          ${fallbackSlice.length
            ? fallbackSlice.map((cid, k) => renderRoleSlotRow(role, pool.active_limit + k, cid, pool, spec, dupSet)).join('')
            : `<div class="fallback-empty-drop" data-empty-fallback="${esc(role)}">Chưa có model dự phòng — bấm <b>＋ Thêm model dự phòng</b> hoặc kéo thả model xuống dưới ranh giới này.</div>`}
        </div>

        ${specialistsHtml}
      </div>
    </div>`;
}

function wireRolePoolEvents() {
  $$('[data-pool-select]').forEach((sel) => {
    sel.onchange = () => {
      const role = sel.dataset.role;
      const idx = Number(sel.dataset.index);
      if (!draftRolePools?.[role]) return;
      draftRolePools[role].slots[idx] = sel.value;
      clearRolesError();
      renderAI();
    };
  });

  $$('[data-specialist-select]').forEach((sel) => {
    sel.onchange = () => {
      const role = sel.dataset.role;
      const seat = sel.dataset.seat;
      if (!draftRolePools?.[role]) return;
      draftRolePools[role].specialists[seat] = sel.value;
      clearRolesError();
      renderAI();
    };
  });

  $$('[data-set-limit]').forEach((btn) => {
    btn.onclick = () => setRoleActiveLimit(btn.dataset.role, Number(btn.dataset.setLimit));
  });

  $$('[data-add-slot]').forEach((btn) => {
    btn.onclick = () => addRoleSlot(btn.dataset.role);
  });

  $$('[data-remove-slot]').forEach((btn) => {
    btn.onclick = () => removeRoleSlot(btn.dataset.role, Number(btn.dataset.index));
  });

  $$('[data-move-up]').forEach((btn) => {
    btn.onclick = () => {
      const idx = Number(btn.dataset.index);
      if (idx > 0) reorderRoleSlot(btn.dataset.role, idx, idx - 1);
    };
  });

  $$('[data-move-down]').forEach((btn) => {
    btn.onclick = () => {
      const role = btn.dataset.role;
      const idx = Number(btn.dataset.index);
      const pool = draftRolePools?.[role];
      if (!pool) return;
      if (idx < pool.slots.length - 1) {
        reorderRoleSlot(role, idx, idx + 1);
      } else if (idx < pool.active_limit) {
        demoteActiveToEmptyFallback(role, idx);
      }
    };
  });

  // HTML5 Drag-and-Drop within each role card (including across Active <-> Fallback boundary)
  const clearDragVisuals = () => {
    $$('.role-slot-row').forEach((el) => el.classList.remove('dragging', 'drag-over-top', 'drag-over-bottom'));
    $$('.role-slot-zone').forEach((el) => el.classList.remove('drag-over-zone'));
  };

  $$('[data-slot-row]').forEach((row) => {
    row.addEventListener('dragstart', (ev) => {
      if (ev.target && ev.target.closest('select, button')) {
        ev.preventDefault();
        return;
      }
      dragState = { role: row.dataset.role, fromIndex: Number(row.dataset.index) };
      row.classList.add('dragging');
      if (ev.dataTransfer) {
        ev.dataTransfer.effectAllowed = 'move';
        ev.dataTransfer.setData('text/plain', `${dragState.role}:${dragState.fromIndex}`);
      }
    });

    row.addEventListener('dragend', () => {
      dragState = null;
      clearDragVisuals();
    });

    row.addEventListener('dragover', (ev) => {
      if (!dragState || dragState.role !== row.dataset.role) return;
      ev.preventDefault();
      if (ev.dataTransfer) ev.dataTransfer.dropEffect = 'move';
      const rect = row.getBoundingClientRect();
      const mid = rect.top + rect.height / 2;
      row.classList.toggle('drag-over-top', ev.clientY < mid);
      row.classList.toggle('drag-over-bottom', ev.clientY >= mid);
    });

    row.addEventListener('dragleave', () => {
      row.classList.remove('drag-over-top', 'drag-over-bottom');
    });

    row.addEventListener('drop', (ev) => {
      if (!dragState || dragState.role !== row.dataset.role) return;
      ev.preventDefault();
      ev.stopPropagation();
      const fromIdx = dragState.fromIndex;
      const targetIdx = Number(row.dataset.index);
      const rect = row.getBoundingClientRect();
      const after = ev.clientY >= rect.top + rect.height / 2;
      let toIdx = after ? targetIdx + 1 : targetIdx;
      if (fromIdx < toIdx) toIdx -= 1;
      const role = dragState.role;
      dragState = null;
      clearDragVisuals();
      reorderRoleSlot(role, fromIdx, toIdx);
    });
  });

  $$('[data-drop-zone]').forEach((zone) => {
    zone.addEventListener('dragover', (ev) => {
      if (!dragState || dragState.role !== zone.dataset.role) return;
      ev.preventDefault();
      if (ev.dataTransfer) ev.dataTransfer.dropEffect = 'move';
      zone.classList.add('drag-over-zone');
    });

    zone.addEventListener('dragleave', (ev) => {
      if (!zone.contains(ev.relatedTarget)) {
        zone.classList.remove('drag-over-zone');
      }
    });

    zone.addEventListener('drop', (ev) => {
      if (!dragState || dragState.role !== zone.dataset.role) return;
      ev.preventDefault();
      const { role, fromIndex } = dragState;
      const zoneKind = zone.dataset.dropZone;
      const pool = draftRolePools?.[role];
      dragState = null;
      clearDragVisuals();
      if (!pool) return;
      if (zoneKind === 'fallback') {
        if (fromIndex < pool.active_limit && pool.slots.length <= pool.active_limit) {
          demoteActiveToEmptyFallback(role, fromIndex);
        } else {
          reorderRoleSlot(role, fromIndex, pool.slots.length - 1);
        }
      } else if (zoneKind === 'active') {
        reorderRoleSlot(role, fromIndex, Math.min(pool.active_limit - 1, pool.slots.length - 1));
      }
    });
  });
}

function renderTeamHealthBanner() {
  const host = $('#teamHealthBanner');
  if (!host || !aiState || !draftRolePools) return;
  const roles = aiState.roles || [];
  const conns = aiState.connections || [];
  const okConns = conns.filter((c) => c.status === 'ok');
  const errConns = conns.filter((c) => c.status === 'error');
  const assignedRoles = roles.filter((r) => (draftRolePools[r]?.slots || []).slice(0, draftRolePools[r]?.active_limit || 1).some(Boolean));

  const famSet = new Set();
  const famLabels = new Map();
  for (const r of roles) {
    const firstCid = (draftRolePools[r]?.slots || [])[0];
    const c = conns.find((x) => x.id === firstCid);
    if (c) {
      const b = getProviderBrand(c);
      famSet.add(b.family);
      famLabels.set(b.family, b.label);
    }
  }
  const codingCid = (draftRolePools.Coding?.slots || [])[0];
  const qaCid = (draftRolePools.QA?.slots || [])[0];
  const codingConn = conns.find((x) => x.id === codingCid);
  const qaConn = conns.find((x) => x.id === qaCid);
  const crossPairOk = codingConn && qaConn && getProviderBrand(codingConn).family !== getProviderBrand(qaConn).family;
  const crossTxt = crossPairOk
    ? `✓ Phản biện khác họ: ${getProviderBrand(codingConn).label} ↔ ${getProviderBrand(qaConn).label}`
    : (famSet.size >= 2
      ? `● Đã có ${famSet.size} họ AI (${[...famLabels.values()].join(' · ')}): bấm Tự động phân công để ghép chéo Coding ↔ QA`
      : '⚠ Đang dùng 1 họ AI duy nhất (nên thêm họ AI khác để Cross-AI Review)');

  host.innerHTML = `
    <div class="team-health-grid">
      <div class="th-stat ${assignedRoles.length === roles.length ? 'is-ok' : 'is-warn'}">
        <span class="th-label">Vai trò đã gắn</span>
        <strong>${assignedRoles.length}/${roles.length}</strong>
        <small>${assignedRoles.length === roles.length ? 'Đủ đội hình 6 vai trò' : 'Còn vai trò chưa gắn AI'}</small>
      </div>
      <div class="th-stat ${errConns.length ? 'is-err' : (okConns.length ? 'is-ok' : 'is-warn')}">
        <span class="th-label">Kết nối sẵn sàng</span>
        <strong>${okConns.length}/${conns.length}</strong>
        <small>${errConns.length ? `${errConns.length} kết nối lỗi cần kiểm tra` : 'Tất cả kết nối ổn định'}</small>
      </div>
      <div class="th-cross ${crossPairOk ? 'is-ok' : (famSet.size >= 2 ? 'is-info' : 'is-warn')}">
        <div class="th-label">Phản biện chéo (Cross-AI)</div>
        <div class="th-cross-text">${esc(crossTxt)}</div>
      </div>
      <div class="th-actions">
        <button type="button" class="btn sm btn-preview-cta" id="autoAssignRolesBtn" ${conns.length ? '' : 'disabled'}>⚡ Tự động phân công</button>
      </div>
    </div>`;
  $('#autoAssignRolesBtn')?.addEventListener('click', autoAssignOptimalRoles);
}

function renderRoleFilterBar() {
  const host = $('#roleFilterBar');
  if (!host || !aiState || !draftRolePools) return;
  const roles = aiState.roles || [];
  if (activeRoleFilter !== 'all' && !roles.includes(activeRoleFilter)) activeRoleFilter = 'all';
  const chips = [
    `<button type="button" class="role-filter-chip ${activeRoleFilter === 'all' ? 'active' : ''}" data-role-filter="all">Tất cả (${roles.length})</button>`,
    ...roles.map((r) => {
      const p = draftRolePools[r];
      const hasActive = (p?.slots || []).slice(0, p?.active_limit || 1).some(Boolean);
      const hasErr = (p?.slots || []).some((cid) => aiState.connections.find((c) => c.id === cid && c.status === 'error'));
      const dot = hasErr ? 'danger' : (hasActive ? 'ok' : 'warn');
      return `<button type="button" class="role-filter-chip ${activeRoleFilter === r ? 'active' : ''}" data-role-filter="${esc(r)}"><span class="dot ${dot}"></span>${esc(r)}</button>`;
    }),
  ];
  host.innerHTML = chips.join('');
  host.querySelectorAll('[data-role-filter]').forEach((btn) => {
    btn.onclick = () => {
      activeRoleFilter = btn.dataset.roleFilter || 'all';
      renderAI();
    };
  });
}

function renderAI() {
  if (!aiState) return;
  if (!draftRolePools) {
    draftRolePools = buildDraftPoolsFromState(aiState);
  }
  $('#aiCount').textContent = aiState.connections.length;
  $('#connections').innerHTML = aiState.connections.map((c) => {
    const waiting = busyConnections.has(c.id);
    const provName = aiState.catalog.find((p) => p.id === c.provider)?.name || c.provider;
    const brand = getProviderBrand(c);
    const statusLabel = c.status === 'ok' ? 'Sẵn sàng' : (c.status === 'error' ? 'Lỗi / Chết' : 'Chưa kiểm tra');
    const statusCls = c.status === 'ok' ? 'ok' : (c.status === 'error' ? 'danger' : 'warn');
    const qVal = getWorkerQuotaValue(c);
    return `
      <div class="conn-row">
        <div class="prov-badge prov-${esc(brand.key)}" title="${esc(brand.label)}">${brand.svg}</div>
        <div class="conn-copy">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
            ${statusDot(waiting ? '' : c.status)}
            <strong>${esc(c.name)}</strong>
            <span class="tag ${statusCls}" style="font-size:11px">${esc(statusLabel)}</span>
            ${qVal !== null ? `<span class="slot-quota-pill ${qVal <= 15 ? 'critical' : qVal <= 35 ? 'low' : 'ok'}">${qVal}% quota</span>` : ''}
          </div>
          <small>${esc(brand.label)} · ${esc(provName)} · <code>${esc(c.model || 'CLI default')}</code></small>
          <small>${c.checked ? 'Kiểm tra: ' + new Date(c.checked * 1000).toLocaleString('vi-VN') : 'Chưa kiểm tra'} ${c.has_secret ? '· Key đã mã hóa' : ''}</small>
          ${c.status === 'error' ? `<details class="error-detail" open><summary>Chi tiết lỗi</summary>${esc(c.detail)}</details>` : ''}
        </div>
        <div style="display:flex;gap:6px">
          <button class="btn sm" data-test="${c.id}" ${waiting ? 'disabled' : ''}>${waiting ? 'Đang test…' : 'Kiểm tra'}</button>
          <button class="btn sm ghost-danger" data-delete="${c.id}" ${waiting ? 'disabled' : ''}>Gỡ</button>
        </div>
      </div>`;
  }).join('') || `<div class="empty-ai-guide">
    <strong>Chưa có kết nối AI nào</strong>
    <p>Mở <b>Worker Manager (:8060)</b> để tạo &amp; đăng nhập CLI Worker (Codex, Antigravity, Claude Code) hoặc dán API Key, sau đó bấm <b>↻ Tải lại kết nối</b>.</p>
    <a class="btn sm primary" href="${esc(aiState.manager_url || 'http://127.0.0.1:8060/')}" target="_blank" rel="noopener">Mở Worker Manager (:8060) ↗</a>
  </div>`;

  renderTeamHealthBanner();
  renderRoleFilterBar();

  const rolesToShow = activeRoleFilter === 'all' ? aiState.roles : aiState.roles.filter((r) => r === activeRoleFilter);
  $('#roles').innerHTML = `<div class="role-pool-list">${rolesToShow.map((r) => renderRolePoolCard(r)).join('')}</div>`;

  $$('[data-test]').forEach((b) => { b.onclick = () => testConnection(b.dataset.test); });
  $$('[data-delete]').forEach((b) => { b.onclick = () => openRemoveDialog(b.dataset.delete); });
  wireRolePoolEvents();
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
  if (activeTab === 'ai' && aiState && !dragState && !document.activeElement?.closest('#roles')) {
    renderAI();
  }
}

async function refreshAI(resetDraft = true) {
  aiState = await api('state');
  if (resetDraft) {
    draftRolePools = buildDraftPoolsFromState(aiState);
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
    draftRolePools = buildDraftPoolsFromState(aiState);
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
      draftRolePools = buildDraftPoolsFromState(aiState);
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
  if (!aiState || !draftRolePools) return;
  clearRolesError();
  const errBox = $('#rolesSaveError');
  const payloadPools = compileDraftRolePoolsPayload(draftRolePools);

  // Client-side guard against saving dead/error connections in any active, fallback, or specialist slot
  const deadRoles = [];
  for (const [role, cfg] of Object.entries(payloadPools)) {
    const allCids = [
      ...(cfg.active || []),
      ...(cfg.fallback || []),
      ...Object.values(cfg.specialists || {}),
    ].filter(Boolean);
    for (const cid of allCids) {
      const c = aiState.connections.find((x) => x.id === cid);
      if (c && c.status === 'error') {
        deadRoles.push(`${role} (${c.name})`);
      }
    }
  }
  if (deadRoles.length) {
    const msg = `Không thể lưu: đang gắn kết nối lỗi/ngưng hoạt động ở [${[...new Set(deadRoles)].join(', ')}]. Hãy đổi sang kết nối đang hoạt động hoặc gỡ slot lỗi.`;
    if (errBox) { errBox.textContent = msg; errBox.style.display = 'block'; }
    toast(msg);
    return;
  }

  const btn = $('#saveRolesBtn');
  if (btn) { btn.disabled = true; btn.textContent = 'Đang lưu…'; }
  try {
    await api('roles', {
      method: 'PUT',
      body: JSON.stringify({ role_pools: payloadPools }),
    });
    await refreshAI(true);
    toast('Đã lưu cấu hình đội ngũ AI & hàng đợi dự phòng (Fallback)');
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

$('#stickySaveRolesBtn')?.addEventListener('click', () => $('#saveRolesBtn')?.click());
$('#stickyRevertRolesBtn')?.addEventListener('click', () => {
  if (!aiState) return;
  draftRolePools = buildDraftPoolsFromState(aiState);
  clearRolesError();
  renderAI();
  toast('Đã hoàn tác thay đổi chưa lưu');
});

/* Live elapsed timer tick for active jobs (never resets or closes modals) */
setInterval(() => {
  $$('[data-elapsed-since]').forEach((el) => {
    const iso = el.dataset.elapsedSince;
    if (!iso) return;
    if (el.classList.contains('rt-timer')) {
      el.textContent = elapsedSince(iso);
      return;
    }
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
