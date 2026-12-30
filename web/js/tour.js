/**
 * Domain: AWS-style Interactive Spotlight Guided Tour for AI Orchestrator (:8040).
 * Non-blocking 4-scrim cutout lets users follow along and click highlighted controls, or Skip/Next/Back.
 * Exports: window.startOrchestratorTour, window.stopOrchestratorTour
 */
(function () {
  const STORAGE_KEY = 'ai_orch_tour_v1_done';

  const TOUR_STEPS = [
    {
      selector: '.project-box',
      title: '1. Chọn hoặc tạo dự án',
      body: 'Chọn dự án hiện có trong danh sách hoặc bấm nút dấu cộng (+) để khởi tạo dự án mới. Nếu chưa có API Key, bạn vẫn có thể mở menu "⋯ Khác" để nạp Dự án Mẫu 5 giai đoạn.',
      tip: 'Mẹo: có thể chọn 4 mẫu công nghệ sẵn (Python FastAPI, React/Vite, Fullstack, Flutter Mobile).',
      tab: 'workspace',
    },
    {
      selector: '.nav-item[data-tab="ai"]',
      title: '2. Phân công Đội ngũ 6 vai trò AI',
      body: 'Vào tab này để gắn CLI Worker hoặc API Key vào 6 vai trò (PM, BA, Architect, Coding, QA, Deploy) cùng chuỗi dự phòng tự động. Có nút Tự động phân công 1 chạm ghép chéo Cross-AI.',
      tip: 'Mẹo: nên gắn 2 họ AI khác nhau để hệ thống tự phản biện chéo mã nguồn.',
      tab: 'workspace',
    },
    {
      selector: '#stageBar',
      title: '3. Thanh tiến độ 5 giai đoạn & 3 Cổng duyệt',
      body: 'Mỗi dự án đi lần lượt từ Khởi tạo, Nghiệp vụ, Kiến trúc, Thi công, Kiểm thử đến Bàn giao. Bạn kiểm soát chất lượng tại 3 cổng duyệt trước khi AI sang chặng tiếp theo.',
      tip: 'Mẹo: các bước đã xong tự động đánh dấu tích xanh.',
      tab: 'workspace',
    },
    {
      selector: '#pmForm',
      title: '4. Nhắn yêu cầu trực tiếp cho PM',
      body: 'Mô tả ý tưởng, yêu cầu tính năng mới hoặc báo lỗi ngay tại đây. Khi gửi, khung suy luận sẽ hiển thị trực tiếp tiến trình từng bước để bạn mở ra xem tệp đang đọc hoặc sửa.',
      tip: 'Nhấn Enter để gửi, Shift+Enter để xuống dòng.',
      tab: 'workspace',
    },
    {
      selector: '#flightTrackerBar',
      title: '5. Thanh theo dõi trực tiếp (Live Flight Tracker)',
      body: 'Hiển thị tức thì vai trò nào đang chạy, bước hiện tại, thời gian và danh sách tệp trong Git Worktree đang được chỉnh sửa. Bạn có thể bấm xem log chi tiết hoặc hủy ticket bất cứ lúc nào.',
      tip: 'Khi hệ thống rảnh, bạn vẫn có nút nhảy nhanh tới 17 Gate 0-token và Bộ nhớ Công ty.',
      tab: 'workspace',
    },
    {
      selector: '.context-drawer',
      title: '6. Ngữ cảnh, Evidence & Chính sách Sandbox',
      body: 'Xem mô tả dự án, nạp thêm tài liệu đầu vào (Evidence) và mở mục "Chính sách vận hành & Nâng cao" để đổi Stack hoặc bật "Cài gói mạng (install)".',
      tip: 'Khi bật Cho phép cài gói mạng, hệ thống tự tải gói ở Pha 1 rồi mới khóa mạng để kiểm thử.',
      tab: 'workspace',
    },
    {
      selector: '.view-header-right',
      title: '7. Xem thử trực tiếp & Chế độ tự chủ',
      body: 'Bấm "▶ Xem thử" để mở ứng dụng chạy trong Docker Preview, đổi chế độ tự chủ (Steer, Semi-Auto, Autonomous) hoặc mở "⋯ Khác" để xuất gói bàn giao ZIP.',
      tip: 'Bạn luôn có thể xem lại hướng dẫn này qua nút "? Hướng dẫn" ở góc dưới bên trái.',
      tab: 'workspace',
    },
  ];

  let active = false;
  let stepIdx = 0;
  let els = null;

  function ensureDom() {
    if (els) return els;
    const root = document.createElement('div');
    root.id = 'orchTourRoot';
    root.className = 'tour-root';
    root.hidden = true;
    root.innerHTML = `
      <div class="tour-scrim" data-scrim="top"></div>
      <div class="tour-scrim" data-scrim="right"></div>
      <div class="tour-scrim" data-scrim="bottom"></div>
      <div class="tour-scrim" data-scrim="left"></div>
      <div class="tour-ring" id="tourRing"></div>
      <div class="tour-popover" id="tourPopover" role="dialog" aria-modal="false" aria-labelledby="tourTitle">
        <div class="tour-pop-head">
          <span class="tour-step-badge" id="tourStepBadge">Bước 1/7</span>
          <button type="button" class="tour-close-btn" id="tourSkipTopBtn" title="Bỏ qua hướng dẫn (Esc)" aria-label="Bỏ qua">✕</button>
        </div>
        <div class="tour-progress-dots" id="tourDots"></div>
        <h4 class="tour-title" id="tourTitle"></h4>
        <p class="tour-body" id="tourBody"></p>
        <div class="tour-tip" id="tourTip" hidden></div>
        <div class="tour-pop-foot">
          <button type="button" class="btn sm ghost" id="tourSkipBtn">Bỏ qua</button>
          <div class="tour-nav-btns">
            <button type="button" class="btn sm" id="tourPrevBtn">← Trước</button>
            <button type="button" class="btn sm btn-brand-cta" id="tourNextBtn">Tiếp theo →</button>
          </div>
        </div>
      </div>`;
    document.body.appendChild(root);
    els = {
      root,
      top: root.querySelector('[data-scrim="top"]'),
      right: root.querySelector('[data-scrim="right"]'),
      bottom: root.querySelector('[data-scrim="bottom"]'),
      left: root.querySelector('[data-scrim="left"]'),
      ring: root.querySelector('#tourRing'),
      pop: root.querySelector('#tourPopover'),
      badge: root.querySelector('#tourStepBadge'),
      dots: root.querySelector('#tourDots'),
      title: root.querySelector('#tourTitle'),
      body: root.querySelector('#tourBody'),
      tip: root.querySelector('#tourTip'),
      skipBtn: root.querySelector('#tourSkipBtn'),
      skipTopBtn: root.querySelector('#tourSkipTopBtn'),
      prevBtn: root.querySelector('#tourPrevBtn'),
      nextBtn: root.querySelector('#tourNextBtn'),
    };
    els.skipBtn.onclick = () => stopTour(true);
    els.skipTopBtn.onclick = () => stopTour(true);
    els.prevBtn.onclick = () => { if (stepIdx > 0) goStep(stepIdx - 1); };
    els.nextBtn.onclick = () => {
      if (stepIdx < TOUR_STEPS.length - 1) goStep(stepIdx + 1);
      else stopTour(true);
    };
    return els;
  }

  function findVisibleTarget(selector) {
    const el = document.querySelector(selector);
    if (!el) return null;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return null;
    return el;
  }

  function positionSpotlight(target) {
    const ui = ensureDom();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const pad = 6;
    const r = target.getBoundingClientRect();
    const x1 = Math.max(0, r.left - pad);
    const y1 = Math.max(0, r.top - pad);
    const x2 = Math.min(vw, r.right + pad);
    const y2 = Math.min(vh, r.bottom + pad);

    ui.top.style.cssText = `top:0;left:0;width:${vw}px;height:${y1}px`;
    ui.left.style.cssText = `top:${y1}px;left:0;width:${x1}px;height:${Math.max(0, y2 - y1)}px`;
    ui.right.style.cssText = `top:${y1}px;left:${x2}px;width:${Math.max(0, vw - x2)}px;height:${Math.max(0, y2 - y1)}px`;
    ui.bottom.style.cssText = `top:${y2}px;left:0;width:${vw}px;height:${Math.max(0, vh - y2)}px`;
    ui.ring.style.cssText = `top:${y1}px;left:${x1}px;width:${Math.max(0, x2 - x1)}px;height:${Math.max(0, y2 - y1)}px`;

    // Position popover intelligently inside viewport
    const pop = ui.pop;
    pop.style.left = '12px';
    pop.style.top = '12px';
    const pr = pop.getBoundingClientRect();
    const gap = 14;
    let px = x1;
    let py = y2 + gap;

    if (py + pr.height <= vh - 12) {
      px = Math.min(Math.max(12, x1), vw - pr.width - 12);
    } else if (y1 - gap - pr.height >= 12) {
      py = y1 - gap - pr.height;
      px = Math.min(Math.max(12, x1), vw - pr.width - 12);
    } else if (x1 - gap - pr.width >= 12) {
      px = x1 - gap - pr.width;
      py = Math.min(Math.max(12, y1), vh - pr.height - 12);
    } else if (x2 + gap + pr.width <= vw - 12) {
      px = x2 + gap;
      py = Math.min(Math.max(12, y1), vh - pr.height - 12);
    } else {
      px = Math.max(12, (vw - pr.width) / 2);
      py = Math.max(12, (vh - pr.height) / 2);
    }

    pop.style.left = `${Math.round(px)}px`;
    pop.style.top = `${Math.round(py)}px`;
  }

  function renderCurrentStep() {
    if (!active) return;
    const step = TOUR_STEPS[stepIdx];
    const ui = ensureDom();
    if (step.tab && typeof activeTab !== 'undefined' && activeTab !== step.tab && typeof switchTab === 'function') {
      switchTab(step.tab);
    }
    const target = findVisibleTarget(step.selector);
    if (!target) {
      if (stepIdx < TOUR_STEPS.length - 1) {
        stepIdx++;
        renderCurrentStep();
        return;
      }
      stopTour(true);
      return;
    }

    try {
      target.scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'nearest' });
    } catch (_) {}

    ui.badge.textContent = `Bước ${stepIdx + 1}/${TOUR_STEPS.length}`;
    ui.dots.innerHTML = TOUR_STEPS.map((_, idx) => (
      `<span class="tour-dot ${idx === stepIdx ? 'active' : idx < stepIdx ? 'done' : ''}"></span>`
    )).join('');
    ui.title.textContent = step.title;
    ui.body.textContent = step.body;
    if (step.tip) {
      ui.tip.textContent = step.tip;
      ui.tip.hidden = false;
    } else {
      ui.tip.hidden = true;
    }
    ui.prevBtn.disabled = stepIdx === 0;
    ui.nextBtn.textContent = stepIdx === TOUR_STEPS.length - 1 ? 'Hoàn tất ✓' : 'Tiếp theo →';
    ui.root.hidden = false;
    positionSpotlight(target);
    // Re-position after any smooth scroll settles
    setTimeout(() => { if (active) positionSpotlight(target); }, 220);
  }

  function goStep(idx) {
    stepIdx = Math.max(0, Math.min(TOUR_STEPS.length - 1, idx));
    renderCurrentStep();
  }

  function onKeydown(e) {
    if (!active) return;
    if (e.target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName)) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      stopTour(true);
    } else if (e.key === 'ArrowRight') {
      e.preventDefault();
      if (stepIdx < TOUR_STEPS.length - 1) goStep(stepIdx + 1);
      else stopTour(true);
    } else if (e.key === 'ArrowLeft') {
      e.preventDefault();
      if (stepIdx > 0) goStep(stepIdx - 1);
    }
  }

  function onResizeOrScroll() {
    if (!active) return;
    const target = findVisibleTarget(TOUR_STEPS[stepIdx].selector);
    if (target) positionSpotlight(target);
  }

  function startTour(force = false) {
    if (!force && localStorage.getItem(STORAGE_KEY) === '1') return;
    if (document.querySelector('dialog[open]')) return;
    active = true;
    stepIdx = 0;
    window.addEventListener('keydown', onKeydown);
    window.addEventListener('resize', onResizeOrScroll);
    window.addEventListener('scroll', onResizeOrScroll, true);
    renderCurrentStep();
  }

  function stopTour(markDone = true) {
    active = false;
    if (els) els.root.hidden = true;
    if (markDone) {
      try { localStorage.setItem(STORAGE_KEY, '1'); } catch (_) {}
    }
    window.removeEventListener('keydown', onKeydown);
    window.removeEventListener('resize', onResizeOrScroll);
    window.removeEventListener('scroll', onResizeOrScroll, true);
  }

  window.startOrchestratorTour = startTour;
  window.stopOrchestratorTour = stopTour;

  document.addEventListener('click', (e) => {
    if (e.target.closest('#startGuidedTourBtn, #tourReplayMenuBtn')) {
      const menu = document.querySelector('#moreActionsMenu');
      if (menu) menu.hidden = true;
      startTour(true);
    }
  });

  // Auto-launch once on first visit (bypass with ?tour=0)
  const tourParam = (() => {
    try { return new URLSearchParams(window.location.search).get('tour'); } catch (_) { return ''; }
  })();
  if (tourParam !== '0' && localStorage.getItem(STORAGE_KEY) !== '1') {
    setTimeout(() => { startTour(false); }, 850);
  }
})();
