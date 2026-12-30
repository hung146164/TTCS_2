/**
 * Domain: Sticky Live Flight Tracker (non-black-box 5-step job stepper + live worktree files) & Primary Quick Actions.
 * Defines: refreshFlightTracker
 * LoadedBy: web/index.html (after chat.js)
 */
(function () {
  let _pollTimer = null;
  let _lastData = null;
  let _fetchingPid = '';
  let _pendingRefresh = false;

  function fmtDur(secs) {
    const s = Math.max(0, Number(secs || 0));
    if (s < 60) return `${s}s`;
    const m = Math.floor(s / 60);
    return `${m}m ${String(s % 60).padStart(2, '0')}s`;
  }

  function roleBadgeClass(role) {
    const r = String(role || '').toLowerCase();
    if (r === 'coding') return 'ft-role-coding';
    if (r === 'qa') return 'ft-role-qa';
    if (r === 'deploy') return 'ft-role-deploy';
    return 'ft-role-default';
  }

  function syncTopBarQuickActions(data) {
    const isFlutter = Boolean(data?.is_flutter);
    const hasApk = Boolean(data?.has_apk);
    const buildBtn = $('#quickBuildApkBtn');
    const dlLink = $('#quickDownloadApkLink');
    const previewBtn = $('#quickPreviewBtn');
    if (previewBtn) previewBtn.disabled = !snapshot;
    if (buildBtn) {
      buildBtn.hidden = !isFlutter;
      buildBtn.disabled = !snapshot || (data?.active_jobs || []).some((j) => j.role === 'Deploy');
    }
    if (dlLink) {
      dlLink.hidden = !hasApk;
      if (hasApk && data?.apk_download_url) {
        dlLink.href = data.apk_download_url;
        const sizeLabel = data.apk_size_mb ? ` (${data.apk_size_mb} MB)` : '';
        dlLink.title = `Tải file APK mới nhất${sizeLabel}`;
        dlLink.textContent = data.apk_size_mb ? `⬇ Tải APK (${data.apk_size_mb}MB)` : '⬇ Tải APK';
      }
    }
  }

  function shortModelLabel(model) {
    const m = String(model || '').trim();
    if (!m) return '';
    return m.length > 26 ? `${m.slice(0, 24)}…` : m;
  }

  function syncPmComposerHint(activeJobs) {
    const inp = $('#pmInput');
    if (!inp || inp.disabled) return;
    const pmRunning = (activeJobs || []).some((j) => j.role === 'PM' && j.status === 'running');
    if (pmRunning) {
      if (!inp.dataset.origPlaceholder) inp.dataset.origPlaceholder = inp.placeholder || '';
      inp.placeholder = 'PM đang xử lý tin trước: tin nhắn mới sẽ xếp hàng tự động sau khi xong…';
    } else if (inp.dataset.origPlaceholder) {
      inp.placeholder = inp.dataset.origPlaceholder;
    }
  }

  function renderFlightTracker(data) {
    const bar = $('#flightTrackerBar');
    if (!bar) return;
    syncTopBarQuickActions(data);

    const active = data?.active_jobs || [];
    syncPmComposerHint(active);
    if (!active.length) {
      const last = data?.last_completed;
      const lastHtml = last
        ? `<span class="ft-idle-dot ${last.status === 'completed' ? 'ok' : 'danger'}"></span>
           <span>Gần nhất: <code>${esc(last.task_id || '')}</code> (${esc(last.role || '')}): <strong>${last.status === 'completed' ? 'Hoàn tất' : 'Cần kiểm tra'}</strong></span>`
        : `<span class="ft-idle-dot ok"></span><span>Hệ thống sẵn sàng · Nhắn ngắn gọn cho PM để bắt đầu</span>`;
      bar.className = 'flight-tracker-bar is-idle';
      bar.innerHTML = `
        <div class="ft-idle-row">
          <div class="ft-idle-left">${lastHtml}</div>
          <div class="ft-idle-right">
            <button type="button" class="ft-pill-btn" data-ft-jump="executive" title="17 bộ lọc kiểm tra mã nguồn tự động 0 tốn token · bấm xem Tổng quan Công ty">17 Gate 0-token</button>
            <button type="button" class="ft-pill-btn" data-ft-jump="memory" title="Bộ nhớ kinh nghiệm công ty tự học sau mỗi dự án · bấm xem Bộ nhớ Công ty">Ratchet OS</button>
          </div>
        </div>`;
      bar.querySelectorAll('[data-ft-jump]').forEach((b) => {
        b.onclick = () => { if (typeof switchTab === 'function') switchTab(b.dataset.ftJump); };
      });
      return;
    }

    const sortedActive = [...active].sort((a, b) => (a.status === 'running' ? 0 : 1) - (b.status === 'running' ? 0 : 1));
    const primary = sortedActive[0];
    const extraJobs = sortedActive.slice(1, 4);
    const hiddenCount = Math.max(0, sortedActive.length - 4);
    const stepsHtml = (primary.steps || []).map((st, i) => `
      <div class="ft-step ft-step-${esc(st.state)}">
        <span class="ft-step-dot">${st.state === 'done' ? '✓' : (i + 1)}</span>
        <span class="ft-step-label">${esc(st.label)}</span>
      </div>`).join('<span class="ft-step-line" aria-hidden="true"></span>');

    const files = primary.modified_files || [];
    const visibleFiles = files.slice(0, 6);
    const filesHtml = files.length
      ? `<div class="ft-files-row">
           <span class="ft-files-title">Đang chạm (${files.length} file):</span>
           ${visibleFiles.map((f) => `<span class="ft-file-chip" title="${esc(f.path)}"><b>${esc(f.status)}</b> ${esc(f.name)}</span>`).join('')}
           ${files.length > 6 ? `<span class="ft-file-more">+${files.length - 6} file</span>` : ''}
         </div>`
      : '';

    const lt = primary.live_trace;
    const ltItems = Array.isArray(lt?.items) ? lt.items : [];
    const lastLt = ltItems.length ? ltItems[ltItems.length - 1] : null;
    const liveSummaryTxt = lastLt
      ? (lastLt.verb && lastLt.target ? `${lastLt.verb} ${lastLt.target}` : (lastLt.text || ''))
      : (lt?.status || '');
    const ev = primary.latest_event;
    const evHtml = liveSummaryTxt
      ? `<div class="ft-latest-line ft-latest-live"><span class="rt-dots" aria-hidden="true"><i></i><i></i><i></i></span> <span>${esc(liveSummaryTxt)}</span></div>`
      : (ev && ev.summary
          ? `<div class="ft-latest-line">↳ <code>${esc(fmtTime(ev.created_at))}</code> ${esc(ev.summary)}</div>`
          : '');

    const primaryWorkerMeta = [
      primary.worker_name ? esc(primary.worker_name) : '',
      primary.model_used ? `<code>${esc(shortModelLabel(primary.model_used))}</code>` : '',
    ].filter(Boolean).join(' · ');

    const parallelHtml = extraJobs.length
      ? `<div class="ft-parallel-list">
          ${extraJobs.map((job) => {
            const jFiles = job.modified_files || [];
            const jWorker = [job.worker_name, shortModelLabel(job.model_used)].filter(Boolean).join(' · ');
            const isRun = job.status === 'running';
            return `
              <div class="ft-slot-row ${isRun ? 'is-running' : 'is-pending'}">
                <div class="ft-slot-left">
                  <span class="${isRun ? 'ft-pulse ft-pulse-sm' : 'ft-idle-dot'}" aria-hidden="true"></span>
                  <span class="ft-role-badge ${roleBadgeClass(job.role)}">${esc(job.role)}</span>
                  <code class="ft-task-id">${esc(job.task_id)}</code>
                  <span class="ft-slot-step">${esc(job.current_step || (isRun ? 'Đang chạy' : 'Đang chờ'))}</span>
                  ${jWorker ? `<span class="ft-worker">· ${esc(jWorker)}</span>` : ''}
                  ${jFiles.length ? `<span class="ft-file-chip">${jFiles.length} file</span>` : ''}
                </div>
                <div class="ft-slot-right">
                  <span class="ft-timer ft-timer-sm">⏱ ${fmtDur(job.elapsed_seconds)}</span>
                  <button class="btn sm" type="button" data-ft-log="${esc(job.id)}">Log</button>
                  <button class="btn sm ghost-danger" type="button" data-ft-cancel="${esc(job.id)}">Hủy</button>
                </div>
              </div>`;
          }).join('')}
          ${hiddenCount > 0 ? `<div class="ft-slot-more">+${hiddenCount} ticket khác đang chờ trong hàng đợi</div>` : ''}
        </div>`
      : '';

    bar.className = 'flight-tracker-bar is-active';
    bar.innerHTML = `
      <div class="ft-active-head">
        <div class="ft-active-meta">
          <span class="ft-pulse" aria-hidden="true"></span>
          <span class="ft-role-badge ${roleBadgeClass(primary.role)}">${esc(primary.role)}</span>
          <code class="ft-task-id">${esc(primary.task_id)}</code>
          <strong class="ft-step-now">${esc(primary.current_step || 'Đang chạy')}</strong>
          ${primaryWorkerMeta ? `<span class="ft-worker">· ${primaryWorkerMeta}</span>` : ''}
          ${sortedActive.length > 1 ? `<span class="ft-more-jobs">⚡ ${sortedActive.length} luồng đang mở</span>` : ''}
        </div>
        <div class="ft-active-actions">
          <span class="ft-timer" data-elapsed-since="${esc(primary.started_at || '')}">⏱ ${fmtDur(primary.elapsed_seconds)}</span>
          <button class="btn sm" type="button" data-ft-log="${esc(primary.id)}">Xem log</button>
          <button class="btn sm ghost-danger" type="button" data-ft-cancel="${esc(primary.id)}">Hủy</button>
        </div>
      </div>
      <div class="ft-stepper" role="list">${stepsHtml}</div>
      ${filesHtml}
      ${evHtml}
      ${parallelHtml}`;

    bar.querySelectorAll('[data-ft-log]').forEach((btn) => {
      btn.onclick = () => {
        const job = (snapshot?.jobs || []).find((j) => j.id === btn.dataset.ftLog);
        if (job && typeof openJobModal === 'function') openJobModal(job);
      };
    });
    bar.querySelectorAll('[data-ft-cancel]').forEach((btn) => {
      btn.onclick = async () => {
        if (!snapshot) return;
        try {
          await api(`projects/${snapshot.project.id}/jobs/${btn.dataset.ftCancel}/cancel`, { method: 'POST' });
          await loadProjectSnapshot(snapshot.project.id, false);
          toast('Đã hủy ticket đang chạy');
        } catch (err) { toast(err.message); }
      };
    });
  }

  async function refreshFlightTracker() {
    const pid = snapshot?.project?.id;
    if (!pid) return;
    if (_fetchingPid) {
      if (_fetchingPid !== pid) _pendingRefresh = true;
      return;
    }
    _fetchingPid = pid;
    _pendingRefresh = false;
    try {
      const data = await api(`projects/${pid}/live-progress`);
      if (snapshot?.project?.id !== pid) {
        _pendingRefresh = true;
        return;
      }
      _lastData = data;
      window._lastFlightData = data;
      renderFlightTracker(data);
      if (typeof window.patchLiveReasoningInChat === 'function') window.patchLiveReasoningInChat(data);
      if (typeof window.renderLiveActivityInEvents === 'function') window.renderLiveActivityInEvents(data);
      if (typeof window.patchOpenJobModalLiveTrace === 'function') window.patchOpenJobModalLiveTrace(data);
      clearTimeout(_pollTimer);
      if ((data.active_jobs || []).length > 0) {
        _pollTimer = setTimeout(() => { refreshFlightTracker(); }, 1800);
      }
    } catch (_) {
      // Non-fatal: keep existing UI intact
    } finally {
      _fetchingPid = '';
      if (_pendingRefresh && snapshot?.project?.id) {
        _pendingRefresh = false;
        refreshFlightTracker();
      }
    }
  }

  window.refreshFlightTracker = refreshFlightTracker;

  // Wire highlighted Top Bar primary actions (Preview, Build APK, More dropdown)
  $('#quickPreviewBtn')?.addEventListener('click', async () => {
    if (!snapshot) return;
    const btn = $('#quickPreviewBtn');
    const prevText = btn.textContent;
    btn.disabled = true;
    btn.textContent = '⏳ Đang bật…';
    try {
      const res = await api(`projects/${snapshot.project.id}/preview/start`, { method: 'POST' });
      const url = res?.url || res?.preview_url || '';
      toast(url ? 'Đã mở bản xem thử trực tiếp!' : 'Đã khởi động bản xem thử!');
      if (url) window.open(url, '_blank', 'noopener');
    } catch (err) {
      toast('Không bật được Preview: ' + err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = prevText;
    }
  });

  $('#quickBuildApkBtn')?.addEventListener('click', async () => {
    if (!snapshot) return;
    const btn = $('#quickBuildApkBtn');
    btn.disabled = true;
    try {
      await api(`projects/${snapshot.project.id}/flutter/build-apk-ci`, {
        method: 'POST',
        body: JSON.stringify({}),
      });
      toast('☁️ Đã kích hoạt Build APK trên GitHub CI!');
      await loadProjectSnapshot(snapshot.project.id, false);
      refreshFlightTracker();
    } catch (err) {
      toast('Lỗi kích build APK: ' + err.message);
      btn.disabled = false;
    }
  });

  // Compact "⋯ Khác" menu toggle
  const moreBtn = $('#moreActionsBtn');
  const moreMenu = $('#moreActionsMenu');
  if (moreBtn && moreMenu) {
    moreBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      const open = !moreMenu.hidden;
      moreMenu.hidden = open;
      moreBtn.setAttribute('aria-expanded', String(!open));
    });
    document.addEventListener('click', () => {
      if (!moreMenu.hidden) {
        moreMenu.hidden = true;
        moreBtn.setAttribute('aria-expanded', 'false');
      }
    });
  }

  // ==================== DEMO PROJECT SEED (0-API-KEY) ====================
  async function seedAndOpenDemoProject(triggerBtn) {
    if (triggerBtn) triggerBtn.disabled = true;
    try {
      const res = await api('projects/seed-demo', { method: 'POST', body: JSON.stringify({}) });
      const proj = res?.project;
      if (typeof loadProjects === 'function') await loadProjects();
      if (proj?.id && typeof loadProjectSnapshot === 'function') {
        activeProjectId = proj.id;
        localStorage.setItem('ai_orch_active_project', proj.id);
        const sel = $('#projectSelect');
        if (sel) sel.value = proj.id;
        await loadProjectSnapshot(proj.id, true);
      }
      toast(res?.created ? '✨ Đã nạp Dự án Mẫu 5 giai đoạn (0 cần API Key)!' : '✨ Đã mở Dự án Mẫu 5 giai đoạn!');
    } catch (err) {
      toast('Không nạp được Dự án Mẫu: ' + err.message);
    } finally {
      if (triggerBtn) triggerBtn.disabled = false;
    }
  }
  window.seedAndOpenDemoProject = seedAndOpenDemoProject;

  $('#seedDemoBtn')?.addEventListener('click', () => {
    if (moreMenu) moreMenu.hidden = true;
    seedAndOpenDemoProject($('#seedDemoBtn'));
  });

  // ==================== DAY-0 3-STEP ONBOARDING CHECKLIST ====================
  function renderOnboardingBanner() {
    const el = $('#onboardingBanner');
    if (!el) return;
    if (sessionStorage.getItem('ai_orch_hide_onboarding') === '1') {
      el.hidden = true;
      return;
    }
    const conns = aiState?.connections || [];
    const roles = aiState?.roles || [];
    const assignments = aiState?.assignments || {};
    const assignedCount = roles.filter((r) => Boolean(assignments[r])).length;
    const hasConn = conns.length > 0;
    const rolesReady = roles.length > 0 && assignedCount >= roles.length;
    const hasProj = Array.isArray(projectList) && projectList.length > 0;

    // Auto-hide once system is completely configured and has at least 1 project
    if (hasConn && rolesReady && hasProj) {
      el.hidden = true;
      return;
    }

    const mgrUrl = aiState?.manager_url || 'http://127.0.0.1:8060/';
    el.hidden = false;
    el.innerHTML = `
      <div class="ob-head">
        <div>
          <strong>🚀 Hướng dẫn khởi động nhanh (3 bước)</strong>
          <span class="ob-sub">Hoàn tất để bắt đầu sản xuất phần mềm, hoặc xem ngay Dự án Mẫu không cần API Key.</span>
        </div>
        <div class="ob-head-actions">
          <button type="button" class="btn sm btn-preview-cta" id="obDemoBtn">✨ Nạp Dự án Mẫu (0 cần API)</button>
          <button type="button" class="btn sm ghost quiet-ctl" id="obDismissBtn" title="Ẩn hướng dẫn trong phiên này">✕</button>
        </div>
      </div>
      <div class="ob-steps">
        <div class="ob-step ${hasConn ? 'is-done' : ''}">
          <span class="ob-num">${hasConn ? '✓' : '1'}</span>
          <div class="ob-text">
            <b>Kết nối AI Worker hoặc API Key</b>
            <span>${hasConn ? `Đã có ${conns.length} kết nối` : 'Tạo/đăng nhập CLI Worker hoặc dán API Key'}</span>
          </div>
          <a class="btn sm" href="${esc(mgrUrl)}" target="_blank" rel="noopener">Mở Manager ↗</a>
        </div>
        <div class="ob-step ${rolesReady ? 'is-done' : ''}">
          <span class="ob-num">${rolesReady ? '✓' : '2'}</span>
          <div class="ob-text">
            <b>Phân công Đội ngũ 6 vai trò</b>
            <span>${assignedCount}/${roles.length || 6} vai trò đã gắn AI</span>
          </div>
          <button type="button" class="btn sm" id="obGoAiBtn">Gắn AI</button>
        </div>
        <div class="ob-step ${hasProj ? 'is-done' : ''}">
          <span class="ob-num">${hasProj ? '✓' : '3'}</span>
          <div class="ob-text">
            <b>Tạo dự án đầu tiên</b>
            <span>${hasProj ? `Đang có ${projectList.length} dự án` : 'Nhập 2–3 câu mô tả sản phẩm cho PM'}</span>
          </div>
          <button type="button" class="btn sm primary" id="obNewProjBtn">＋ Tạo dự án</button>
        </div>
      </div>`;

    $('#obDemoBtn')?.addEventListener('click', () => seedAndOpenDemoProject($('#obDemoBtn')));
    $('#obDismissBtn')?.addEventListener('click', () => {
      sessionStorage.setItem('ai_orch_hide_onboarding', '1');
      el.hidden = true;
    });
    $('#obGoAiBtn')?.addEventListener('click', () => { if (typeof switchTab === 'function') switchTab('ai'); });
    $('#obNewProjBtn')?.addEventListener('click', () => { $('#newProjectBtn')?.click(); });
  }
  window.renderOnboardingBanner = renderOnboardingBanner;

  // ==================== NEW PROJECT 1-CLICK PRESET CARDS ====================
  const presetGrid = $('#projectPresetGrid');
  if (presetGrid) {
    const stackSel = $('#newProjRuntimeStack');
    const typeSel = $('#newProjType');
    const setPresetActive = (stackVal) => {
      presetGrid.querySelectorAll('.preset-card').forEach((card) => {
        card.classList.toggle('active', card.dataset.presetStack === stackVal);
      });
    };
    presetGrid.querySelectorAll('.preset-card').forEach((card) => {
      card.addEventListener('click', () => {
        const st = card.dataset.presetStack;
        const tp = card.dataset.presetType;
        if (stackSel && st) stackSel.value = st;
        if (typeSel && tp) typeSel.value = tp;
        setPresetActive(st);
      });
    });
    stackSel?.addEventListener('change', () => setPresetActive(stackSel.value));
  }
})();
