/**
 * Domain: Tab 3 & 4 — Execution Jobs Board, Zero-Jitter Live Log Modal, Token Telemetry Panel & Domain Events Log.
 * Defines: getJobEvents, renderJobModalContent, openJobModal, fmtTokens, renderTelemetryPanel, renderBoard, renderEvents
 * LoadedBy: web/index.html (5/6)
 */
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
    const liveHtml = isRunning ? '<div id="jobDialogLiveTrace"></div>' : '';
    logsHost.innerHTML = `
      ${liveHtml}
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;gap:8px">
        <strong style="font-size:12.5px">Nhật ký tiến trình trực tiếp (${evs.length} bước)</strong>
        <div style="display:flex;align-items:center;gap:8px">
          ${showJumpBtn ? '<button type="button" class="btn sm" id="jobLogJumpBottomBtn" style="padding:2px 8px;font-size:11.5px">↓ Dòng mới nhất</button>' : ''}
          ${isRunning ? '<span class="muted">Tự động cập nhật trực tiếp…</span>' : ''}
        </div>
      </div>
      <div class="card-surface job-log-scroll" style="padding:0;max-height:360px;overflow-y:auto;overflow-anchor:none">${logsHtml}</div>
      ${job.last_error ? `<div class="error-detail" style="margin-top:8px"><strong>Lỗi gần nhất:</strong> ${esc(job.last_error)}</div>` : ''}
    `;
    logsHost.dataset.logSig = logSig;
    if (isRunning && typeof window.patchOpenJobModalLiveTrace === 'function') {
      window.patchOpenJobModalLiveTrace(window._lastFlightData);
    }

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
          <span>In ${esc(fmtTokens(t.input_tokens))} · Out ${esc(fmtTokens(t.output_tokens))}${t.thinking_tokens ? ' · Think ' + esc(fmtTokens(t.thinking_tokens)) : ''}${t.wasted_tokens ? ' · <b style="color:var(--warn)">Lãng phí ' + esc(fmtTokens(t.wasted_tokens)) + '</b>' : ''}</span>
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
                <td><code>${esc(fmtTokens(r.total_tokens))}</code> <span class="muted">(${esc(fmtTokens(r.input_tokens))} / ${esc(fmtTokens(r.output_tokens))}${r.thinking_tokens ? ' / ' + esc(fmtTokens(r.thinking_tokens)) : ''})</span>${r.wasted_tokens ? ` <span class="tag warn" title="Token từ các lần chạy lỗi/bị chặn">lãng phí ${esc(fmtTokens(r.wasted_tokens))}</span>` : ''}</td>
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

  const activeOrDoneJobTaskIds = new Set(
    jobs
      .filter((j) => ['pending', 'running', 'completed'].includes(j.status))
      .map((j) => j.task_id)
  );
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
          const hasCheckpoint = ['failed', 'blocked'].includes(j.status) && Boolean(m.checkpoint_sha);
          const canRetry = ['failed', 'blocked'].includes(j.status) && !activeOrDoneJobTaskIds.has(j.task_id);
          return `
          <div class="job-row">
            <code>${esc(j.task_id)}</code>
            <span class="muted">${esc(j.role)}</span>
            <div style="min-width:0">
              <strong style="display:block;font-weight:550">${esc(j.title)} ${hasCheckpoint ? '<span class="tag brand" title="Bấm Thử lại để tiếp tục từ mã nguồn đã viết (không làm lại từ đầu)">💾 Checkpoint sẵn sàng</span>' : ''}</strong>
              ${j.last_error ? `<div class="error-detail" style="margin-top:2px">${esc(j.last_error.slice(0, 180))}</div>` : ''}
            </div>
            <span class="muted hide-md">${esc(j.worker_name || '—')}${j.model_used ? ' · ' + esc(j.model_used) : ''}${esc(tok)}${esc(dur)}</span>
            <span class="status-indicator">${statusDot(j.status)}<span>${esc(j.status)}${j.status === 'running' ? ' · ' + elapsedSince(j.started_at) : ''}</span></span>
            <div style="display:flex;gap:4px;justify-content:flex-end">
              ${['pending', 'running'].includes(j.status) ? `<button class="btn sm ghost-danger" type="button" data-job-cancel="${esc(j.id)}">Hủy</button>` : ''}
              ${canRetry ? `<button class="btn sm" type="button" data-job-retry="${esc(j.id)}">${hasCheckpoint ? 'Chạy tiếp' : 'Thử lại'}</button>` : ''}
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
        ${items.map((j) => {
          const hasCheckpoint = ['failed', 'blocked'].includes(j.status) && Boolean((j.metrics_json || {}).checkpoint_sha);
          return `
          <article class="k-card" data-job-view="${esc(j.id)}">
            <div style="display:flex;justify-content:space-between;align-items:center">
              <code style="font-size:11.5px">${esc(j.task_id)}</code>
              <span class="muted">${esc(j.role)}</span>
            </div>
            <h4>${esc(j.title)}</h4>
            ${hasCheckpoint ? '<div style="margin:4px 0"><span class="tag brand">💾 Checkpoint sẵn sàng</span></div>' : ''}
            <div class="muted">${esc(j.worker_name || '—')} · Lần ${j.attempt}/${j.max_attempts}</div>
          </article>
        `;
        }).join('') || '<div class="muted" style="text-align:center;padding:24px 0">Trống</div>'}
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

function renderLiveConsoleMarkup(activeJobs) {
  const rowFn = typeof window.formatLiveTraceRow === 'function'
    ? window.formatLiveTraceRow
    : (it) => `<div class="rt-step"><span class="rt-step-text">${esc((it.verb || '') + ' ' + (it.target || it.text || ''))}</span></div>`;
  return activeJobs.map((aj) => {
    const lt = aj.live_trace || null;
    const items = Array.isArray(lt?.items) ? lt.items : [];
    const statusTxt = lt?.status || aj.current_step || (aj.status === 'running' ? 'Đang chạy & suy luận…' : 'Đang chờ hàng đợi…');
    const chars = Number(lt?.chars_received || 0);
    const charsTxt = chars > 0 ? (chars >= 1000 ? `${(chars / 1000).toFixed(1)}k ký tự` : `${chars} ký tự`) : '';
    const workerTxt = [aj.worker_name, aj.model_used].filter(Boolean).join(' · ');
    const isRun = aj.status === 'running';
    return `
      <div class="live-console-card" data-lc-job="${esc(aj.id)}">
        <div class="live-console-head">
          <div class="live-console-title">
            ${isRun ? '<span class="live-badge"><i class="live-badge-dot"></i>LIVE</span>' : '<span class="tag warn">Chờ lượt</span>'}
            ${isRun ? '<span class="rt-spinner" aria-hidden="true"></span>' : ''}
            <strong>${esc(aj.role)}</strong>
            <code>${esc(aj.task_id)}</code>
            ${workerTxt ? `<span class="muted">· ${esc(workerTxt)}</span>` : ''}
            ${charsTxt ? `<span class="rt-mini-pill">${esc(charsTxt)}</span>` : ''}
          </div>
          <div class="live-console-meta">
            <span class="rt-timer" ${isRun ? `data-elapsed-since="${esc(aj.started_at || '')}"` : ''}>${isRun ? elapsedSince(aj.started_at || '') : '—'}</span>
          </div>
        </div>
        <div class="live-console-stream" data-lc-scroll="${esc(aj.id)}">
          ${items.map((it) => rowFn(it)).join('')}
          ${isRun ? `<div class="rt-step rt-step-live-pulse"><span class="rt-dots" aria-hidden="true"><i></i><i></i><i></i></span><span class="rt-live-status">${esc(statusTxt)}</span></div>` : `<div class="muted" style="font-size:12px">Đang chờ đến lượt xử lý…</div>`}
        </div>
      </div>`;
  }).join('');
}

window.renderLiveActivityInEvents = function renderLiveActivityInEvents(flightData) {
  const host = $('#eventsLiveConsole');
  if (!host) return;
  const active = Array.isArray(flightData?.active_jobs) ? flightData.active_jobs : [];
  if (!active.length) {
    if (host.dataset.lcSig !== 'empty') {
      host.innerHTML = '';
      host.dataset.lcSig = 'empty';
    }
    return;
  }
  const sig = JSON.stringify(active.map((a) => [
    a.id,
    a.status,
    a.worker_name || '',
    a.current_step || '',
    a.live_trace?.status || '',
    a.live_trace?.chars_received || 0,
    a.live_trace?.updated_at || 0,
    (a.live_trace?.items || []).length,
  ]));
  if (host.dataset.lcSig === sig) return;
  const scrollState = new Map();
  host.querySelectorAll('[data-lc-scroll]').forEach((el) => {
    const atBottom = (el.scrollHeight - el.scrollTop - el.clientHeight) < 36;
    scrollState.set(el.dataset.lcScroll, { top: el.scrollTop, atBottom });
  });
  host.innerHTML = renderLiveConsoleMarkup(active);
  host.dataset.lcSig = sig;
  host.querySelectorAll('[data-lc-scroll]').forEach((el) => {
    const prev = scrollState.get(el.dataset.lcScroll);
    if (!prev || prev.atBottom) el.scrollTop = el.scrollHeight;
    else el.scrollTop = prev.top;
  });
};

window.patchOpenJobModalLiveTrace = function patchOpenJobModalLiveTrace(flightData) {
  if (!openJobModalId || !$('#jobDialog')?.open) return;
  const host = $('#jobDialogLiveTrace');
  if (!host) return;
  const active = Array.isArray(flightData?.active_jobs) ? flightData.active_jobs : [];
  const aj = active.find((a) => a.id === openJobModalId);
  if (!aj) {
    if (host.dataset.ltSig !== 'empty') {
      host.innerHTML = '';
      host.dataset.ltSig = 'empty';
    }
    return;
  }
  const sig = JSON.stringify([
    aj.id,
    aj.live_trace?.status || '',
    aj.live_trace?.chars_received || 0,
    aj.live_trace?.updated_at || 0,
    (aj.live_trace?.items || []).length,
  ]);
  if (host.dataset.ltSig === sig) return;
  const prevScroll = host.querySelector('[data-lc-scroll]');
  const atBottom = !prevScroll || (prevScroll.scrollHeight - prevScroll.scrollTop - prevScroll.clientHeight < 36);
  const prevTop = prevScroll ? prevScroll.scrollTop : 0;
  host.innerHTML = `<div style="margin-bottom:10px">${renderLiveConsoleMarkup([aj])}</div>`;
  host.dataset.ltSig = sig;
  const nextScroll = host.querySelector('[data-lc-scroll]');
  if (nextScroll) nextScroll.scrollTop = atBottom ? nextScroll.scrollHeight : prevTop;
};

/* ==================== TAB 4: DOMAIN EVENTS ==================== */
function renderEvents() {
  if (typeof window.renderLiveActivityInEvents === 'function') {
    window.renderLiveActivityInEvents(window._lastFlightData);
  }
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

