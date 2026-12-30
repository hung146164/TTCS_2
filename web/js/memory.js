/**
 * Domain: Company Memory (Organizational Lessons Learned) UI Tab & CRUD Controller.
 * Defines: loadCompanyLessons, renderCompanyLessons
 * LoadedBy: web/index.html
 */
let companyLessonsCache = [];
let memoryStackFilter = 'all';

async function loadCompanyLessons() {
  try {
    const rows = await api('company-lessons');
    companyLessonsCache = Array.isArray(rows) ? rows : [];
    const activeCount = companyLessonsCache.filter((r) => r.active !== false).length;
    const badge = $('#navMemoryCount');
    if (badge) badge.textContent = String(activeCount);
    if (activeTab === 'memory') renderCompanyLessons();
  } catch (err) {
    const box = $('#memoryList');
    if (box) box.innerHTML = `<div class="errorbox" style="display:block">Không tải được Bộ nhớ Công ty: ${esc(err.message)}</div>`;
  }
}

function renderCompanyLessons() {
  const box = $('#memoryList');
  if (!box) return;
  const filtered = companyLessonsCache.filter((item) => {
    if (memoryStackFilter === 'all') return true;
    return (item.stack || 'general') === memoryStackFilter;
  });

  const totalApplied = companyLessonsCache.reduce((s, r) => s + Number(r.times_applied || 0), 0);
  const meta = $('#memoryStatsMeta');
  if (meta) {
    meta.textContent = `${companyLessonsCache.filter((r) => r.active !== false).length} bài học đang bật · Đã tự động bơm ngữ cảnh ${totalApplied} lượt cho Architect & Coding`;
  }

  if (!filtered.length) {
    box.innerHTML = `<div class="card-surface"><p class="muted" style="margin:0">Chưa có bài học nào trong nhóm <b>${esc(memoryStackFilter)}</b>. Bấm <b>＋ Thêm bài học</b> để nạp kinh nghiệm thực chiến cho công ty AI.</p></div>`;
    return;
  }

  box.innerHTML = filtered.map((l) => {
    const sevCls = l.severity === 'critical' ? 'danger' : (l.severity === 'high' ? 'warn' : '');
    const mutedStyle = l.active === false ? 'opacity:0.55' : '';
    return `
      <article class="card-surface" style="${mutedStyle}">
        <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:12px;flex-wrap:wrap">
          <div style="min-width:0;flex:1">
            <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-bottom:6px">
              <span class="tag ${sevCls}">${esc((l.severity || 'high').toUpperCase())}</span>
              <span class="tag">${esc(l.stack || 'general')}</span>
              <span class="tag">${esc(l.category || 'general')}</span>
              <span class="tag ok" title="Số lần bài học này đã được tự động tiêm vào Architect/Coding">Đã áp dụng ${Number(l.times_applied || 0)}×</span>
              ${l.source_job_id && l.source_job_id !== 'seed' ? `<span class="tag">Nguồn: ${esc(l.source_job_id)}</span>` : ''}
            </div>
            <h4 style="margin:0 0 6px;font-size:14px">${esc(l.title)}</h4>
            <p style="margin:0 0 6px;font-size:13px;line-height:1.55"><strong>Quy tắc bắt buộc:</strong> ${esc(l.rule)}</p>
            ${l.symptom ? `<p class="muted" style="margin:0 0 3px;font-size:12px"><strong>Triệu chứng:</strong> ${esc(l.symptom)}</p>` : ''}
            ${l.root_cause ? `<p class="muted" style="margin:0;font-size:12px"><strong>Nguyên nhân gốc:</strong> ${esc(l.root_cause)}</p>` : ''}
          </div>
          <div style="display:flex;gap:6px;flex-shrink:0">
            <button class="btn sm ghost" type="button" data-lesson-toggle="${esc(l.id)}" data-active="${l.active === false ? '0' : '1'}">${l.active === false ? 'Bật lại' : 'Tạm tắt'}</button>
            <button class="btn sm ghost-danger" type="button" data-lesson-del="${esc(l.id)}">Xóa</button>
          </div>
        </div>
      </article>
    `;
  }).join('');

  box.querySelectorAll('[data-lesson-toggle]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const id = btn.dataset.lessonToggle;
      const nextActive = btn.dataset.active === '0';
      try {
        await api(`company-lessons/${id}`, { method: 'PATCH', body: JSON.stringify({ active: nextActive }) });
        toast(nextActive ? 'Đã bật bài học trong Bộ nhớ Công ty' : 'Đã tạm tắt bài học');
        await loadCompanyLessons();
      } catch (e) {
        toast('Lỗi: ' + e.message);
      }
    });
  });

  box.querySelectorAll('[data-lesson-del]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const id = btn.dataset.lessonDel;
      try {
        await api(`company-lessons/${id}`, { method: 'DELETE' });
        toast('Đã xóa bài học khỏi Bộ nhớ Công ty');
        await loadCompanyLessons();
      } catch (e) {
        toast('Lỗi: ' + e.message);
      }
    });
  });
}

$('#memoryStackFilter')?.addEventListener('change', (e) => {
  memoryStackFilter = e.target.value || 'all';
  renderCompanyLessons();
});

$('#reloadMemoryBtn')?.addEventListener('click', () => loadCompanyLessons());

$('#openAddLessonBtn')?.addEventListener('click', () => {
  $('#lessonForm')?.reset();
  $('#lessonDialog')?.showModal();
});

$('#cancelLessonBtn')?.addEventListener('click', () => $('#lessonDialog')?.close());

$('#lessonForm')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  try {
    await api('company-lessons', {
      method: 'POST',
      body: JSON.stringify({
        title: $('#lessonTitle').value.trim(),
        stack: $('#lessonStack').value,
        category: $('#lessonCategory').value,
        severity: $('#lessonSeverity').value,
        symptom: $('#lessonSymptom').value.trim(),
        root_cause: $('#lessonRootCause').value.trim(),
        rule: $('#lessonRule').value.trim(),
        source_project_id: activeProjectId || '',
      }),
    });
    $('#lessonDialog')?.close();
    toast('Đã lưu bài học mới vào Bộ nhớ Công ty');
    await loadCompanyLessons();
  } catch (err) {
    toast('Lỗi lưu bài học: ' + err.message);
  }
});

window.loadCompanyLessons = loadCompanyLessons;
loadCompanyLessons();
