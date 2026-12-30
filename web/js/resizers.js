/**
 * Domain: Interactive draggable pane resizers (VS Code / Antigravity style) with localStorage persistence & double-click reset.
 * LoadedBy: web/index.html
 */
(function () {
  const STORAGE_KEY = 'ai_orch_pane_sizes';

  const CONFIG = {
    sidebar: { cssVar: '--sidebar-w', def: 236, min: 168, max: 440, unit: 'px', mode: 'left', containerSel: '.app-shell', minOther: 420 },
    drawer: { cssVar: '--drawer-w', def: 310, min: 220, max: 720, unit: 'px', mode: 'right', containerSel: '.workspace-shell', minOther: 360 },
    'artifact-nav': { cssVar: '--artifact-nav-w', def: 260, min: 170, max: 520, unit: 'px', mode: 'left', containerSel: '.artifacts-split', minOther: 340 },
    'events-left': { cssVar: '--events-left-w', def: 52, min: 25, max: 75, unit: '%', mode: 'left-pct', containerSel: '.events-split', minOther: 220 },
    'code-tree': { cssVar: '--code-tree-w', def: 240, min: 150, max: 520, unit: 'px', mode: 'left', containerSel: '.code-tree-split', minOther: 260 },
  };

  function loadSizes() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      const parsed = raw ? JSON.parse(raw) : {};
      return parsed && typeof parsed === 'object' ? parsed : {};
    } catch (_) {
      return {};
    }
  }

  function saveSizes(map) {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(map));
    } catch (_) {
      // ignore storage quota / privacy mode errors
    }
  }

  function clamp(val, min, max) {
    return Math.max(min, Math.min(max, val));
  }

  function applySize(key, val) {
    const cfg = CONFIG[key];
    if (!cfg || !Number.isFinite(Number(val))) return;
    const clamped = clamp(Number(val), cfg.min, cfg.max);
    document.documentElement.style.setProperty(cfg.cssVar, `${clamped}${cfg.unit}`);
  }

  // Restore saved pane widths immediately on load
  const saved = loadSizes();
  for (const key of Object.keys(CONFIG)) {
    if (saved[key] != null) applySize(key, saved[key]);
  }

  let activeDrag = null;

  function computeValue(drag, clientX) {
    const { cfg, rect } = drag;
    if (!rect || rect.width <= 0) return cfg.def;
    if (cfg.mode === 'left-pct') {
      const pct = ((clientX - rect.left) / rect.width) * 100;
      return Math.round(clamp(pct, cfg.min, cfg.max) * 10) / 10;
    }
    const maxByParent = Math.max(cfg.min, rect.width - cfg.minOther);
    const effectiveMax = Math.min(cfg.max, maxByParent);
    const raw = cfg.mode === 'right' ? (rect.right - clientX) : (clientX - rect.left);
    return Math.round(clamp(raw, cfg.min, effectiveMax));
  }

  function finishDrag(e) {
    if (!activeDrag) return;
    const { handle, key, pointerId, lastVal } = activeDrag;
    try {
      if (handle && pointerId != null && handle.hasPointerCapture?.(pointerId)) {
        handle.releasePointerCapture(pointerId);
      }
    } catch (_) {}
    handle?.classList.remove('is-dragging');
    document.body.classList.remove('is-resizing-col');
    if (lastVal != null) {
      const map = loadSizes();
      map[key] = lastVal;
      saveSizes(map);
    }
    activeDrag = null;
    if (e) e.preventDefault?.();
  }

  document.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    const handle = e.target.closest?.('.pane-resizer[data-resize]');
    if (!handle) return;
    const key = handle.dataset.resize;
    const cfg = CONFIG[key];
    if (!cfg) return;
    const container = handle.closest(cfg.containerSel) || handle.parentElement;
    if (!container) return;
    e.preventDefault();
    const rect = container.getBoundingClientRect();
    activeDrag = { handle, key, cfg, rect, pointerId: e.pointerId, lastVal: null };
    try { handle.setPointerCapture(e.pointerId); } catch (_) {}
    handle.classList.add('is-dragging');
    document.body.classList.add('is-resizing-col');
  });

  document.addEventListener('pointermove', (e) => {
    if (!activeDrag) return;
    const nextVal = computeValue(activeDrag, e.clientX);
    activeDrag.lastVal = nextVal;
    applySize(activeDrag.key, nextVal);
  });

  document.addEventListener('pointerup', finishDrag);
  document.addEventListener('pointercancel', finishDrag);

  document.addEventListener('dblclick', (e) => {
    const handle = e.target.closest?.('.pane-resizer[data-resize]');
    if (!handle) return;
    const key = handle.dataset.resize;
    const cfg = CONFIG[key];
    if (!cfg) return;
    document.documentElement.style.setProperty(cfg.cssVar, `${cfg.def}${cfg.unit}`);
    const map = loadSizes();
    delete map[key];
    saveSizes(map);
    if (typeof window.toast === 'function') {
      window.toast('Đã đặt lại kích thước khung mặc định');
    }
  });
})();
