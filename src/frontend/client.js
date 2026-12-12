/* ==========================================================================
   Rèn luyện — Student DRL Frontend Controller (`src/frontend/client.js`)
   Implements:
   - Tab 1 (`Tổng quan`): 5-segment SVG horseshoe gauge, rubric bars, goal tracker
   - Tab 2 (`Khám phá`): `SCH(U) + CRD(U) + RCM(U) (MMR)` feed, filters, pagination
   - Tab 3 (`Lịch sử & minh chứng`): 5-category accordions, lifecycle, dossier export
   - Modals: Event Detail (`POST/PATCH/DELETE subscriptions`), Evidence (`PDF/PNG/JPG`),
     Settings (`.ics` local schedule + `users.weights` + Email forwarding `EML(U)`)
   ========================================================================== */

const LOCAL_ICS_KEY = 'nole_drl_ics_text';
const LOCAL_ICS_NAME_KEY = 'nole_drl_ics_filename';
const DISCOVER_PAGE_SIZE = 6;

/* Client-side data cache (stale-while-revalidate, survives full page loads in this tab) */
const CACHE_DASH_KEY = 'nole_drl_cache_dashboard';
const CACHE_DISCOVER_KEY = 'nole_drl_cache_discover';
const DASH_FRESH_MS = 60 * 1000; // dashboard: refetch in background if older than 1 min
const DISCOVER_FRESH_MS = 5 * 60 * 1000; // discover feed: refetch if older than 5 min

function cacheRead(key) {
  try {
    const raw = sessionStorage.getItem(key);
    return raw ? JSON.parse(raw) : null;
  } catch (_) {
    return null;
  }
}

function cacheWrite(key, data) {
  try {
    sessionStorage.setItem(key, JSON.stringify({ at: Date.now(), data }));
  } catch (_) {
    /* quota exceeded or storage disabled: caching is best-effort */
  }
}

function clearClientCache() {
  try {
    sessionStorage.removeItem(CACHE_DASH_KEY);
    sessionStorage.removeItem(CACHE_DISCOVER_KEY);
  } catch (_) {}
}

function invalidateDiscoverCache() {
  state.discoverLoadedAt = 0;
  state.discoverLoadedIncludeEnded = null;
  try {
    sessionStorage.removeItem(CACHE_DISCOVER_KEY);
  } catch (_) {}
}

const state = {
  activeTab: 'overview',
  dashboard: null,
  allEvents: [],
  filteredEvents: [],
  discoverPage: 1,
  discoverSubTab: 'all',
  openOnly: false,
  onlineOnly: false,
  includeEnded: false,
  followingIncludeMissed: false,
  autoRelaxedOpenFilter: false,
  openAccordions: new Set([1, 2, 3, 4, 5]),
  activeDetailEventId: null,
  activeDetailImages: [],
  activeDetailImageIdx: 0,
  activeEvidenceEventId: null,
  settingsMode: 'profile',
  discoverLoadedAt: 0,
  discoverLoadedIncludeEnded: null,
  discoverLoadedSemester: null,
  discoverLoading: null,
  discoverLoadingIncludeEnded: null,
  discoverLoadingSemester: null,
  discoverRequestSeq: 0,
  discoverSemester: 'all',
  progressSemester: 'all',
  progressResult: null,
  semesters: ['HK1, 26-27', 'HK2, 25-26', 'HK1, 25-26'],
  pendingSubEventIds: new Set(),
  toastTimer: null,
};

/* --------------------------------------------------------------------------
   HTTP & Formatting Helpers
   -------------------------------------------------------------------------- */

async function apiJson(url, options = {}) {
  const res = await fetch(url, {
    credentials: 'same-origin',
    ...options,
    headers: {
      'Content-Type': 'application/json',
      'ngrok-skip-browser-warning': 'true',
      ...(options.headers || {}),
    },
  });
  if (res.status === 401) {
    clearClientCache();
    window.location.href = '/login';
    throw new Error('Phiên đăng nhập đã hết hạn.');
  }
  const raw = await res.text();
  let data = {};
  try {
    data = raw ? JSON.parse(raw) : {};
  } catch (_) {
    data = {};
  }
  if (!res.ok) {
    throw new Error(data.detail || data.message || `Lỗi máy chủ (${res.status})`);
  }
  return data;
}

function escapeHtml(val) {
  return String(val ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function showToast(message) {
  const el = document.getElementById('clientToast');
  if (!el) return;
  el.textContent = message;
  el.hidden = false;
  if (state.toastTimer) clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => {
    el.hidden = true;
  }, 3200);
}

function parseIsoDate(iso) {
  if (!iso || typeof iso !== 'string') return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

function pad2(n) {
  return String(n).padStart(2, '0');
}

function formatDateVN(iso) {
  const d = parseIsoDate(iso);
  if (!d) return '';
  return `${pad2(d.getDate())}/${pad2(d.getMonth() + 1)}/${d.getFullYear()}`;
}

function formatTimeVN(iso) {
  const d = parseIsoDate(iso);
  if (!d) return '';
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

function formatEventDateTimeShort(startIso, endIso) {
  const s = parseIsoDate(startIso);
  const e = parseIsoDate(endIso);
  if (!s && !e) return 'Thời gian linh hoạt';
  if (s && !e) {
    const t = formatTimeVN(startIso);
    return t !== '00:00' ? `${formatDateVN(startIso)} · ${t}` : formatDateVN(startIso);
  }
  if (!s && e) return `Đến ${formatDateVN(endIso)}`;

  const sameDay =
    s.getFullYear() === e.getFullYear() &&
    s.getMonth() === e.getMonth() &&
    s.getDate() === e.getDate();

  if (sameDay) {
    return `${formatDateVN(startIso)} · ${formatTimeVN(startIso)}–${formatTimeVN(endIso)}`;
  }
  return `${formatDateVN(startIso)} – ${formatDateVN(endIso)}`;
}

function formatDeadlineLabel(regEndIso, isOpen) {
  const d = parseIsoDate(regEndIso);
  if (!d) return isOpen ? 'Đang mở đăng ký' : 'Đã kết thúc';
  const hm = formatTimeVN(regEndIso);
  return `${hm !== '00:00' ? `${hm}, ` : ''}${formatDateVN(regEndIso)}`;
}

function formatBytes(bytes) {
  const n = Number(bytes || 0);
  if (!n || n <= 0) return 'Ghi chú';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1).replace('.', ',')} MB`;
}

function statusLabelVN(status) {
  switch (status) {
    case 'done':
      return 'Đã hoàn thành';
    case 'in_progress':
      return 'Đang diễn ra';
    case 'registered':
      return 'Đã đăng ký';
    case 'interested':
      return 'Quan tâm';
    case 'missed':
      return 'Đã bỏ lỡ';
    default:
      return 'Chưa đăng ký';
  }
}

function roleLabelVN(role) {
  switch (role) {
    case 'organizer':
    case 'host':
      return 'Ban tổ chức';
    case 'collaborator':
    case 'volunteer':
      return 'Cộng tác viên';
    default:
      return 'Người tham gia';
  }
}

function eventIconSvg(kind) {
  switch (kind) {
    case 'heart':
      return `<svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7Z"/></svg>`;
    case 'award':
      return `<svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="6"/><path d="M15.477 12.89 17 22l-5-3-5 3 1.523-9.11"/></svg>`;
    case 'leaf':
      return `<svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M11 20A7 7 0 0 1 9.8 6.1C15.5 5 17 4.48 19 2c1 2 2 4.18 2 8 0 5.5-4.78 10-10 10Z"/><path d="M2 21c0-3 1.85-5.36 5.08-6C9.5 14.52 12 13 13 12"/></svg>`;
    case 'users':
      return `<svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>`;
    case 'shield':
      return `<svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/></svg>`;
    default:
      return `<svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/><path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/></svg>`;
  }
}

/* --------------------------------------------------------------------------
   Navigation, Popovers & Modals
   -------------------------------------------------------------------------- */

const CLIENT_TAB_PATHS = {
  overview: '/client/dashboard',
  discover: '/client/feeds',
  following: '/client/following',
  history: '/client/progress',
  plan: '/client/plan',
  summary: '/client/summary',
};

function _resolveClientTabFromPath(pathname = window.location.pathname) {
  const path = String(pathname || '').replace(/\/+$/, '');
  if (path === '/client/feeds') return 'discover';
  if (path === '/client/following') return 'following';
  if (path === '/client/progress') return 'history';
  if (path === '/client/plan') return 'plan';
  if (path === '/client/summary') return 'summary';
  return 'overview';
}

function _applyActiveTabUi(tabName) {
  const isFollowingSub = tabName === 'following';
  const mainTab = isFollowingSub ? 'discover' : tabName;
  if (mainTab === 'discover') {
    state.discoverSubTab = isFollowingSub ? 'following' : 'all';
  }
  state.activeTab = mainTab;

  const tabs = ['overview', 'discover', 'history', 'plan', 'summary'];
  tabs.forEach((t) => {
    const view = document.getElementById(`tab-${t}`);
    if (view) view.classList.toggle('active', t === mainTab);
  });
  document.getElementById('navTabOverview')?.classList.toggle('active', mainTab === 'overview');
  document.getElementById('navTabDiscover')?.classList.toggle('active', mainTab === 'discover');
  document.getElementById('navTabHistory')?.classList.toggle('active', mainTab === 'history');
  document.getElementById('navTabPlan')?.classList.toggle('active', mainTab === 'plan');
  document.getElementById('navTabSummary')?.classList.toggle('active', mainTab === 'summary');

  const showFollowingSub = state.discoverSubTab === 'following';
  document.getElementById('discoverSubViewAll')?.classList.toggle('active', !showFollowingSub);
  document.getElementById('discoverSubViewFollowing')?.classList.toggle('active', showFollowingSub);
  // Shared filter sidebar: show only the groups relevant to the active sub-tab
  const folOnly = document.getElementById('followingOnlyFilters');
  const folSummary = document.getElementById('followingSummaryBlock');
  const discOnly = document.getElementById('discoverOnlyFilters');
  if (folOnly) folOnly.hidden = !showFollowingSub;
  if (folSummary) folSummary.hidden = !showFollowingSub;
  if (discOnly) discOnly.hidden = showFollowingSub;
  const subAllBtn = document.getElementById('discoverSubTabAll');
  const subFolBtn = document.getElementById('discoverSubTabFollowing');
  if (subAllBtn) {
    subAllBtn.classList.toggle('active', !showFollowingSub);
    subAllBtn.setAttribute('aria-selected', showFollowingSub ? 'false' : 'true');
  }
  if (subFolBtn) {
    subFolBtn.classList.toggle('active', showFollowingSub);
    subFolBtn.setAttribute('aria-selected', showFollowingSub ? 'true' : 'false');
  }
}

function switchDiscoverSubTab(subTab, opts = {}) {
  const targetTab = subTab === 'following' ? 'following' : 'discover';
  switchTab(targetTab, opts);
}

function switchTab(tabName, opts = {}) {
  const targetPath = CLIENT_TAB_PATHS[tabName] || '/client/dashboard';
  const currentPath = String(window.location.pathname || '').replace(/\/+$/, '');
  // In-page navigation: no reload, already-fetched state is reused.
  if (currentPath !== targetPath && !opts.fromPopstate) {
    window.history.pushState({ tab: tabName }, '', targetPath);
  }
  _applyActiveTabUi(tabName);
  closePopovers();
  if (tabName === 'discover') {
    ensureDiscoverLoaded(); // fetches only if never loaded or older than DISCOVER_FRESH_MS
  } else if (tabName === 'following') {
    renderFollowingTab();
  } else if (tabName === 'history') {
    renderHistoryTab();
  } else if (tabName === 'plan') {
    ensurePlanInit();
  } else if (tabName === 'summary') {
    ensureSummaryLoaded();
  }
  if (!opts.fromPopstate) window.scrollTo({ top: 0, behavior: 'smooth' });
}

window.addEventListener('popstate', () => {
  switchTab(_resolveClientTabFromPath(), { fromPopstate: true });
});

function closePopovers() {
  const np = document.getElementById('notifPopover');
  const ud = document.getElementById('userDropdown');
  if (np) np.hidden = true;
  if (ud) ud.hidden = true;
}

function toggleNotifPopover(ev) {
  ev.stopPropagation();
  if (petCompanion.suppressClickUntil && Date.now() < petCompanion.suppressClickUntil) {
    return;
  }
  const np = document.getElementById('notifPopover');
  const ud = document.getElementById('userDropdown');
  const bubble = document.getElementById('petSpeechBubble');
  if (ud) ud.hidden = true;
  if (np) {
    np.hidden = !np.hidden;
    if (bubble) bubble.hidden = !np.hidden || !bubble.textContent;
  }
}

function toggleUserDropdown(ev) {
  ev.stopPropagation();
  const np = document.getElementById('notifPopover');
  const ud = document.getElementById('userDropdown');
  if (np) np.hidden = true;
  if (ud) ud.hidden = !ud.hidden;
}

document.addEventListener('click', (ev) => {
  const navActions = document.querySelector('.nav-actions');
  const petWidget = document.getElementById('petWidget');
  const inNav = navActions && navActions.contains(ev.target);
  const inPet = petWidget && petWidget.contains(ev.target);
  if (!inNav && !inPet) {
    closePopovers();
  } else if (inNav && !inPet) {
    const np = document.getElementById('notifPopover');
    if (np) np.hidden = true;
  } else if (inPet && !inNav) {
    const ud = document.getElementById('userDropdown');
    if (ud) ud.hidden = true;
  }
});

document.addEventListener('keydown', (ev) => {
  if (ev.key === 'Escape') {
    closePopovers();
    ['detailModal', 'evidenceModal', 'settingsModal', 'summaryConfirmModal'].forEach(closeModal);
  }
});

function closeModal(modalId) {
  const el = document.getElementById(modalId);
  if (el) el.hidden = true;
}

function onBackdropClick(ev, modalId) {
  if (ev.target && ev.target.id === modalId) {
    closeModal(modalId);
  }
}

function syncSemesterDropdownOptions(semestersList) {
  if (!Array.isArray(semestersList) || !semestersList.length) return;
  state.semesters = semestersList.slice();
  ['discoverSemesterSelect', 'progressSemesterSelect', 'overviewSemesterSelect'].forEach((selId) => {
    const sel = document.getElementById(selId);
    if (!sel) return;
    const prevVal = sel.value || 'all';
    const opts = [
      `<option value="all">Tất cả học kỳ</option>`,
      ...state.semesters.map((s) => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`),
    ];
    sel.innerHTML = opts.join('');
    if (prevVal === 'all' || state.semesters.includes(prevVal)) {
      sel.value = prevVal;
    } else {
      sel.value = 'all';
    }
  });
  const sumSel = document.getElementById('summarySemesterSelect');
  if (sumSel && state.semesters.length) {
    const prevSum = sumSel.value;
    sumSel.innerHTML = state.semesters
      .map((s) => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`)
      .join('');
    sumSel.value = state.semesters.includes(prevSum) ? prevSum : state.semesters[0];
  }
}

function syncSemesterSelection(val) {
  const semVal = val || 'all';
  const progSel = document.getElementById('progressSemesterSelect');
  if (progSel) progSel.value = semVal;
  onProgressSemesterChange(semVal);
}

/* --------------------------------------------------------------------------
   SVG Horseshoe Gauge (`Tổng quan`)
   -------------------------------------------------------------------------- */

function polarToCartesian(cx, cy, r, angleDeg) {
  const rad = (angleDeg * Math.PI) / 180;
  return {
    x: cx + r * Math.cos(rad),
    y: cy + r * Math.sin(rad),
  };
}

function describeArc(cx, cy, r, startDeg, endDeg) {
  const span = Math.max(0.01, endDeg - startDeg);
  const start = polarToCartesian(cx, cy, r, startDeg);
  const end = polarToCartesian(cx, cy, r, startDeg + span);
  const largeArc = span > 180 ? 1 : 0;
  return `M ${start.x.toFixed(2)} ${start.y.toFixed(2)} A ${r} ${r} 0 ${largeArc} 1 ${end.x.toFixed(2)} ${end.y.toFixed(2)}`;
}

function renderHorseshoeGauge(categories) {
  const svg = document.getElementById('overviewGaugeSvg');
  if (!svg || !Array.isArray(categories) || categories.length === 0) return;

  const cx = 120;
  const cy = 108;
  const r = 84;
  const strokeW = 14;
  const startAngle = 138;
  const totalSweep = 264; // 138° -> 402° (42°), open at bottom like CT UI.png
  const gapDeg = 6.5;
  const usableSweep = totalSweep - gapDeg * (categories.length - 1);
  const sumMax = categories.reduce((acc, c) => acc + Math.max(1, Number(c.max_credit || 20)), 0);

  let cursor = startAngle;
  const parts = [];

  categories.forEach((cat) => {
    const maxC = Math.max(1, Number(cat.max_credit || 20));
    const achC = Math.min(maxC, Math.max(0, Number(cat.achieved || 0)));
    const segSpan = (maxC / sumMax) * usableSweep;
    const segStart = cursor;
    const segEnd = cursor + segSpan;
    const color = cat.color || '#146C54';

    // Tinted background segment track so all 5 rubric sections are clearly visible
    parts.push(
      `<path d="${describeArc(cx, cy, r, segStart, segEnd)}" fill="none" stroke="${color}" stroke-opacity="0.20" stroke-width="${strokeW}" stroke-linecap="round" />`
    );

    if (achC > 0) {
      const ratio = Math.min(1, achC / maxC);
      const fillSpan = Math.max(1.8, segSpan * ratio);
      parts.push(
        `<path d="${describeArc(cx, cy, r, segStart, segStart + fillSpan)}" fill="none" stroke="${color}" stroke-width="${strokeW}" stroke-linecap="round" />`
      );
    }

    cursor = segEnd + gapDeg;
  });

  svg.innerHTML = parts.join('');
}

/* --------------------------------------------------------------------------
   Render Dashboard (`Navbar`, `PRG`, `Tổng quan`, `Lịch sử & minh chứng`)
   -------------------------------------------------------------------------- */

function applyDashboardPayload(payload, fromCache = false) {
  if (!payload) return;
  state.dashboard = payload;
  if (!fromCache) cacheWrite(CACHE_DASH_KEY, payload);

  const { user, summary, notifications, prg_prompts: prgPrompts } = payload;

  // 1. Navbar Profile & Notifications
  if (user) {
    const uNameEl = document.getElementById('navUserName');
    const uMetaEl = document.getElementById('navUserMeta');
    if (uNameEl) uNameEl.textContent = user.username || user.user_id;
    if (uMetaEl) uMetaEl.textContent = `Sinh viên · ${user.cohort || 'K25'}`;

    // Sync weight preset dropdown from DB user weights `[Gain, Fit, Interest, Urgency]`
    const w = Array.isArray(user.weights) && user.weights.length === 4 ? user.weights : [0.4, 0.2, 0.25, 0.15];
    const presetSelect = document.getElementById('weightPresetSelect');
    if (presetSelect) {
      let bestKey = 'balanced';
      let bestDist = Infinity;
      Object.entries(WEIGHT_PRESETS).forEach(([key, vals]) => {
        const dist = vals.reduce((acc, v, i) => acc + Math.abs(v - Number(w[i] || 0)), 0);
        if (dist < bestDist) {
          bestDist = dist;
          bestKey = key;
        }
      });
      presetSelect.value = bestKey;
    }
  }

  if (payload.pet_state) {
    petCompanion.focusMode = Boolean(payload.pet_state.focus_mode);
    if (payload.pet_state.pos_x != null && payload.pet_state.pos_y != null) {
      petCompanion.posX = Number(payload.pet_state.pos_x);
      petCompanion.posY = Number(payload.pet_state.pos_y);
      applyPetPositionFromRatio(petCompanion.posX, petCompanion.posY);
    }
  }
  if (Array.isArray(payload.semesters) && payload.semesters.length) {
    syncSemesterDropdownOptions(payload.semesters);
  }
  renderNotifications(notifications);
  renderPrgPrompts(prgPrompts || []);
  renderOverviewTab(summary, payload.upcoming_3days || null);
  renderPetProgress(summary, payload.subscriptions || [], prgPrompts || []);
  updatePetCompanion(summary, notifications, prgPrompts || []);
  updateFollowingNavBadge();
  renderFollowingTab();
  if (state.progressSemester && state.progressSemester !== 'all') {
    onProgressSemesterChange(state.progressSemester);
  } else {
    state.progressResult = null;
    renderHistoryTab();
  }

  // Keep subscription badges on Discover cards in sync and hide user-completed (`done`) events
  if (state.allEvents.length > 0) {
    const subByEventId = new Map(
      (payload.subscriptions || []).map((s) => [
        Number(s.event_id),
        {
          status: s.status,
          role: s.role,
          credit: s.credit,
          evidence_count: s.evidence_count,
        },
      ])
    );
    state.allEvents = state.allEvents
      .map((ev) => ({
        ...ev,
        subscription: subByEventId.get(Number(ev.event_id)) || null,
      }))
      .filter((ev) => !isUserCompletedEvent(ev));
    if (
      !fromCache &&
      state.discoverLoadedIncludeEnded !== null &&
      (!state.discoverLoadedSemester || state.discoverLoadedSemester === 'all')
    ) {
      cacheWrite(CACHE_DISCOVER_KEY, {
        include_ended: Boolean(state.discoverLoadedIncludeEnded),
        events: state.allEvents,
      });
    }
    applyDiscoverFiltersAndRender(false);
  }
}

const PET_DEFAULT_FRAMES = {
  idle: ['frame_r0_c0.png', 'frame_r0_c1.png', 'frame_r0_c2.png', 'frame_r0_c3.png', 'frame_r0_c4.png'],
  urgent: [
    'frame_r0_c5.png',
    'frame_r0_c6.png',
    'frame_r0_c7.png',
    'frame_r1_c0.png',
    'frame_r1_c1.png',
    'frame_r1_c2.png',
    'frame_r1_c3.png',
  ],
  recommend: ['frame_r1_c4.png', 'frame_r1_c5.png', 'frame_r1_c6.png', 'frame_r1_c7.png'],
  celebrate: ['frame_r2_c0.png', 'frame_r2_c1.png', 'frame_r2_c2.png', 'frame_r2_c3.png'],
  conflict: [
    'frame_r2_c4.png',
    'frame_r2_c5.png',
    'frame_r2_c6.png',
    'frame_r2_c7.png',
    'frame_r3_c0.png',
    'frame_r3_c1.png',
    'frame_r3_c2.png',
    'frame_r3_c3.png',
  ],
  focus: ['frame_r3_c4.png', 'frame_r3_c5.png', 'frame_r3_c6.png', 'frame_r3_c7.png'],
};

const PET_MOOD_LABELS = {
  idle: 'Đang trực',
  urgent: 'Cần chú ý!',
  recommend: 'Có gợi ý hay',
  celebrate: 'Tuyệt vời!',
  conflict: 'Trùng lịch',
  focus: 'Chế độ tập trung',
};

const petCompanion = {
  framesByMood: { ...PET_DEFAULT_FRAMES },
  mood: 'idle',
  frameIdx: 0,
  focusMode: false,
  posX: null,
  posY: null,
  suppressClickUntil: 0,
  dragWired: false,
  filter: 'all',
  celebrateUntil: 0,
  lastNotifObj: { unread_count: 0, items: [] },
  timerId: null,
};

function _updatePetDockOrientation(leftPx, topPx, widthPx, heightPx) {
  const widget = document.getElementById('petWidget');
  if (!widget) return;
  const cx = leftPx + widthPx / 2;
  const cy = topPx + heightPx / 2;
  widget.setAttribute('data-dock-x', cx < window.innerWidth * 0.5 ? 'left' : 'right');
  widget.setAttribute('data-dock-y', cy < window.innerHeight * 0.52 ? 'top' : 'bottom');
}

function applyPetPositionFromRatio(ratioX, ratioY) {
  const widget = document.getElementById('petWidget');
  if (!widget || ratioX == null || ratioY == null) return;
  const rect = widget.getBoundingClientRect();
  const w = rect.width || 84;
  const h = rect.height || 84;
  const margin = 10;
  const maxX = Math.max(margin, window.innerWidth - w - margin);
  const maxY = Math.max(margin, window.innerHeight - h - margin);
  const spanX = Math.max(1, maxX - margin);
  const spanY = Math.max(1, maxY - margin);
  const left = Math.round(margin + Math.min(1, Math.max(0, ratioX)) * spanX);
  const top = Math.round(margin + Math.min(1, Math.max(0, ratioY)) * spanY);
  widget.style.left = `${left}px`;
  widget.style.top = `${top}px`;
  widget.style.right = 'auto';
  widget.style.bottom = 'auto';
  _updatePetDockOrientation(left, top, w, h);
}

function wirePetDragging() {
  if (petCompanion.dragWired) return;
  const widget = document.getElementById('petWidget');
  const btn = document.getElementById('notifBtn');
  if (!widget || !btn) return;
  petCompanion.dragWired = true;

  let activePointerId = null;
  let startClientX = 0;
  let startClientY = 0;
  let startLeft = 0;
  let startTop = 0;
  let moved = false;

  btn.addEventListener('pointerdown', (ev) => {
    if (ev.button !== undefined && ev.button !== 0) return;
    activePointerId = ev.pointerId;
    const rect = widget.getBoundingClientRect();
    startClientX = ev.clientX;
    startClientY = ev.clientY;
    startLeft = rect.left;
    startTop = rect.top;
    moved = false;
    try {
      btn.setPointerCapture(ev.pointerId);
    } catch (_) {}
  });

  btn.addEventListener('pointermove', (ev) => {
    if (activePointerId === null || ev.pointerId !== activePointerId) return;
    const dx = ev.clientX - startClientX;
    const dy = ev.clientY - startClientY;
    if (!moved && Math.hypot(dx, dy) < 6) return;

    moved = true;
    widget.classList.add('is-dragging');
    const rect = widget.getBoundingClientRect();
    const w = rect.width || 84;
    const h = rect.height || 84;
    const margin = 10;
    const maxX = Math.max(margin, window.innerWidth - w - margin);
    const maxY = Math.max(margin, window.innerHeight - h - margin);
    const nextLeft = Math.min(maxX, Math.max(margin, Math.round(startLeft + dx)));
    const nextTop = Math.min(maxY, Math.max(margin, Math.round(startTop + dy)));

    widget.style.left = `${nextLeft}px`;
    widget.style.top = `${nextTop}px`;
    widget.style.right = 'auto';
    widget.style.bottom = 'auto';
    _updatePetDockOrientation(nextLeft, nextTop, w, h);

    const spanX = Math.max(1, maxX - margin);
    const spanY = Math.max(1, maxY - margin);
    petCompanion.posX = Number(((nextLeft - margin) / spanX).toFixed(5));
    petCompanion.posY = Number(((nextTop - margin) / spanY).toFixed(5));
  });

  const finishDrag = (ev) => {
    if (activePointerId === null || ev.pointerId !== activePointerId) return;
    try {
      btn.releasePointerCapture(ev.pointerId);
    } catch (_) {}
    activePointerId = null;
    widget.classList.remove('is-dragging');

    if (moved) {
      petCompanion.suppressClickUntil = Date.now() + 260;
      apiJson('/api/client/pet/state', {
        method: 'POST',
        body: JSON.stringify({
          pos_x: petCompanion.posX,
          pos_y: petCompanion.posY,
          last_mood: petCompanion.mood,
        }),
      })
        .then((res) => {
          if (res?.pet_state && state.dashboard) {
            state.dashboard.pet_state = res.pet_state;
          }
        })
        .catch(() => {});
    }
  };

  btn.addEventListener('pointerup', finishDrag);
  btn.addEventListener('pointercancel', finishDrag);

  window.addEventListener('resize', () => {
    if (petCompanion.posX != null && petCompanion.posY != null) {
      applyPetPositionFromRatio(petCompanion.posX, petCompanion.posY);
    }
  });
}

function startPetAnimationLoop() {
  if (petCompanion.timerId) return;
  fetch('/assets/pet/states.json')
    .then((r) => (r.ok ? r.json() : null))
    .then((data) => {
      if (data && typeof data === 'object') {
        petCompanion.framesByMood = { ...PET_DEFAULT_FRAMES, ...data };
      }
    })
    .catch(() => {});

  petCompanion.timerId = window.setInterval(() => {
    const img = document.getElementById('petSpriteImg');
    if (!img) return;
    if (petCompanion.celebrateUntil && Date.now() > petCompanion.celebrateUntil) {
      petCompanion.celebrateUntil = 0;
      const dash = state.dashboard || {};
      updatePetCompanion(dash.summary, petCompanion.lastNotifObj, dash.prg_prompts || []);
    }
    const frames = petCompanion.framesByMood[petCompanion.mood] || PET_DEFAULT_FRAMES.idle;
    petCompanion.frameIdx = (petCompanion.frameIdx + 1) % frames.length;
    img.src = `/assets/pet/${frames[petCompanion.frameIdx]}`;
  }, 290);
}

function setPetMood(mood, bubbleText) {
  const nextMood = PET_DEFAULT_FRAMES[mood] ? mood : 'idle';
  if (petCompanion.mood !== nextMood) {
    petCompanion.mood = nextMood;
    petCompanion.frameIdx = 0;
  }
  const btn = document.getElementById('notifBtn');
  if (btn) btn.setAttribute('data-mood', nextMood);

  const moodLabel = document.getElementById('petMoodLabel');
  if (moodLabel) moodLabel.textContent = PET_MOOD_LABELS[nextMood] || 'Đang trực';

  const focusBtn = document.getElementById('petFocusBtn');
  if (focusBtn) {
    focusBtn.classList.toggle('active', petCompanion.focusMode);
    focusBtn.textContent = petCompanion.focusMode ? 'Đang tập trung' : 'Tập trung';
  }

  const statusDot = document.getElementById('petStatusDot');
  if (statusDot) statusDot.hidden = !petCompanion.focusMode;

  const bubble = document.getElementById('petSpeechBubble');
  const drawer = document.getElementById('notifPopover');
  if (bubble) {
    const drawerOpen = drawer && !drawer.hidden;
    if (bubbleText && !drawerOpen) {
      bubble.textContent = bubbleText;
      bubble.hidden = false;
    } else {
      bubble.hidden = true;
    }
  }
}

function updatePetCompanion(summary, notifObj, prgPrompts) {
  wirePetDragging();
  startPetAnimationLoop();
  const unread = Number(notifObj?.unread_count || 0);
  const items = notifObj?.items || [];
  const missingEv = Number(summary?.missing_evidence_count || 0);
  const ptsLeft = Number(summary?.points_to_target || 0);
  const hasConflict =
    items.some((n) => !n.is_read && /trùng lịch|xung đột|conflict/i.test(String(n.content || '') + ' ' + String(n.type || ''))) ||
    (Array.isArray(state.allEvents) &&
      state.allEvents.some((ev) => ev.subscription && (ev.schedule_conflict || ev.has_conflict)));
  const hasUrgent =
    (prgPrompts && prgPrompts.length > 0) ||
    items.some((n) => !n.is_read && /hạn|sắp|nhắc|nộp|minh chứng|bắt đầu/i.test(String(n.content || '') + ' ' + String(n.type || '')));

  if (petCompanion.celebrateUntil && Date.now() < petCompanion.celebrateUntil) {
    setPetMood('celebrate', 'Đã xử lý xong thông báo!');
    return;
  }
  if (petCompanion.focusMode) {
    setPetMood('focus', unread > 0 ? `Chế độ tập trung · ${unread} tin chờ` : '');
    return;
  }
  if (hasConflict) {
    setPetMood('conflict', 'Phát hiện sự kiện đang theo dõi bị trùng lịch học!');
    return;
  }
  if (hasUrgent || missingEv > 0) {
    const msg =
      missingEv > 0
        ? `Bạn còn ${missingEv} sự kiện cần bổ sung minh chứng!`
        : `Có ${unread || prgPrompts.length} nhắc nhở sự kiện sắp tới!`;
    setPetMood('urgent', msg);
    return;
  }
  if (unread > 0) {
    setPetMood('recommend', `Gấu Mèo có ${unread} thông báo mới cho bạn!`);
    return;
  }
  if (summary && ptsLeft === 0 && Number(summary.total_score || 0) >= 90) {
    setPetMood('celebrate', 'Bạn đã đạt mục tiêu ĐRL rồi!');
    return;
  }
  setPetMood('idle', ptsLeft > 0 ? `Còn thiếu ${ptsLeft}đ để đạt mục tiêu ĐRL` : '');
}

function renderPetProgress(summary, subscriptions, prgPrompts) {
  const label = document.getElementById('petProgressLabel');
  const rank = document.getElementById('petRankLabel');
  const fill = document.getElementById('petProgressFill');
  const chips = document.getElementById('petEventCounts');

  const total = Number(summary?.total_score || 0);
  const target = Number(summary?.target_score || 90);
  const pct = Math.min(100, Math.round((total / Math.max(1, target)) * 100));

  if (label) label.textContent = `Tiến độ ĐRL: ${total}/${target} điểm`;
  if (rank) rank.textContent = summary?.rank_label || 'Chưa xếp loại';
  if (fill) fill.style.width = `${pct}%`;

  if (chips) {
    const subs = Array.isArray(subscriptions) ? subscriptions : [];
    const activeCount = subs.filter((s) => s.status === 'in_progress' || s.status === 'registered').length;
    const missingEv = Number(summary?.missing_evidence_count || 0);
    const promptCount = Array.isArray(prgPrompts) ? prgPrompts.length : 0;

    const parts = [
      `<button type="button" class="pet-event-chip ok" onclick="switchTab('history'); closePopovers();">Đang theo dõi: ${activeCount}</button>`,
    ];
    if (missingEv > 0) {
      parts.push(
        `<button type="button" class="pet-event-chip warn" onclick="switchTab('history'); closePopovers();">Thiếu minh chứng: ${missingEv}</button>`
      );
    }
    if (promptCount > 0) {
      parts.push(
        `<button type="button" class="pet-event-chip warn" onclick="switchTab('overview'); closePopovers();">Cần xác nhận: ${promptCount}</button>`
      );
    }
    if (missingEv === 0 && promptCount === 0) {
      parts.push(
        `<button type="button" class="pet-event-chip" onclick="switchTab('discover'); closePopovers();">+ Khám phá sự kiện</button>`
      );
    }
    chips.innerHTML = parts.join('');
  }
}

function setPetNotifFilter(filterKey) {
  petCompanion.filter = filterKey || 'all';
  document.querySelectorAll('.pet-filter-btn').forEach((b) => {
    b.classList.toggle('active', b.getAttribute('data-pet-filter') === petCompanion.filter);
  });
  renderNotifications(petCompanion.lastNotifObj);
}

async function togglePetFocusMode() {
  petCompanion.focusMode = !petCompanion.focusMode;
  const dash = state.dashboard || {};
  updatePetCompanion(dash.summary, petCompanion.lastNotifObj, dash.prg_prompts || []);
  try {
    const res = await apiJson('/api/client/pet/state', {
      method: 'POST',
      body: JSON.stringify({
        focus_mode: petCompanion.focusMode,
        last_mood: petCompanion.mood,
      }),
    });
    if (res?.pet_state) {
      petCompanion.focusMode = Boolean(res.pet_state.focus_mode);
      if (state.dashboard) state.dashboard.pet_state = res.pet_state;
    }
    showToast(petCompanion.focusMode ? 'Đã bật Chế độ tập trung.' : 'Đã tắt Chế độ tập trung.');
  } catch (err) {
    petCompanion.focusMode = !petCompanion.focusMode;
    updatePetCompanion(dash.summary, petCompanion.lastNotifObj, dash.prg_prompts || []);
    showToast(err.message || 'Không lưu được trạng thái Gấu Mèo.');
  }
}

function renderNotifications(notifObj) {
  petCompanion.lastNotifObj = notifObj || { unread_count: 0, items: [] };
  const badge = document.getElementById('notifBadge');
  const body = document.getElementById('notifListBody');
  const unread = Number(notifObj?.unread_count || 0);
  const allItems = notifObj?.items || [];

  const isActionItem = (n) =>
    !n.is_read || /hạn|sắp|nhắc|nộp|minh chứng|bắt đầu|xác nhận/i.test(String(n.content || '') + ' ' + String(n.type || ''));

  const items = allItems.filter((n) => {
    if (petCompanion.filter === 'action') return isActionItem(n);
    if (petCompanion.filter === 'updates') return !isActionItem(n);
    return true;
  });

  if (badge) {
    badge.hidden = unread <= 0;
    badge.textContent = unread > 99 ? '99+' : String(unread);
  }
  if (!body) return;

  if (!items.length) {
    body.innerHTML = `<div class="empty-box" style="padding:20px 10px;">Chưa có thông báo nào trong mục này.</div>`;
    return;
  }

  body.innerHTML = items
    .map((n) => {
      const isUnread = !n.is_read;
      const nid = Number(n.notification_id);
      const eid = n.event_id != null ? Number(n.event_id) : null;
      return `
        <div class="notif-item ${isUnread ? 'unread' : ''}" style="cursor:pointer;" onclick="onClickNotification(${nid}, ${eid})">
          <div style="font-weight:${isUnread ? '700' : '500'}; color:var(--text);">${escapeHtml(n.content)}</div>
          <div class="notif-time">${escapeHtml(formatDateVN(n.created_at) || 'Gần đây')}</div>
        </div>
      `;
    })
    .join('');
}

async function onClickNotification(notificationId, eventId) {
  try {
    const res = await apiJson('/api/client/notifications/read', {
      method: 'POST',
      body: JSON.stringify({ notification_id: notificationId }),
    });
    renderNotifications(res);
    const dash = state.dashboard || {};
    updatePetCompanion(dash.summary, res, dash.prg_prompts || []);
  } catch (_) {}
  closePopovers();
  if (eventId) {
    openEventDetailModal(eventId);
  }
}

async function markAllNotificationsRead() {
  try {
    const res = await apiJson('/api/client/notifications/read', {
      method: 'POST',
      body: JSON.stringify({}),
    });
    renderNotifications(res);
    petCompanion.celebrateUntil = Date.now() + 3500;
    const dash = state.dashboard || {};
    updatePetCompanion(dash.summary, res, dash.prg_prompts || []);
    showToast('Đã đánh dấu đọc tất cả thông báo.');
  } catch (err) {
    showToast(err.message);
  }
}

function renderPrgPrompts(prompts) {
  const container = document.getElementById('prgPromptsContainer');
  if (!container) return;
  if (!prompts.length) {
    container.innerHTML = '';
    return;
  }

  // Show top PRG check-in prompt cleanly above active tab
  const p = prompts[0];
  const eid = Number(p.event_id);
  if (p.prompt_type === 'confirm_registration') {
    container.innerHTML = `
      <div class="prg-banner">
        <div class="prg-banner-text">
          <strong>Kiểm tra đăng ký:</strong> ${escapeHtml(p.message)}
        </div>
        <div class="prg-banner-actions">
          <button type="button" class="btn btn-primary btn-sm" onclick="updateSubscriptionLifecycle(${eid}, 'registered')">Đã đăng ký</button>
          <button type="button" class="btn btn-outline btn-sm" onclick="removeSubscription(${eid})">Chưa đăng ký (Xóa)</button>
        </div>
      </div>
    `;
  } else {
    container.innerHTML = `
      <div class="prg-banner">
        <div class="prg-banner-text">
          <strong>Xác nhận hoàn thành:</strong> ${escapeHtml(p.message)}
        </div>
        <div class="prg-banner-actions">
          <select id="prgRoleSelect_${eid}" class="filter-select" style="width:auto; padding:5px 28px 5px 10px; background-color:#fff;">
            <option value="participant" ${p.current_role === 'participant' ? 'selected' : ''}>Người tham gia</option>
            <option value="volunteer" ${p.current_role === 'volunteer' ? 'selected' : ''}>Cộng tác viên</option>
            <option value="organizer" ${p.current_role === 'organizer' || p.current_role === 'host' ? 'selected' : ''}>Ban tổ chức</option>
          </select>
          <button type="button" class="btn btn-primary btn-sm" onclick="confirmPrgCompletion(${eid})">Hoàn thành &amp; Cộng điểm</button>
          <button type="button" class="btn btn-outline btn-sm" onclick="removeSubscription(${eid})">Không tham gia</button>
        </div>
      </div>
    `;
  }
}

async function confirmPrgCompletion(eventId) {
  const roleSel = document.getElementById(`prgRoleSelect_${eventId}`);
  const role = roleSel ? roleSel.value : 'participant';
  await updateSubscriptionLifecycle(eventId, 'done', role);
}

function formatAgendaTimeRange(ev, dayIso) {
  const s = parseIsoDate(ev?.event_start_datetime);
  const e = parseIsoDate(ev?.event_end_datetime);
  if (!s) return 'Cả ngày';
  const startDay = `${s.getFullYear()}-${pad2(s.getMonth() + 1)}-${pad2(s.getDate())}`;
  const endDay = e ? `${e.getFullYear()}-${pad2(e.getMonth() + 1)}-${pad2(e.getDate())}` : startDay;
  const sTime = formatTimeVN(ev.event_start_datetime);
  const eTime = e ? formatTimeVN(ev.event_end_datetime) : '';

  if (e && startDay === endDay) {
    if (sTime === '00:00' && eTime === '00:00') return 'Cả ngày';
    return `${sTime} – ${eTime}`;
  }
  if (e && startDay !== endDay) {
    if (dayIso === startDay) return sTime !== '00:00' ? `Từ ${sTime}` : 'Cả ngày';
    if (dayIso === endDay) return eTime !== '00:00' ? `Đến ${eTime}` : 'Cả ngày';
    return 'Cả ngày';
  }
  return sTime !== '00:00' ? sTime : 'Cả ngày';
}

function renderUpcoming3DaysAgenda(upcoming3Days) {
  const container = document.getElementById('overviewUpcomingAgenda');
  const rangeEl = document.getElementById('overviewUpcomingRange');
  if (!container) return;

  const weekdayLabels = ['CN', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7'];
  const defaultRelLabels = ['Hôm nay', 'Ngày mai', 'Ngày mốt'];

  let days = Array.isArray(upcoming3Days?.days) && upcoming3Days.days.length === 3
    ? upcoming3Days.days
    : null;

  if (!days) {
    const base = new Date();
    days = [0, 1, 2].map((offset) => {
      const d = new Date(base.getFullYear(), base.getMonth(), base.getDate() + offset);
      const iso = `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
      return { offset, date: iso, label: defaultRelLabels[offset], events: [] };
    });
  }

  if (rangeEl && days.length === 3) {
    const parseYmd = (iso) => {
      const parts = String(iso || '').split('-').map(Number);
      if (parts.length === 3 && !parts.some(Number.isNaN)) return `${pad2(parts[2])}/${pad2(parts[1])}`;
      return '';
    };
    const first = parseYmd(days[0].date);
    const last = parseYmd(days[2].date);
    if (first && last) rangeEl.textContent = `${first} – ${last}`;
  }

  const tones = ['tone-amber', 'tone-coral', 'tone-mint', 'tone-sky'];
  let colorIdx = 0;

  container.innerHTML = days
    .map((dayObj, idx) => {
      const parts = String(dayObj.date || '').split('-').map(Number);
      const dt =
        parts.length === 3 && !parts.some(Number.isNaN)
          ? new Date(parts[0], parts[1] - 1, parts[2])
          : new Date(Date.now() + idx * 86400000);
      const wk = weekdayLabels[dt.getDay()];
      const dayNum = dt.getDate();
      const relLabel = dayObj.label || defaultRelLabels[idx] || '';
      const isToday = idx === 0;
      const evs = Array.isArray(dayObj.events) ? dayObj.events : [];

      const eventsHtml = evs.length
        ? evs
            .map((ev) => {
              const tone = tones[colorIdx % tones.length];
              colorIdx += 1;
              const timeStr = formatAgendaTimeRange(ev, dayObj.date);
              return `
                <button type="button" class="agenda-event-pill ${tone}" onclick="openEventDetailModal(${Number(ev.event_id)})">
                  <span class="agenda-event-title">${escapeHtml(ev.title || 'Hoạt động')}</span>
                  <span class="agenda-event-time">${escapeHtml(timeStr)}</span>
                </button>
              `;
            })
            .join('')
        : '<div class="agenda-empty-day">Không có sự kiện nào diễn ra</div>';

      return `
        <div class="agenda-day-row ${isToday ? 'is-today' : ''}">
          <div class="agenda-date-col">
            <span class="agenda-weekday">${wk}</span>
            <span class="agenda-day-num">${dayNum}</span>
            <span class="agenda-day-rel">${escapeHtml(relLabel)}</span>
          </div>
          <div class="agenda-events-col">${eventsHtml}</div>
        </div>
      `;
    })
    .join('');
}

function renderOverviewTab(summary, upcoming3Days = null) {
  if (!summary) return;
  const total = Number(summary.total_score || 0);
  const rank = summary.rank_label || 'Chưa xếp loại';
  const categories = summary.categories || [];

  const totalEl = document.getElementById('overviewTotalScore');
  const rankEl = document.getElementById('overviewRankBadge');
  if (totalEl) totalEl.textContent = String(total);
  if (rankEl) rankEl.textContent = rank;

  renderHorseshoeGauge(categories);
  renderUpcoming3DaysAgenda(upcoming3Days || state.dashboard?.upcoming_3days || null);

  // Goal Banner (`MỤC TIÊU HỌC KỲ`)
  const target = total < 90 ? 90 : 100;
  const diff = Math.max(0, target - total);
  const goalHeadline = document.getElementById('goalHeadline');
  const goalMarker = document.getElementById('goalMarker');
  const goalMarkerLabel = document.getElementById('goalMarkerLabel');
  const goalFill = document.getElementById('goalFillBar');
  const goalCurrent = document.getElementById('goalCurrentLabel');

  if (goalHeadline) {
    if (total >= 90) {
      goalHeadline.textContent =
        total >= 100
          ? 'Xuất sắc! Bạn đã đạt tối đa 100/100 điểm rèn luyện'
          : `Đã chạm mốc Xuất sắc! Còn ${diff} điểm để đạt tối đa 100`;
    } else {
      goalHeadline.textContent = `Chỉ còn ${diff} điểm để chạm mốc Xuất sắc`;
    }
  }
  if (goalMarker) goalMarker.style.left = `${target}%`;
  if (goalMarkerLabel) goalMarkerLabel.textContent = `Mục tiêu: ${target}`;
  if (goalFill) goalFill.style.width = `${Math.min(100, Math.max(0, total))}%`;
  if (goalCurrent) {
    const clampedPos = Math.min(86, Math.max(14, total));
    goalCurrent.style.left = `${clampedPos}%`;
    goalCurrent.textContent = `Hiện tại: ${total} điểm`;
  }
}

/* --------------------------------------------------------------------------
   Tab 2: KHÁM PHÁ (`POST /api/client/discover`, Filters & Pagination)
   -------------------------------------------------------------------------- */

function isUserCompletedEvent(ev) {
  return String(ev?.subscription?.status || '').trim().toLowerCase() === 'done';
}

function isClientEventEnded(ev) {
  if (typeof ev?.is_ended === 'boolean') return ev.is_ended;
  const nowMs = Date.now();
  const endDt = parseIsoDate(ev?.event_end_datetime);
  if (endDt) return endDt.getTime() < nowMs;

  const startDt = parseIsoDate(ev?.event_start_datetime);
  const regEndDt = parseIsoDate(ev?.reg_end_datetime);
  const candidates = [];
  if (startDt) {
    const endOfStartDay = new Date(startDt.getTime());
    endOfStartDay.setHours(23, 59, 59, 999);
    candidates.push(endOfStartDay.getTime());
  }
  if (regEndDt) candidates.push(regEndDt.getTime());
  if (candidates.length) return Math.max(...candidates) < nowMs;
  return false;
}

function applyDiscoverEvents(events) {
  const list = (Array.isArray(events) ? events : []).filter((e) => !isUserCompletedEvent(e));
  const keepEnded = Boolean(state.includeEnded || (state.discoverSemester && state.discoverSemester !== 'all'));
  state.allEvents = keepEnded ? list.slice() : list.filter((e) => !isClientEventEnded(e));

  // Smart fallback: if selected semester or sample DB only has past-date events, relax `openOnly` so feed isn't blank
  if ((keepEnded || !state.autoRelaxedOpenFilter) && state.openOnly && state.allEvents.length > 0) {
    const hasAnyOpen = state.allEvents.some((e) => Boolean(e.is_open));
    if (!hasAnyOpen) {
      state.openOnly = false;
      state.autoRelaxedOpenFilter = true;
      document.getElementById('openOnlyPill')?.classList.remove('active');
    }
  }

  applyDiscoverFiltersAndRender(true);
}

/** Fetch (or re-fetch) the discover feed from the server and refresh the cache. */
async function loadDiscoverEvents(force = false) {
  const semSel = document.getElementById('discoverSemesterSelect');
  const semVal = (semSel ? semSel.value : state.discoverSemester) || 'all';
  state.discoverSemester = semVal;
  const reqIncludeEnded = Boolean(state.includeEnded || (semVal && semVal !== 'all'));
  if (
    !force &&
    state.discoverLoading &&
    state.discoverLoadingIncludeEnded === reqIncludeEnded &&
    state.discoverLoadingSemester === semVal
  ) {
    return state.discoverLoading;
  }
  const reqSeq = ++state.discoverRequestSeq;
  const icsText = localStorage.getItem(LOCAL_ICS_KEY) || '';
  const payload = {
    include_ended: reqIncludeEnded,
  };
  if (icsText.trim()) {
    payload.schedule = { ics_text: icsText };
  }
  if (semVal && semVal !== 'all') {
    payload.semester = semVal;
  }
  state.discoverLoadingIncludeEnded = reqIncludeEnded;
  state.discoverLoadingSemester = semVal;
  const promise = (async () => {
    try {
      const res = await apiJson('/api/client/discover', {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      if (reqSeq !== state.discoverRequestSeq) return;
      if (Array.isArray(res.semesters) && res.semesters.length) {
        syncSemesterDropdownOptions(res.semesters);
      }
      const events = Array.isArray(res.events) ? res.events : [];
      state.discoverLoadedAt = Date.now();
      state.discoverLoadedIncludeEnded = reqIncludeEnded;
      state.discoverLoadedSemester = semVal;
      if (!semVal || semVal === 'all') {
        cacheWrite(CACHE_DISCOVER_KEY, {
          include_ended: reqIncludeEnded,
          events,
        });
      }
      applyDiscoverEvents(events);
    } catch (err) {
      if (reqSeq !== state.discoverRequestSeq) return;
      if (!state.allEvents.length) {
        const feed = document.getElementById('discoverFeedList');
        if (feed) {
          feed.innerHTML = `<div class="card empty-box">Không thể tải danh sách hoạt động: ${escapeHtml(err.message)}</div>`;
        }
      }
    } finally {
      if (reqSeq === state.discoverRequestSeq) {
        state.discoverLoading = null;
        state.discoverLoadingIncludeEnded = null;
        state.discoverLoadingSemester = null;
      }
    }
  })();
  state.discoverLoading = promise;
  return promise;
}

/** Load the discover feed only when it is missing, stale, or for a different `includeEnded`/semester mode. */
async function ensureDiscoverLoaded(force = false) {
  const semSel = document.getElementById('discoverSemesterSelect');
  const semVal = (semSel ? semSel.value : state.discoverSemester) || 'all';
  const reqIncludeEnded = Boolean(state.includeEnded || (semVal && semVal !== 'all'));
  const age = Date.now() - state.discoverLoadedAt;
  const modeMatches =
    state.discoverLoadedIncludeEnded === reqIncludeEnded &&
    (state.discoverLoadedSemester || 'all') === semVal;
  if (!force && modeMatches && state.discoverLoadedAt > 0 && age < DISCOVER_FRESH_MS) return;
  await loadDiscoverEvents(force);
}

function getSelectedCategories() {
  const allCb = document.getElementById('catCheckAll');
  if (allCb && allCb.checked) return null; // null => all categories
  const cbs = Array.from(document.querySelectorAll('.cat-filter-cb'));
  const picked = cbs.filter((cb) => cb.checked).map((cb) => Number(cb.value));
  return picked.length ? new Set(picked) : null;
}

function syncCategoryCheckRowStyles() {
  const allCb = document.getElementById('catCheckAll');
  document.getElementById('catRowAll')?.classList.toggle('checked', Boolean(allCb?.checked));
  for (let i = 1; i <= 5; i += 1) {
    const cb = document.querySelector(`.cat-filter-cb[value="${i}"]`);
    document.getElementById(`catRow${i}`)?.classList.toggle('checked', Boolean(cb?.checked));
  }
  const noConflict = document.getElementById('noConflictCheck');
  document.getElementById('fitOnlyRow')?.classList.toggle('checked', Boolean(noConflict?.checked));
  const onlineCb = document.getElementById('onlineOnlyCheck');
  document.getElementById('onlineOnlyRow')?.classList.toggle('checked', Boolean(onlineCb?.checked));
}

function onToggleAllCategories(checked) {
  const cbs = Array.from(document.querySelectorAll('.cat-filter-cb'));
  if (checked) {
    cbs.forEach((cb) => {
      cb.checked = false;
    });
  }
  syncCategoryCheckRowStyles();
  applyDiscoverFiltersAndRender(true);
}

function onToggleCategoryCheckbox() {
  const cbs = Array.from(document.querySelectorAll('.cat-filter-cb'));
  const anyChecked = cbs.some((cb) => cb.checked);
  const allCb = document.getElementById('catCheckAll');
  if (allCb) allCb.checked = !anyChecked;
  syncCategoryCheckRowStyles();
  applyDiscoverFiltersAndRender(true);
}

function toggleOpenOnlyFilter() {
  state.openOnly = !state.openOnly;
  document.getElementById('openOnlyPill')?.classList.toggle('active', state.openOnly);
  applyDiscoverFiltersAndRender(true);
}

async function onDiscoverSemesterChange(val) {
  state.discoverSemester = val || 'all';
  state.discoverLoadedAt = 0;
  renderFollowingTab();
  // `Đang theo dõi` filters semester client-side; only refetch the feed while it is visible
  // (switching back to `Tất cả hoạt động` runs `ensureDiscoverLoaded`, which detects the semester change).
  if (state.discoverSubTab !== 'following') {
    await loadDiscoverEvents(true);
  }
}

function onOnlineOnlyToggle(checked) {
  state.onlineOnly = Boolean(checked);
  document.getElementById('onlineOnlyRow')?.classList.toggle('checked', state.onlineOnly);
  applyDiscoverFiltersAndRender(true);
}

function onShowCompletedToggle(checked) {
  state.includeEnded = Boolean(checked);
  document.getElementById('showCompletedRow')?.classList.toggle('checked', state.includeEnded);
  loadDiscoverEvents(true);
}

function resetDiscoverFilters() {
  const semSel = document.getElementById('discoverSemesterSelect');
  const hadSemester = state.discoverSemester && state.discoverSemester !== 'all';
  if (semSel) semSel.value = 'all';
  state.discoverSemester = 'all';
  const sortSel = document.getElementById('discoverSortSelect');
  if (sortSel) sortSel.value = 'newest';
  const searchInput = document.getElementById('discoverSearchInput');
  if (searchInput) searchInput.value = '';
  const allCb = document.getElementById('catCheckAll');
  if (allCb) allCb.checked = true;
  document.querySelectorAll('.cat-filter-cb').forEach((cb) => {
    cb.checked = false;
  });
  const noConflict = document.getElementById('noConflictCheck');
  if (noConflict) noConflict.checked = false;

  state.onlineOnly = false;
  const onlineCb = document.getElementById('onlineOnlyCheck');
  if (onlineCb) onlineCb.checked = false;
  document.getElementById('onlineOnlyRow')?.classList.remove('checked');

  const wasIncludeEnded = state.includeEnded;
  state.includeEnded = false;
  const showCompletedCb = document.getElementById('showCompletedCheck');
  if (showCompletedCb) showCompletedCb.checked = false;
  document.getElementById('showCompletedRow')?.classList.remove('checked');

  // Following-only filters (shared sidebar)
  const statusSel = document.getElementById('followingStatusSelect');
  if (statusSel) statusSel.value = 'active';
  state.followingIncludeMissed = false;
  const missedCb = document.getElementById('followingIncludeMissedCheck');
  if (missedCb) {
    missedCb.checked = false;
    missedCb.disabled = false;
  }
  const missedRow = document.getElementById('followingIncludeMissedRow');
  if (missedRow) {
    missedRow.style.opacity = '1';
    missedRow.classList.remove('checked');
  }

  state.openOnly = false;
  syncCategoryCheckRowStyles();
  if ((hadSemester || wasIncludeEnded) && state.discoverSubTab !== 'following') {
    state.discoverLoadedAt = 0;
    loadDiscoverEvents(true);
  } else {
    if (hadSemester || wasIncludeEnded) state.discoverLoadedAt = 0;
    applyDiscoverFiltersAndRender(true);
  }
}

function onDiscoverFilterChange() {
  syncCategoryCheckRowStyles();
  applyDiscoverFiltersAndRender(true);
}

function onDiscoverSearchInput() {
  applyDiscoverFiltersAndRender(true);
}

function applyDiscoverFiltersAndRender(resetPage = false) {
  if (resetPage) state.discoverPage = 1;

  const query = (document.getElementById('discoverSearchInput')?.value || '').trim().toLowerCase();
  const sortMode = document.getElementById('discoverSortSelect')?.value || 'newest';
  const catSet = getSelectedCategories();
  const noConflict = Boolean(document.getElementById('noConflictCheck')?.checked);
  const onlineOnly = Boolean(document.getElementById('onlineOnlyCheck')?.checked || state.onlineOnly);

  let items = state.allEvents.filter((ev) => {
    if (isUserCompletedEvent(ev)) return false;
    if (state.openOnly && !ev.is_open) return false;
    if (onlineOnly) {
      const mode = resolveEventModeInfo(ev).mode;
      if (mode !== 'online' && mode !== 'hybrid') return false;
    }
    if (catSet && !catSet.has(Number(ev.category || 0))) return false;
    if (noConflict && ev.fit != null && Number(ev.fit) < 0.35) return false;
    if (query) {
      const hay = `${ev.title || ''} ${ev.organizer || ''} ${ev.tag_label || ''} ${ev.location || ''} ${ev.description || ''}`.toLowerCase();
      if (!hay.includes(query)) return false;
    }
    return true;
  });

  items = items.slice().sort((a, b) => {
    if (sortMode === 'newest') {
      return Number(b.event_id || 0) - Number(a.event_id || 0);
    }
    if (sortMode === 'credit') {
      return Number(b.min_credit || 0) - Number(a.min_credit || 0) || Number(b.event_id || 0) - Number(a.event_id || 0);
    }
    if (sortMode === 'fit') {
      return Number(b.fit ?? -1) - Number(a.fit ?? -1) || Number(b.score_total ?? -1) - Number(a.score_total ?? -1);
    }
    if (sortMode === 'deadline') {
      const da = parseIsoDate(a.reg_end_datetime || a.event_start_datetime)?.getTime() ?? Number.MAX_SAFE_INTEGER;
      const db = parseIsoDate(b.reg_end_datetime || b.event_start_datetime)?.getTime() ?? Number.MAX_SAFE_INTEGER;
      return da - db;
    }
    if (sortMode === 'event_start') {
      const sa = parseIsoDate(a.event_start_datetime || a.reg_end_datetime)?.getTime() ?? Number.MAX_SAFE_INTEGER;
      const sb = parseIsoDate(b.event_start_datetime || b.reg_end_datetime)?.getTime() ?? Number.MAX_SAFE_INTEGER;
      return sa - sb || Number(b.event_id || 0) - Number(a.event_id || 0);
    }
    // Default `ai`: MMR-diversified top picks first, then `score_total`, then `gain`, then `event_id`
    if (a.is_mmr_selected !== b.is_mmr_selected) return a.is_mmr_selected ? -1 : 1;
    if (a.is_mmr_selected && b.is_mmr_selected) {
      return Number(a.mmr_rank || 999) - Number(b.mmr_rank || 999);
    }
    const sa = Number(a.score_total ?? -1);
    const sb = Number(b.score_total ?? -1);
    if (sb !== sa) return sb - sa;
    const ga = Number(a.gain ?? -1);
    const gb = Number(b.gain ?? -1);
    if (gb !== ga) return gb - ga;
    return Number(b.event_id || 0) - Number(a.event_id || 0);
  });

  state.filteredEvents = items;
  renderDiscoverFeed();
  // Shared sidebar: keep `Đang theo dõi` in sync with the same filters
  renderFollowingTab();
}

function resolveEventModeInfo(ev) {
  const formats = Array.isArray(ev?.format)
    ? ev.format.map((f) => String(f || '').trim().toLowerCase())
    : [];
  const hasOnlineTag = formats.some((f) =>
    ['online', 'trực tuyến', 'truc tuyen'].includes(f)
  );
  const hasOfflineTag = formats.some((f) =>
    ['offline', 'trực tiếp', 'truc tiep'].includes(f)
  );
  const hasHybridTag = formats.some((f) =>
    ['hybrid', 'kết hợp', 'ket hop', 'online & offline', 'online/offline', 'online - offline'].includes(f)
  );

  const isOnlineFlag = Boolean(ev?.is_online);
  const isBoth =
    hasHybridTag ||
    (hasOnlineTag && hasOfflineTag) ||
    (isOnlineFlag && hasOfflineTag) ||
    (!isOnlineFlag && hasOnlineTag);

  if (isBoth) {
    return {
      mode: 'hybrid',
      label: 'Online & Offline',
      iconSvg:
        '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M2 12h20"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>',
    };
  }
  if (isOnlineFlag || hasOnlineTag) {
    return {
      mode: 'online',
      label: 'Online',
      iconSvg:
        '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><rect width="20" height="14" x="2" y="3" rx="2"/><line x1="8" x2="16" y1="21" y2="21"/><line x1="12" x2="12" y1="17" y2="21"/></svg>',
    };
  }
  return {
    mode: 'offline',
    label: 'Offline',
    iconSvg:
      '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M6 22V4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v18Z"/><path d="M6 12H4a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2h2"/><path d="M18 9h2a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-2"/><path d="M10 6h4"/><path d="M10 10h4"/><path d="M10 14h4"/><path d="M10 18h4"/></svg>',
  };
}

function renderDiscoverFeed() {
  const total = state.filteredEvents.length;
  const totalPages = Math.max(1, Math.ceil(total / DISCOVER_PAGE_SIZE));
  if (state.discoverPage > totalPages) state.discoverPage = totalPages;

  const startIdx = (state.discoverPage - 1) * DISCOVER_PAGE_SIZE;
  const pageItems = state.filteredEvents.slice(startIdx, startIdx + DISCOVER_PAGE_SIZE);

  const rangeLabel = document.getElementById('discoverRangeLabel');
  if (rangeLabel) {
    rangeLabel.textContent =
      total === 0
        ? 'Hiển thị 0–0 trong 0 hoạt động'
        : `Hiển thị ${startIdx + 1}–${startIdx + pageItems.length} trong ${total} hoạt động`;
  }

  const feedEl = document.getElementById('discoverFeedList');
  if (!feedEl) return;

  if (!pageItems.length) {
    feedEl.innerHTML = `<div class="card empty-box">Không tìm thấy hoạt động phù hợp với bộ lọc hiện tại.</div>`;
    renderDiscoverPagination(0, 1);
    return;
  }

  feedEl.innerHTML = pageItems
    .map((ev) => {
      const eid = Number(ev.event_id);
      const catText = ev.category ? `Mục ${ev.category}` : 'ĐRL';
      const pts = Number(ev.min_credit || 0);
      const ptsBadge = pts > 0 ? `+${pts} ĐRL · ${catText}` : `Ghi nhận · ${catText}`;
      const isOnline = Boolean(ev.is_online);
      const isEnded = isClientEventEnded(ev);
      const isRegClosed = isEnded || !ev.is_open;
      const modeInfo = resolveEventModeInfo(ev);
      const sub = ev.subscription;

      const startStr = formatEventDateTimeShort(ev.event_start_datetime, ev.event_end_datetime);
      const locStr = ev.location || (isOnline ? 'Trực tuyến (Online)' : 'Đang cập nhật');
      const descStr = (ev.description || '').trim();

      const regDeadlineStr = ev.reg_end_datetime
        ? `Hạn đăng ký: ${formatDeadlineLabel(ev.reg_end_datetime, ev.is_open)}`
        : ev.is_open
        ? 'Hạn đăng ký: Mở tự do / Không giới hạn'
        : 'Hạn đăng ký: Đã đóng';

      const topics = Array.isArray(ev.topic) ? ev.topic.filter(Boolean) : [];
      const formats = Array.isArray(ev.format) ? ev.format.filter(Boolean) : [];
      const chipsHtml = [
        ...topics.map((t) => `<span class="event-chip topic">${escapeHtml(t)}</span>`),
        ...formats.map((f) => `<span class="event-chip format">${escapeHtml(f)}</span>`),
      ].join('');

      const extLinks = [];
      if (ev.registration_url) {
        if (isRegClosed) {
          extLinks.push(
            `<span class="event-ext-link ended" aria-disabled="true" onclick="event.stopPropagation()">Đăng ký ↗</span>`
          );
        } else {
          extLinks.push(
            `<a class="event-ext-link" href="${escapeHtml(ev.registration_url)}" target="_blank" rel="noopener noreferrer" onclick="onClickRegisterLink(event, ${eid})">Đăng ký ↗</a>`
          );
        }
      }
      if (ev.post_url) {
        extLinks.push(
          `<a class="event-ext-link" href="${escapeHtml(ev.post_url)}" target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()">Nguồn bài viết ↗</a>`
        );
      }
      if (!extLinks.length) {
        extLinks.push(`<span style="font-size:12px; color:var(--muted);">Nhấn để xem chi tiết hoạt động</span>`);
      }

      const actionLabel = ev.registration_url ? 'Quan tâm' : 'Đăng ký';
      const subBtnHtml =
        sub && sub.status
          ? `<button type="button" class="event-sub-btn subscribed" onclick="event.stopPropagation(); openEventDetailModal(${eid})">✓ ${escapeHtml(statusLabelVN(sub.status))}</button>`
          : isRegClosed
          ? `<button type="button" class="event-sub-btn ended" disabled aria-disabled="true" onclick="event.stopPropagation()">${actionLabel}</button>`
          : `<button type="button" class="event-sub-btn" onclick="quickSubscribeEvent(event, ${eid})">${actionLabel}</button>`;

      return `
        <article class="card event-card" onclick="openEventDetailModal(${eid})">
          <!-- Top Bar: Organizer + DRL Pill -->
          <div class="event-card-top">
            <span class="event-org">${escapeHtml(ev.organizer || 'Nhà trường / Đoàn - Hội')}</span>
            <div class="event-top-badges">
              <span class="badge-mint">${escapeHtml(ptsBadge)}</span>
            </div>
          </div>

          <!-- High-Attention Primary Info: Title, Description, Uniform Stacked Logistics -->
          <h3 class="event-title">${escapeHtml(ev.title)}</h3>
          ${descStr ? `<p class="event-desc">${escapeHtml(descStr)}</p>` : ''}

          <div class="event-primary-logistics">
            <div class="event-logistic-item">
              <span class="event-logistic-icon" aria-hidden="true">
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="4" rx="2"/><line x1="16" x2="16" y1="2" y2="6"/><line x1="8" x2="8" y1="2" y2="6"/><line x1="3" x2="21" y1="10" y2="10"/></svg>
              </span>
              <span>${escapeHtml(startStr)}</span>
            </div>
            <div class="event-logistic-item">
              <span class="event-logistic-icon pin" aria-hidden="true">
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="3"/></svg>
              </span>
              <span>${escapeHtml(locStr)}</span>
            </div>
            <div class="event-logistic-item">
              <span class="event-logistic-icon" aria-hidden="true">
                ${modeInfo.iconSvg}
              </span>
              <span>${escapeHtml(modeInfo.label)}</span>
            </div>
            <div class="event-logistic-item event-deadline-line">
              <span class="event-logistic-icon" aria-hidden="true">
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M5 22h14"/><path d="M5 2h14"/><path d="M17 22v-4.172a2 2 0 0 0-.586-1.414L12 12l-4.414 4.414A2 2 0 0 0 7 17.828V22"/><path d="M7 2v4.172a2 2 0 0 0 .586 1.414L12 12l4.414-4.414A2 2 0 0 0 17 6.172V2"/></svg>
              </span>
              <span>${escapeHtml(regDeadlineStr)}</span>
            </div>
          </div>

          ${chipsHtml ? `<div class="event-secondary-meta"><div class="event-chips-row">${chipsHtml}</div></div>` : ''}

          <!-- Bottom Quick Links & Subscribe Bar -->
          <div class="event-card-footer">
            <div class="event-ext-links">${extLinks.join('')}</div>
            ${subBtnHtml}
          </div>
        </article>
      `;
    })
    .join('');

  renderDiscoverPagination(total, totalPages);
}

function renderDiscoverPagination(total, totalPages) {
  const bar = document.getElementById('discoverPagination');
  if (!bar) return;
  if (total <= DISCOVER_PAGE_SIZE) {
    bar.innerHTML = '';
    return;
  }

  const cur = state.discoverPage;
  const pages = [];
  for (let p = 1; p <= totalPages; p += 1) {
    if (p === 1 || p === totalPages || Math.abs(p - cur) <= 1) {
      pages.push(p);
    } else if (pages[pages.length - 1] !== '...') {
      pages.push('...');
    }
  }

  const numsHtml = pages
    .map((p) => {
      if (p === '...') {
        return `<span style="color:var(--muted); padding:0 4px;">…</span>`;
      }
      return `<button type="button" class="page-num-btn ${p === cur ? 'active' : ''}" onclick="goToDiscoverPage(${p})">${p}</button>`;
    })
    .join('');

  bar.innerHTML = `
    <button type="button" class="page-nav-link" ${cur <= 1 ? 'disabled' : ''} onclick="goToDiscoverPage(${cur - 1})">
      ← Trước
    </button>
    <div class="page-numbers">${numsHtml}</div>
    <button type="button" class="page-nav-link" ${cur >= totalPages ? 'disabled' : ''} onclick="goToDiscoverPage(${cur + 1})">
      Sau →
    </button>
  `;
}

function goToDiscoverPage(page) {
  state.discoverPage = Math.max(1, Number(page || 1));
  renderDiscoverFeed();
  window.scrollTo({ top: 120, behavior: 'smooth' });
}

/* Recommendation Weights Panel (`users.weights`) */

function toggleWeightPanel() {
  const panel = document.getElementById('weightSlidersPanel');
  const btn = document.getElementById('toggleWeightBtn');
  if (!panel) return;
  panel.hidden = !panel.hidden;
  if (btn) btn.textContent = panel.hidden ? 'Tùy chỉnh' : 'Thu gọn';
}

// Backend order: [Gain, Fit, Interest, Urgency]
const WEIGHT_PRESETS = {
  balanced: [0.4, 0.2, 0.25, 0.15],
  need_drl: [0.55, 0.15, 0.15, 0.15],
  interest: [0.2, 0.2, 0.5, 0.1],
  less_time: [0.25, 0.45, 0.15, 0.15],
};

async function saveRecommendationWeights() {
  const key = document.getElementById('weightPresetSelect')?.value || 'balanced';
  const weights = WEIGHT_PRESETS[key] || WEIGHT_PRESETS.balanced;
  try {
    const dash = await apiJson('/api/client/profile', {
      method: 'PATCH',
      body: JSON.stringify({ weights }),
    });
    applyDashboardPayload(dash);
    await loadDiscoverEvents();
    showToast('Đã lưu trọng số và cập nhật gợi ý AI.');
  } catch (err) {
    showToast(err.message);
  }
}

/* --------------------------------------------------------------------------
   Tab 2B: ĐANG THEO DÕI (`/client/following`)
   -------------------------------------------------------------------------- */

const ACTIVE_FOLLOWING_STATUSES = new Set(['interested', 'registered', 'in_progress']);

function _normalizeSubStatus(rawStatus) {
  return String(rawStatus || 'interested').trim().toLowerCase();
}

function updateFollowingNavBadge() {
  const badge = document.getElementById('navFollowingBadge');
  if (!badge) return;
  const subs = Array.isArray(state.dashboard?.subscriptions) ? state.dashboard.subscriptions : [];
  const activeCount = subs.filter((s) => ACTIVE_FOLLOWING_STATUSES.has(_normalizeSubStatus(s.status))).length;
  badge.textContent = String(activeCount);
  badge.hidden = activeCount <= 0;
}

function onFollowingIncludeMissedToggle(checked) {
  state.followingIncludeMissed = Boolean(checked);
  document.getElementById('followingIncludeMissedRow')?.classList.toggle('checked', state.followingIncludeMissed);
  renderFollowingTab();
}

function onFollowingFilterChange() {
  const statusMode = (document.getElementById('followingStatusSelect')?.value || 'active').trim();
  const missedCb = document.getElementById('followingIncludeMissedCheck');
  const missedRow = document.getElementById('followingIncludeMissedRow');
  if (missedCb && missedRow) {
    const canToggleMissed = statusMode === 'active';
    missedCb.disabled = !canToggleMissed;
    missedRow.style.opacity = canToggleMissed ? '1' : '0.5';
    missedRow.classList.toggle('checked', Boolean(missedCb.checked) && canToggleMissed);
  }
  renderFollowingTab();
}

function resetFollowingFilters() {
  // Filters are shared with `Tất cả hoạt động`; a single reset clears everything.
  resetDiscoverFilters();
}

async function unfollowEventFromCard(domEvent, eventId) {
  if (domEvent) domEvent.stopPropagation();
  await removeSubscription(eventId, 'Đã bỏ theo dõi hoạt động.');
}

function renderFollowingTab() {
  const feedEl = document.getElementById('followingFeedList');
  if (!feedEl) return;

  if (!state.dashboard) {
    feedEl.innerHTML = `<div class="card empty-box">Đang tải danh sách theo dõi...</div>`;
    return;
  }

  const allSubs = (state.dashboard.subscriptions || []).filter(
    (s) => _normalizeSubStatus(s.status) !== 'done'
  );

  // Shared sidebar controls (same as `Tất cả hoạt động`) + following-only status filters
  const semVal = (document.getElementById('discoverSemesterSelect')?.value || 'all').trim();
  const statusMode = (document.getElementById('followingStatusSelect')?.value || 'active').trim();
  const includeMissed = Boolean(
    document.getElementById('followingIncludeMissedCheck')?.checked || state.followingIncludeMissed
  );
  const sortMode = (document.getElementById('discoverSortSelect')?.value || 'newest').trim();
  const query = (document.getElementById('discoverSearchInput')?.value || '').trim().toLowerCase();
  const catSet = getSelectedCategories();
  const onlineCb = document.getElementById('onlineOnlyCheck');
  const onlineOnly = onlineCb ? Boolean(onlineCb.checked) : Boolean(state.onlineOnly);

  let items = allSubs.filter((s) => {
    const st = _normalizeSubStatus(s.status);
    const ev = s.event || {};

    if (statusMode === 'active') {
      if (!ACTIVE_FOLLOWING_STATUSES.has(st) && !(includeMissed && st === 'missed')) {
        return false;
      }
    } else if (st !== statusMode) {
      return false;
    }

    if (semVal && semVal !== 'all') {
      const evSem = String(ev.semester || '').toLowerCase();
      if (!evSem.includes(semVal.toLowerCase())) return false;
    }

    if (catSet && !catSet.has(Number(ev.category || 0))) return false;

    if (onlineOnly) {
      const mode = resolveEventModeInfo(ev).mode;
      if (mode !== 'online' && mode !== 'hybrid') return false;
    }

    if (query) {
      const hay = `${ev.title || ''} ${ev.organizer || ''} ${ev.tag_label || ''} ${ev.location || ''} ${ev.description || ''}`.toLowerCase();
      if (!hay.includes(query)) return false;
    }

    return true;
  });

  items = items.slice().sort((a, b) => {
    const evA = a.event || {};
    const evB = b.event || {};
    if (sortMode === 'newest') {
      return Number(b.event_id || 0) - Number(a.event_id || 0);
    }
    if (sortMode === 'credit') {
      const pa = Number(a.display_points ?? evA.min_credit ?? 0);
      const pb = Number(b.display_points ?? evB.min_credit ?? 0);
      return pb - pa || Number(b.event_id || 0) - Number(a.event_id || 0);
    }
    if (sortMode === 'event_start') {
      const sa = parseIsoDate(evA.event_start_datetime || evA.reg_end_datetime)?.getTime() ?? Number.MAX_SAFE_INTEGER;
      const sb = parseIsoDate(evB.event_start_datetime || evB.reg_end_datetime)?.getTime() ?? Number.MAX_SAFE_INTEGER;
      return sa - sb || Number(b.event_id || 0) - Number(a.event_id || 0);
    }
    // Default `deadline`: open/upcoming deadlines first, then chronological
    const endedA = isClientEventEnded(evA) ? 1 : 0;
    const endedB = isClientEventEnded(evB) ? 1 : 0;
    if (endedA !== endedB) return endedA - endedB;
    const da = parseIsoDate(evA.reg_end_datetime || evA.event_start_datetime)?.getTime() ?? Number.MAX_SAFE_INTEGER;
    const db = parseIsoDate(evB.reg_end_datetime || evB.event_start_datetime)?.getTime() ?? Number.MAX_SAFE_INTEGER;
    return da - db || Number(b.event_id || 0) - Number(a.event_id || 0);
  });

  const expectedPoints = items.reduce((acc, s) => {
    const st = _normalizeSubStatus(s.status);
    if (st === 'missed') return acc;
    const ev = s.event || {};
    const pts = Number(s.display_points ?? ev.min_credit ?? 0);
    return acc + Math.max(0, pts);
  }, 0);

  const countEl = document.getElementById('followingSummaryCount');
  const pointsEl = document.getElementById('followingSummaryPoints');
  const rangeEl = document.getElementById('followingRangeLabel');
  if (countEl) countEl.textContent = String(items.length);
  if (pointsEl) pointsEl.textContent = `Dự kiến +${expectedPoints} điểm ĐRL`;
  if (rangeEl) {
    rangeEl.textContent =
      items.length === 0
        ? 'Hiển thị 0 hoạt động'
        : `Hiển thị ${items.length} hoạt động đang theo dõi`;
  }

  if (!allSubs.length) {
    feedEl.innerHTML = `
      <div class="card empty-box">
        <div>Bạn chưa theo dõi hoạt động nào. Hãy khám phá các sự kiện phù hợp và nhấn <strong>Quan tâm</strong> hoặc <strong>Đăng ký</strong> để lưu vào đây.</div>
        <div style="margin-top: 14px;">
          <button type="button" class="btn btn-primary" onclick="switchDiscoverSubTab('all')">
            Tất cả hoạt động <span aria-hidden="true">→</span>
          </button>
        </div>
      </div>
    `;
    return;
  }

  if (!items.length) {
    const missedCount = allSubs.filter((s) => _normalizeSubStatus(s.status) === 'missed').length;
    if (statusMode === 'active' && !includeMissed && !query && semVal === 'all' && missedCount > 0) {
      feedEl.innerHTML = `
        <div class="card empty-box">
          <div>Hiện không có hoạt động nào đang chờ tham gia (có ${missedCount} hoạt động ở mục <strong>Đã bỏ lỡ</strong>).</div>
          <div style="margin-top: 14px;">
            <button type="button" class="btn btn-primary" onclick="switchDiscoverSubTab('all')">
              Tất cả hoạt động <span aria-hidden="true">→</span>
            </button>
          </div>
        </div>
      `;
      return;
    }
    feedEl.innerHTML = `<div class="card empty-box">Không tìm thấy hoạt động đang theo dõi phù hợp với bộ lọc hiện tại.</div>`;
    return;
  }

  feedEl.innerHTML = items
    .map((s) => {
      const ev = s.event || {};
      const eid = Number(s.event_id || ev.event_id);
      const st = _normalizeSubStatus(s.status);
      const catText = ev.category ? `Mục ${ev.category}` : 'ĐRL';
      const pts = Number(s.display_points ?? ev.min_credit ?? 0);
      const ptsBadge = pts > 0 ? `+${pts} ĐRL · ${catText}` : `Ghi nhận · ${catText}`;
      const isOnline = Boolean(ev.is_online);
      const isEnded = isClientEventEnded(ev);
      const isRegClosed = isEnded || !ev.is_open;
      const modeInfo = resolveEventModeInfo(ev);
      const isPending = state.pendingSubEventIds.has(eid);

      const startStr = formatEventDateTimeShort(ev.event_start_datetime, ev.event_end_datetime);
      const locStr = ev.location || (isOnline ? 'Trực tuyến (Online)' : 'Đang cập nhật');
      const descStr = (ev.description || '').trim();

      const regDeadlineStr = ev.reg_end_datetime
        ? `Hạn đăng ký: ${formatDeadlineLabel(ev.reg_end_datetime, ev.is_open)}`
        : ev.is_open
        ? 'Hạn đăng ký: Mở tự do / Không giới hạn'
        : 'Hạn đăng ký: Đã đóng';

      const topics = Array.isArray(ev.topic) ? ev.topic.filter(Boolean) : [];
      const formats = Array.isArray(ev.format) ? ev.format.filter(Boolean) : [];
      const chipsHtml = [
        ...topics.map((t) => `<span class="event-chip topic">${escapeHtml(t)}</span>`),
        ...formats.map((f) => `<span class="event-chip format">${escapeHtml(f)}</span>`),
      ].join('');

      const extLinks = [];
      if (ev.registration_url) {
        if (isRegClosed) {
          extLinks.push(
            `<span class="event-ext-link ended" aria-disabled="true" onclick="event.stopPropagation()">Đăng ký ↗</span>`
          );
        } else {
          const linkLabel = st === 'interested' ? 'Đăng ký ↗' : 'Link đăng ký ↗';
          extLinks.push(
            `<a class="event-ext-link" href="${escapeHtml(ev.registration_url)}" target="_blank" rel="noopener noreferrer" onclick="onClickRegisterLink(event, ${eid})">${linkLabel}</a>`
          );
        }
      }
      if (ev.post_url) {
        extLinks.push(
          `<a class="event-ext-link" href="${escapeHtml(ev.post_url)}" target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()">Nguồn bài viết ↗</a>`
        );
      }
      if (!extLinks.length) {
        extLinks.push(`<span style="font-size:12px; color:var(--muted);">Nhấn để xem chi tiết và cập nhật trạng thái</span>`);
      }

      return `
        <article class="card event-card" onclick="openEventDetailModal(${eid})">
          <div class="event-card-top">
            <span class="event-org">${escapeHtml(ev.organizer || 'Nhà trường / Đoàn - Hội')}</span>
            <div class="event-top-badges">
              <span class="following-status-badge ${escapeHtml(st)}">${escapeHtml(statusLabelVN(st))}</span>
              <span class="badge-mint">${escapeHtml(ptsBadge)}</span>
            </div>
          </div>

          <h3 class="event-title">${escapeHtml(ev.title || 'Hoạt động')}</h3>
          ${descStr ? `<p class="event-desc">${escapeHtml(descStr)}</p>` : ''}

          <div class="event-primary-logistics">
            <div class="event-logistic-item">
              <span class="event-logistic-icon" aria-hidden="true">
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="4" rx="2"/><line x1="16" x2="16" y1="2" y2="6"/><line x1="8" x2="8" y1="2" y2="6"/><line x1="3" x2="21" y1="10" y2="10"/></svg>
              </span>
              <span>${escapeHtml(startStr)}</span>
            </div>
            <div class="event-logistic-item">
              <span class="event-logistic-icon pin" aria-hidden="true">
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="3"/></svg>
              </span>
              <span>${escapeHtml(locStr)}</span>
            </div>
            <div class="event-logistic-item">
              <span class="event-logistic-icon" aria-hidden="true">
                ${modeInfo.iconSvg}
              </span>
              <span>${escapeHtml(modeInfo.label)}</span>
            </div>
            <div class="event-logistic-item event-deadline-line">
              <span class="event-logistic-icon" aria-hidden="true">
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M5 22h14"/><path d="M5 2h14"/><path d="M17 22v-4.172a2 2 0 0 0-.586-1.414L12 12l-4.414 4.414A2 2 0 0 0 7 17.828V22"/><path d="M7 2v4.172a2 2 0 0 0 .586 1.414L12 12l4.414-4.414A2 2 0 0 0 17 6.172V2"/></svg>
              </span>
              <span>${escapeHtml(regDeadlineStr)}</span>
            </div>
          </div>

          ${chipsHtml ? `<div class="event-secondary-meta"><div class="event-chips-row">${chipsHtml}</div></div>` : ''}

          <div class="event-card-footer">
            <div class="event-ext-links">${extLinks.join('')}</div>
            <div class="following-card-actions">
              <button type="button" class="event-detail-btn" onclick="event.stopPropagation(); openEventDetailModal(${eid})">Chi tiết</button>
              <button type="button" class="event-unfollow-btn" ${isPending ? 'disabled' : ''} onclick="unfollowEventFromCard(event, ${eid})">Bỏ theo dõi</button>
            </div>
          </div>
        </article>
      `;
    })
    .join('');
}

/* --------------------------------------------------------------------------
   Tab 3: LỊCH SỬ & MINH CHỨNG (`ui_3_lichsu.png`)
   -------------------------------------------------------------------------- */

function toggleAccordion(catNum) {
  if (state.openAccordions.has(catNum)) {
    state.openAccordions.delete(catNum);
  } else {
    state.openAccordions.add(catNum);
  }
  renderHistoryTab();
}

function matchesEvaluationPeriod(isoStr, yearVal, termVal) {
  if (yearVal === 'all' && termVal === 'all') return true;
  const d = parseIsoDate(isoStr);
  if (!d) return true; // Keep undated activities visible
  const y = d.getFullYear();
  const m = d.getMonth() + 1;

  if (yearVal !== 'all') {
    const [yStart] = yearVal.split('-').map(Number);
    const acadStartYear = m >= 8 ? y : y - 1;
    if (acadStartYear !== yStart) return false;
  }
  if (termVal === 'HK1' && !(m >= 8 || m === 1)) return false;
  if (termVal === 'HK2' && !(m >= 2 && m <= 7)) return false;
  return true;
}

async function onProgressSemesterChange(val) {
  const semVal = val || 'all';
  state.progressSemester = semVal;
  const ovSel = document.getElementById('overviewSemesterSelect');
  if (ovSel && (semVal === 'all' || state.semesters.includes(semVal))) {
    ovSel.value = semVal;
  }
  try {
    const qParam = semVal !== 'all' ? `?semester=${encodeURIComponent(semVal)}` : '';
    const res = await apiJson(`/api/client/subscriptions${qParam}`, { method: 'GET' });
    if (Array.isArray(res.semesters) && res.semesters.length) {
      syncSemesterDropdownOptions(res.semesters);
    }
    state.progressResult = semVal !== 'all' ? res : null;
    if (semVal === 'all' && state.dashboard && Array.isArray(res.subscriptions)) {
      state.dashboard.subscriptions = res.subscriptions;
      if (res.summary) {
        state.dashboard.summary = { ...state.dashboard.summary, ...res.summary };
      }
      updateFollowingNavBadge();
      renderFollowingTab();
    }
    renderHistoryTab();
  } catch (err) {
    showToast(err.message || 'Không thể lọc hoạt động theo học kỳ.');
  }
}

function renderHistoryTab() {
  const dash = state.dashboard;
  if (!dash || !dash.summary) return;

  const activeData = state.progressResult || dash;
  const summary = activeData.summary || dash.summary;
  const subs = (activeData.subscriptions || []).filter(
    (s) => String(s.status || '').trim().toLowerCase() === 'done'
  );
  const categories = summary.categories || [];

  // Left card score + rank + missing evidence callout (completed events only)
  const hScore = document.getElementById('historyTotalScore');
  const hRank = document.getElementById('historyRankBadge');
  if (hScore) hScore.textContent = String(summary.total_score || 0);
  if (hRank) hRank.textContent = summary.rank_label || 'Chưa xếp loại';

  const missingCount = subs.filter((s) => Number(s.evidence_count || 0) === 0).length;
  const callout = document.getElementById('missingEvidenceCallout');
  const calloutDesc = document.getElementById('missingEvidenceDesc');
  if (callout) {
    callout.hidden = missingCount <= 0;
    if (calloutDesc && missingCount > 0) {
      calloutDesc.textContent = `${missingCount} hoạt động chưa có minh chứng đính kèm. Bổ sung để đảm bảo điểm được ghi nhận.`;
    }
  }

  // Search filter (semester filtering is performed in SQL via `/api/client/subscriptions?semester=...`)
  const q = (document.getElementById('historySearchInput')?.value || '').trim().toLowerCase();

  const byCat = new Map([[1, []], [2, []], [3, []], [4, []], [5, []]]);
  subs.forEach((s) => {
    const ev = s.event || {};
    if (q) {
      const hay = `${ev.title || ''} ${ev.organizer || ''} ${ev.rubric_item_id || ''} ${ev.category_raw || ''} ${ev.semester || ''}`.toLowerCase();
      if (!hay.includes(q)) return;
    }
    const cat = [1, 2, 3, 4, 5].includes(Number(ev.category)) ? Number(ev.category) : 1;
    byCat.get(cat).push(s);
  });

  const stack = document.getElementById('historyAccordionStack');
  if (stack) {
    stack.innerHTML = categories
      .map((catMeta) => {
        const cNum = Number(catMeta.category);
        const rows = byCat.get(cNum) || [];
        const isOpen = state.openAccordions.has(cNum);
        const ach = Number(catMeta.achieved || 0);
        const maxC = Number(catMeta.max_credit || 20);

        const chevron = isOpen
          ? `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>`
          : `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 18 6-6-6-6"/></svg>`;

        let bodyHtml = '';
        if (!rows.length) {
          bodyHtml = `<div class="empty-box" style="padding:20px 10px;">Chưa có hoạt động nào được ghi nhận ở mục này.</div>`;
        } else {
          const trs = rows
            .map((s) => {
              const ev = s.event || {};
              const eid = Number(s.event_id);
              const subRef = ev.rubric_item_id || `${cNum}.1`;
              const datePart = formatDateVN(ev.event_start_datetime || ev.created_at) || 'Đang cập nhật';
              const evCount = Number(s.evidence_count || 0);
              const evPill =
                evCount > 0
                  ? `<span class="badge-mint">${evCount} minh chứng</span>`
                  : `<span class="badge-amber">Chưa có</span>`;

              const pts = Number(s.display_points || 0);
              const isDone = s.status === 'done';

              return `
                <tr>
                  <td>
                    <div class="hist-act-cell">
                      <span class="hist-sub-ref">${escapeHtml(subRef)}</span>
                      <div>
                        <div class="hist-act-title">${escapeHtml(ev.title)}</div>
                        <div class="hist-act-sub">
                          ${escapeHtml(datePart)} · ${escapeHtml(ev.organizer || 'Nhà trường')}
                          · <span class="badge-neutral">${escapeHtml(statusLabelVN(s.status))} (${escapeHtml(roleLabelVN(s.role))})</span>
                        </div>
                      </div>
                    </div>
                  </td>
                  <td>${evPill}</td>
                  <td>
                    <div class="hist-actions">
                      <button type="button" class="icon-btn" title="Xem chi tiết & cập nhật trạng thái" onclick="openEventDetailModal(${eid})">
                        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>
                      </button>
                      <button type="button" class="icon-btn doc-btn" title="Quản lý minh chứng" onclick="openEvidenceModal(${eid})">
                        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M10 9H8"/><path d="M16 13H8"/><path d="M16 17H8"/></svg>
                      </button>
                    </div>
                  </td>
                  <td style="font-weight:700; color:${isDone ? 'var(--brand)' : 'var(--text-secondary)'}; font-variant-numeric:tabular-nums;">
                    ${pts}${isDone ? '' : ' (tạm tính)'}
                  </td>
                </tr>
              `;
            })
            .join('');

          bodyHtml = `
            <table class="history-table">
              <thead>
                <tr>
                  <th>HOẠT ĐỘNG</th>
                  <th style="width:140px;">MINH CHỨNG</th>
                  <th style="width:96px;">THAO TÁC</th>
                  <th style="width:105px;">ĐIỂM</th>
                </tr>
              </thead>
              <tbody>${trs}</tbody>
            </table>
          `;
        }

        return `
          <div class="acc-section ${isOpen ? 'open' : ''}">
            <button type="button" class="acc-header" onclick="toggleAccordion(${cNum})">
              <span class="acc-title-wrap">
                <span style="color:var(--muted); display:inline-flex;">${chevron}</span>
                <span>${escapeHtml(catMeta.title)}</span>
              </span>
              <span class="acc-pts">${ach} / ${maxC}</span>
            </button>
            <div class="acc-body">${bodyHtml}</div>
          </div>
        `;
      })
      .join('');
  }

  // Bottom Footer Strip (Penalty only)
  const penEl = document.getElementById('historyPenaltyLabel');
  if (penEl) penEl.textContent = `Điểm trừ: ${summary.penalty_points || 0}`;
}

function exportEvidenceDossier() {
  const dash = state.dashboard;
  if (!dash) return;
  const u = dash.user || {};
  const s = dash.summary || {};
  const subs = dash.subscriptions || [];

  const rowsHtml = subs
    .map((item, idx) => {
      const ev = item.event || {};
      const files = (item.evidence_files || []).map((f) => escapeHtml(f.filename)).join(', ') || 'Chưa đính kèm';
      return `
        <tr>
          <td>${idx + 1}</td>
          <td>Mục ${ev.category || 1} (${escapeHtml(ev.rubric_item_id || '')})</td>
          <td><strong>${escapeHtml(ev.title)}</strong><br/><small>${escapeHtml(ev.organizer)}</small></td>
          <td>${escapeHtml(roleLabelVN(item.role))}</td>
          <td>${escapeHtml(statusLabelVN(item.status))}</td>
          <td>${Number(item.display_points || 0)}</td>
          <td>${files}</td>
        </tr>
      `;
    })
    .join('');

  const htmlDoc = `<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <title>Hồ sơ Điểm rèn luyện — ${escapeHtml(u.username || u.user_id)}</title>
  <style>
    body { font-family: 'Segoe UI', Arial, sans-serif; color: #14241e; padding: 32px; max-width: 960px; margin: 0 auto; }
    h1 { color: #146c54; margin-bottom: 4px; }
    table { width: 100%; border-collapse: collapse; margin-top: 20px; font-size: 13px; }
    th, td { border: 1px solid #dce3df; padding: 10px; text-align: left; vertical-align: top; }
    th { background: #eaf3ee; color: #146c54; }
  </style>
</head>
<body>
  <h1>HỒ SƠ TỔNG HỢP ĐIỂM RÈN LUYỆN &amp; MINH CHỨNG</h1>
  <p><strong>Sinh viên:</strong> ${escapeHtml(u.username)} (${escapeHtml(u.user_id)}) · <strong>Khóa:</strong> ${escapeHtml(u.cohort)} · <strong>Trường:</strong> ${escapeHtml(u.school_name)}</p>
  <p><strong>Tổng điểm tạm tính:</strong> ${Number(s.total_score || 0)} / 100 (${escapeHtml(s.rank_label)})</p>
  <table>
    <thead>
      <tr><th>#</th><th>Tiêu chí</th><th>Hoạt động</th><th>Vai trò</th><th>Trạng thái</th><th>Điểm</th><th>Tệp minh chứng</th></tr>
    </thead>
    <tbody>${rowsHtml || '<tr><td colspan="7">Chưa có hoạt động nào.</td></tr>'}</tbody>
  </table>
</body>
</html>`;

  const blob = new Blob([htmlDoc], { type: 'text/html;charset=utf-8' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = `ho-so-minh-chung-${u.username || 'sinhvien'}.html`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(a.href);
  showToast('Đã xuất hồ sơ minh chứng (.html).');
}

/* --------------------------------------------------------------------------
   Modal 1: CHI TIẾT HOẠT ĐỘNG (`ui_4_modal_detail.png`)
   -------------------------------------------------------------------------- */

function findEventAndSubscription(eventId) {
  const eid = Number(eventId);
  const subEntry = (state.dashboard?.subscriptions || []).find((s) => Number(s.event_id) === eid) || null;
  const discoverEv = state.allEvents.find((e) => Number(e.event_id) === eid) || null;
  const upcomingEv =
    (state.dashboard?.upcoming_3days?.events || []).find((e) => Number(e.event_id) === eid) ||
    (state.dashboard?.upcoming_3days?.days || [])
      .flatMap((d) => (Array.isArray(d.events) ? d.events : []))
      .find((e) => Number(e.event_id) === eid) ||
    null;
  const ev = discoverEv || upcomingEv || subEntry?.event || null;
  return { ev, subEntry };
}

function extractValidImageUrls(ev) {
  const raw = ev?.images_url;
  if (!raw) return [];
  const arr = Array.isArray(raw) ? raw : typeof raw === 'string' ? [raw] : [];
  return arr
    .map((u) => String(u || '').trim())
    .filter((u) => u && u.toLowerCase() !== 'null' && u.toLowerCase() !== 'none');
}

function collapseDetailImagePaneToSingleLayout() {
  const dialog = document.getElementById('detailModalDialog');
  const pane = document.getElementById('detailImagePane');
  const img = document.getElementById('detailMainImage');
  if (dialog) dialog.classList.remove('has-image');
  if (pane) pane.hidden = true;
  if (img) img.removeAttribute('src');
}

function renderDetailImageStage() {
  const urls = state.activeDetailImages || [];
  const dialog = document.getElementById('detailModalDialog');
  const pane = document.getElementById('detailImagePane');
  const img = document.getElementById('detailMainImage');
  const prevBtn = document.getElementById('detailImgPrevBtn');
  const nextBtn = document.getElementById('detailImgNextBtn');
  const counter = document.getElementById('detailImgCounter');

  if (!urls.length || !dialog || !pane || !img) {
    collapseDetailImagePaneToSingleLayout();
    return;
  }

  const idx = ((state.activeDetailImageIdx % urls.length) + urls.length) % urls.length;
  state.activeDetailImageIdx = idx;

  dialog.classList.add('has-image');
  pane.hidden = false;

  img.onerror = () => {
    // Remove broken/expired image URL; if none remain, stick to details-only single panel
    state.activeDetailImages.splice(idx, 1);
    if (state.activeDetailImageIdx >= state.activeDetailImages.length) {
      state.activeDetailImageIdx = 0;
    }
    renderDetailImageStage();
  };
  img.src = urls[idx];

  const multi = urls.length > 1;
  if (prevBtn) prevBtn.hidden = !multi;
  if (nextBtn) nextBtn.hidden = !multi;
  if (counter) {
    counter.hidden = !multi;
    counter.textContent = `${idx + 1} / ${urls.length}`;
  }
}

function stepDetailImage(delta) {
  if (!state.activeDetailImages.length) return;
  state.activeDetailImageIdx =
    (state.activeDetailImageIdx + Number(delta || 0) + state.activeDetailImages.length) %
    state.activeDetailImages.length;
  renderDetailImageStage();
}

function applyOptimisticSubscription(eventId, nextSub) {
  const eid = Number(eventId);
  const prevEvents = state.allEvents;
  const prevDashSubs = state.dashboard?.subscriptions ? state.dashboard.subscriptions.slice() : null;
  const { ev, subEntry } = findEventAndSubscription(eid);

  state.allEvents = state.allEvents.map((item) =>
    Number(item.event_id) === eid
      ? {
          ...item,
          subscription: nextSub
            ? {
                status: nextSub.status,
                role: nextSub.role || 'participant',
                credit: nextSub.credit ?? subEntry?.credit ?? null,
                evidence_count: subEntry?.evidence_count || 0,
              }
            : null,
        }
      : item
  );

  if (state.dashboard && Array.isArray(state.dashboard.subscriptions)) {
    if (!nextSub) {
      state.dashboard.subscriptions = state.dashboard.subscriptions.filter((s) => Number(s.event_id) !== eid);
    } else if (subEntry) {
      state.dashboard.subscriptions = state.dashboard.subscriptions.map((s) =>
        Number(s.event_id) === eid ? { ...s, ...nextSub } : s
      );
    } else if (ev) {
      state.dashboard.subscriptions = [
        {
          event_id: eid,
          status: nextSub.status,
          role: nextSub.role || 'participant',
          credit: null,
          display_points: Number(ev.min_credit || 0),
          evidence_files: [],
          evidence_count: 0,
          event: ev,
        },
        ...state.dashboard.subscriptions,
      ];
    }
  }

  applyDiscoverFiltersAndRender(false);
  updateFollowingNavBadge();
  renderFollowingTab();
  renderHistoryTab();
  const detailEl = document.getElementById('detailModal');
  if (detailEl && !detailEl.hidden && state.activeDetailEventId === eid && nextSub) {
    openEventDetailModal(eid);
  }

  return function rollbackOptimistic() {
    state.allEvents = prevEvents;
    if (state.dashboard && prevDashSubs) {
      state.dashboard.subscriptions = prevDashSubs;
    }
    applyDiscoverFiltersAndRender(false);
    updateFollowingNavBadge();
    renderFollowingTab();
    renderHistoryTab();
    if (detailEl && !detailEl.hidden && state.activeDetailEventId === eid) {
      openEventDetailModal(eid);
    }
  };
}

async function onClickRegisterLink(domEvent, eventId) {
  if (domEvent) domEvent.stopPropagation();
  const eid = Number(eventId);
  if (state.pendingSubEventIds.has(eid)) return;
  const { ev, subEntry } = findEventAndSubscription(eid);
  if (!ev) return;

  if (subEntry && subEntry.status !== 'interested') return;

  state.pendingSubEventIds.add(eid);
  const rollback = applyOptimisticSubscription(eid, {
    status: 'registered',
    role: subEntry?.role || 'participant',
  });

  try {
    if (subEntry) {
      const res = await apiJson(`/api/client/subscriptions/${eid}`, {
        method: 'PATCH',
        body: JSON.stringify({ status: 'registered' }),
      });
      applyDashboardPayload(res.dashboard);
      showToast('Đã cập nhật trạng thái: Đã đăng ký.');
      return;
    }
    const res = await apiJson('/api/client/subscriptions', {
      method: 'POST',
      body: JSON.stringify({
        event_id: eid,
        role: 'participant',
        status: 'registered',
        gain: ev.gain,
        fit: ev.fit,
        interested: ev.interested,
        urgency: ev.urgency,
      }),
    });
    applyDashboardPayload(res.dashboard);
    showToast('Đã ghi nhận đăng ký tham gia hoạt động!');
  } catch (err) {
    rollback();
    showToast(err.message);
  } finally {
    state.pendingSubEventIds.delete(eid);
  }
}

async function quickSubscribeEvent(domEvent, eventId) {
  if (domEvent) domEvent.stopPropagation();
  const eid = Number(eventId);
  if (state.pendingSubEventIds.has(eid)) return;
  const { ev, subEntry } = findEventAndSubscription(eid);
  if (!ev) return;
  if (subEntry) {
    openEventDetailModal(eid);
    return;
  }

  const optimisticStatus = ev.registration_url ? 'interested' : 'registered';
  state.pendingSubEventIds.add(eid);
  const rollback = applyOptimisticSubscription(eid, {
    status: optimisticStatus,
    role: 'participant',
  });
  showToast(
    ev.registration_url
      ? 'Đã lưu vào Quan tâm! Nhấn "Đăng ký ↗" để điền biểu mẫu.'
      : 'Đã đăng ký tham gia hoạt động!'
  );

  try {
    const res = await apiJson('/api/client/subscriptions', {
      method: 'POST',
      body: JSON.stringify({
        event_id: eid,
        role: 'participant',
        gain: ev.gain,
        fit: ev.fit,
        interested: ev.interested,
        urgency: ev.urgency,
      }),
    });
    applyDashboardPayload(res.dashboard);
  } catch (err) {
    rollback();
    showToast(err.message);
  } finally {
    state.pendingSubEventIds.delete(eid);
  }
}

function formatMilestoneDateTime(iso) {
  const d = parseIsoDate(iso);
  if (!d) return '';
  const hm = formatTimeVN(iso);
  const datePart = formatDateVN(iso);
  return hm !== '00:00' ? `${datePart} · ${hm}` : datePart;
}

function buildDetailTimelineHtml(ev) {
  const nowMs = Date.now();
  const isEnded = isClientEventEnded(ev);
  const regStart = parseIsoDate(ev?.reg_start_datetime);
  const regEnd = parseIsoDate(ev?.reg_end_datetime);
  const evStart = parseIsoDate(ev?.event_start_datetime);
  const evEnd = parseIsoDate(ev?.event_end_datetime);

  const milestones = [];
  if (regStart) {
    milestones.push({
      key: 'reg_start',
      order: 1,
      label: 'Mở đăng ký',
      ts: regStart.getTime(),
      value: formatMilestoneDateTime(ev.reg_start_datetime),
    });
  }

  if (regEnd) {
    milestones.push({
      key: 'reg_end',
      order: 2,
      label: 'Hạn đăng ký',
      ts: regEnd.getTime(),
      value: formatMilestoneDateTime(ev.reg_end_datetime),
    });
  } else {
    milestones.push({
      key: 'reg_end',
      order: 2,
      label: 'Hạn đăng ký',
      ts: null,
      value: ev?.is_open && !isEnded ? 'Mở tự do / Không giới hạn' : 'Đã đóng đăng ký',
      forceStatus: ev?.is_open && !isEnded ? 'neutral' : 'passed',
    });
  }

  if (evStart) {
    milestones.push({
      key: 'ev_start',
      order: 3,
      label: 'Bắt đầu sự kiện',
      ts: evStart.getTime(),
      value: formatMilestoneDateTime(ev.event_start_datetime),
    });
  } else {
    milestones.push({
      key: 'ev_start',
      order: 3,
      label: 'Thời gian diễn ra',
      ts: null,
      value: 'Thời gian linh hoạt',
      forceStatus: isEnded ? 'passed' : 'neutral',
    });
  }

  if (evEnd) {
    milestones.push({
      key: 'ev_end',
      order: 4,
      label: 'Kết thúc sự kiện',
      ts: evEnd.getTime(),
      value: formatMilestoneDateTime(ev.event_end_datetime),
    });
  }

  // Sort dated milestones chronologically while keeping undated ones at their natural phase order
  const dated = milestones
    .filter((m) => m.ts !== null)
    .sort((a, b) => a.ts - b.ts || a.order - b.order);
  const nextMilestone = dated.find((m) => m.ts >= nowMs) || null;

  return milestones
    .map((m) => {
      let cls = 'upcoming';
      let tagHtml = '';
      if (m.ts !== null) {
        if (m.ts < nowMs) {
          cls = 'passed';
          tagHtml = '<span class="detail-tl-tag passed">Đã qua</span>';
        } else if (nextMilestone && m.key === nextMilestone.key) {
          cls = 'next';
          tagHtml = '<span class="detail-tl-tag next">Sắp tới</span>';
        }
      } else {
        cls = m.forceStatus || 'neutral';
      }

      return `
        <li class="detail-tl-item ${cls}">
          <span class="detail-tl-track" aria-hidden="true"><span class="detail-tl-dot"></span></span>
          <span class="detail-tl-label">${escapeHtml(m.label)}</span>
          <span class="detail-tl-value">${escapeHtml(m.value)}</span>
          <span class="detail-tl-status">${tagHtml}</span>
        </li>
      `;
    })
    .join('');
}

function openEventDetailModal(eventId) {
  const { ev, subEntry } = findEventAndSubscription(eventId);
  if (!ev) return;

  state.activeDetailEventId = Number(ev.event_id);
  state.activeDetailImages = extractValidImageUrls(ev);
  state.activeDetailImageIdx = 0;
  renderDetailImageStage();

  const isEnded = isClientEventEnded(ev);
  const isRegClosed = isEnded || !ev.is_open;
  const modeInfo = resolveEventModeInfo(ev);

  document.getElementById('detailModalTitle').textContent = ev.title || 'Hoạt động';
  document.getElementById('detailModalOrg').textContent = ev.organizer || 'Nhà trường';

  const catText = ev.category ? `Mục ${ev.category}` : 'ĐRL';
  const pts = subEntry ? Number(subEntry.display_points || ev.min_credit || 0) : Number(ev.min_credit || 0);
  document.getElementById('detailModalBadge').textContent = `+${pts} điểm ĐRL · ${catText}`;

  const timelineEl = document.getElementById('detailMetaTimeline');
  if (timelineEl) timelineEl.innerHTML = buildDetailTimelineHtml(ev);

  const modeIconEl = document.getElementById('detailMetaModeIcon');
  const modeValEl = document.getElementById('detailMetaMode');
  if (modeIconEl) modeIconEl.innerHTML = modeInfo.iconSvg;
  if (modeValEl) modeValEl.textContent = modeInfo.label;

  const feeValEl = document.getElementById('detailMetaFee');
  if (feeValEl) feeValEl.textContent = String(ev.fee || '').trim() || 'Miễn phí';

  document.getElementById('detailMetaLocation').textContent =
    ev.location || (ev.is_online ? 'Trực tuyến (Online)' : 'Đang cập nhật');

  const audList = Array.isArray(ev.target_audience) && ev.target_audience.length
    ? ev.target_audience.join(', ')
    : 'Toàn thể sinh viên';
  document.getElementById('detailMetaAudience').textContent = audList;

  document.getElementById('detailAboutText').textContent =
    ev.description || 'Thông tin chi tiết về hoạt động được cập nhật tại đường dẫn chính thức của Ban tổ chức.';

  const topics = Array.isArray(ev.topic) ? ev.topic.filter(Boolean) : [];
  const formats = Array.isArray(ev.format) ? ev.format.filter(Boolean) : [];
  const chipsSec = document.getElementById('detailChipsSection');
  const chipsBox = document.getElementById('detailChipsContainer');
  if (chipsSec && chipsBox) {
    const chipsHtml = [
      ...topics.map((t) => `<span class="event-chip topic">${escapeHtml(t)}</span>`),
      ...formats.map((f) => `<span class="event-chip format">${escapeHtml(f)}</span>`),
    ].join('');
    chipsSec.hidden = !chipsHtml;
    chipsBox.innerHTML = chipsHtml;
  }

  document.getElementById('detailAwardText').textContent =
    ev.award || 'Tham gia đầy đủ thời lượng và điểm danh theo quy định của Ban tổ chức để được ghi nhận điểm rèn luyện.';

  // Role select & lifecycle quick actions
  const roleSelect = document.getElementById('detailRoleSelect');
  if (roleSelect) {
    roleSelect.value =
      subEntry?.role === 'organizer'
        ? 'host'
        : subEntry?.role === 'volunteer'
        ? 'collaborator'
        : subEntry?.role || 'participant';
    roleSelect.disabled = !subEntry && isRegClosed;
    roleSelect.onchange = () => {
      if (subEntry) {
        updateSubscriptionLifecycle(ev.event_id, null, roleSelect.value);
      }
    };
  }

  const lcBox = document.getElementById('detailLifecycleControls');
  if (lcBox) {
    if (!subEntry) {
      lcBox.innerHTML = `<span class="badge-neutral">Chưa lưu vào lịch sử</span>`;
    } else {
      const st = subEntry.status;
      const btns = [];
      if (st === 'interested') {
        btns.push(
          `<button type="button" class="btn btn-outline btn-sm" onclick="updateSubscriptionLifecycle(${ev.event_id}, 'registered')">Xác nhận đã ĐK</button>`
        );
      }
      if (st !== 'done') {
        btns.push(
          `<button type="button" class="btn btn-primary btn-sm" onclick="updateSubscriptionLifecycle(${ev.event_id}, 'done')">Đánh dấu Hoàn thành</button>`
        );
      } else {
        btns.push(`<span class="badge-mint">✓ Đã cộng điểm ĐRL</span>`);
      }
      btns.push(
        `<button type="button" class="btn btn-outline btn-sm" onclick="closeModal('detailModal'); openEvidenceModal(${ev.event_id})">Minh chứng (${subEntry.evidence_count || 0})</button>`
      );
      btns.push(
        `<button type="button" class="icon-btn danger" title="Xóa khỏi lịch sử" onclick="removeSubscription(${ev.event_id})">✕</button>`
      );
      lcBox.innerHTML = btns.join('');
    }
  }

  // Related Link Bar (prefer post_url if registration is closed; grey out registration link when closed)
  const useClosedRegOnly = isRegClosed && ev.registration_url && !ev.post_url;
  const linkUrl = isRegClosed ? ev.post_url || ev.registration_url || '' : ev.registration_url || ev.post_url || '';
  const linkSec = document.getElementById('detailRelatedLinkSection');
  const linkEl = document.getElementById('detailRelatedLink');
  const linkTxt = document.getElementById('detailRelatedLinkText');
  if (linkUrl && linkSec && linkEl && linkTxt) {
    linkSec.hidden = false;
    linkEl.href = useClosedRegOnly ? '#' : linkUrl;
    linkEl.classList.toggle('ended', Boolean(useClosedRegOnly));
    linkEl.setAttribute('aria-disabled', useClosedRegOnly ? 'true' : 'false');
    linkTxt.textContent = linkUrl.replace(/^https?:\/\//i, '').slice(0, 68);
  } else if (linkSec) {
    linkSec.hidden = true;
  }

  // Footer status & Primary CTA (grey out & lock registration when ended or past registration deadline)
  const footerNote = document.getElementById('detailFooterStatus');
  const primaryBtn = document.getElementById('detailPrimaryBtn');
  if (footerNote) {
    footerNote.textContent = subEntry
      ? `Trạng thái của bạn: ${statusLabelVN(subEntry.status)}`
      : isEnded
      ? 'Hoạt động đã kết thúc'
      : !ev.is_open
      ? 'Đã quá hạn đăng ký'
      : 'Đang mở đăng ký';
  }
  if (primaryBtn) {
    if (!subEntry) {
      primaryBtn.textContent = ev.registration_url ? 'Đăng ký tham gia ↗' : 'Đăng ký tham gia';
      primaryBtn.disabled = isRegClosed;
      primaryBtn.classList.toggle('is-disabled', isRegClosed);
      primaryBtn.setAttribute('aria-disabled', isRegClosed ? 'true' : 'false');
    } else if (ev.registration_url && subEntry.status === 'interested') {
      primaryBtn.textContent = 'Mở form đăng ký ↗';
      primaryBtn.disabled = isRegClosed;
      primaryBtn.classList.toggle('is-disabled', isRegClosed);
      primaryBtn.setAttribute('aria-disabled', isRegClosed ? 'true' : 'false');
    } else {
      primaryBtn.textContent = 'Quản lý minh chứng';
      primaryBtn.disabled = false;
      primaryBtn.classList.remove('is-disabled');
      primaryBtn.setAttribute('aria-disabled', 'false');
    }
  }

  document.getElementById('detailModal').hidden = false;
}

async function onDetailPrimaryAction() {
  const eid = Number(state.activeDetailEventId);
  if (!eid || state.pendingSubEventIds.has(eid)) return;
  const { ev, subEntry } = findEventAndSubscription(eid);
  if (!ev) return;

  const isRegClosed = isClientEventEnded(ev) || !ev.is_open;
  if (subEntry) {
    if (ev.registration_url && subEntry.status === 'interested') {
      if (isRegClosed) return;
      window.open(ev.registration_url, '_blank', 'noopener,noreferrer');
      await updateSubscriptionLifecycle(eid, 'registered');
      return;
    }
    closeModal('detailModal');
    openEvidenceModal(eid);
    return;
  }

  if (isRegClosed) return;

  const role = document.getElementById('detailRoleSelect')?.value || 'participant';
  if (ev.registration_url) {
    window.open(ev.registration_url, '_blank', 'noopener,noreferrer');
  }
  state.pendingSubEventIds.add(eid);
  const rollback = applyOptimisticSubscription(eid, { status: 'registered', role });
  showToast(
    ev.registration_url
      ? 'Đã ghi nhận đăng ký tham gia và mở biểu mẫu đăng ký!'
      : 'Đã đăng ký tham gia hoạt động!'
  );

  try {
    const res = await apiJson('/api/client/subscriptions', {
      method: 'POST',
      body: JSON.stringify({
        event_id: eid,
        role,
        status: 'registered',
        gain: ev.gain,
        fit: ev.fit,
        interested: ev.interested,
        urgency: ev.urgency,
      }),
    });
    applyDashboardPayload(res.dashboard);
    if (!document.getElementById('detailModal').hidden && state.activeDetailEventId === eid) {
      openEventDetailModal(eid);
    }
  } catch (err) {
    rollback();
    showToast(err.message);
  } finally {
    state.pendingSubEventIds.delete(eid);
  }
}

async function updateSubscriptionLifecycle(eventId, status, explicitRole = null) {
  const eid = Number(eventId);
  if (state.pendingSubEventIds.has(eid)) return;
  const { subEntry } = findEventAndSubscription(eid);
  const role = explicitRole || document.getElementById('detailRoleSelect')?.value || subEntry?.role || 'participant';
  const body = {};
  if (status) body.status = status;
  if (role) body.role = role;

  state.pendingSubEventIds.add(eid);
  const rollback = applyOptimisticSubscription(eid, {
    status: status || subEntry?.status || 'interested',
    role,
  });

  try {
    const wasDone = String(subEntry?.status || '').trim().toLowerCase() === 'done';
    const res = await apiJson(`/api/client/subscriptions/${eid}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    });
    applyDashboardPayload(res.dashboard);
    if (wasDone && status && status !== 'done') {
      invalidateDiscoverCache();
      if (state.activeTab === 'discover') {
        await loadDiscoverEvents(true);
      }
    }
    if (!document.getElementById('detailModal').hidden && state.activeDetailEventId === eid) {
      openEventDetailModal(eid);
    }
    if (status === 'done') {
      showToast('Đã xác nhận hoàn thành và cập nhật Điểm rèn luyện!');
    } else {
      showToast('Đã cập nhật trạng thái hoạt động.');
    }
  } catch (err) {
    rollback();
    showToast(err.message);
  } finally {
    state.pendingSubEventIds.delete(eid);
  }
}

async function removeSubscription(eventId, customToastMsg = null) {
  const eid = Number(eventId);
  if (state.pendingSubEventIds.has(eid)) return;
  const { subEntry } = findEventAndSubscription(eid);
  const wasDone = String(subEntry?.status || '').trim().toLowerCase() === 'done';
  state.pendingSubEventIds.add(eid);
  closeModal('detailModal');
  const rollback = applyOptimisticSubscription(eid, null);

  try {
    const res = await apiJson(`/api/client/subscriptions/${eid}`, {
      method: 'DELETE',
    });
    applyDashboardPayload(res.dashboard);
    if (wasDone) {
      invalidateDiscoverCache();
      if (state.activeTab === 'discover') {
        await loadDiscoverEvents(true);
      }
    }
    showToast(customToastMsg || (wasDone ? 'Đã xóa hoạt động khỏi lịch sử cá nhân.' : 'Đã bỏ theo dõi hoạt động.'));
  } catch (err) {
    rollback();
    showToast(err.message);
  } finally {
    state.pendingSubEventIds.delete(eid);
  }
}

/* --------------------------------------------------------------------------
   Modal 2: QUẢN LÝ MINH CHỨNG (`ui_5_modal_evidence.png`)
   -------------------------------------------------------------------------- */

function openEvidenceModal(eventId) {
  const eid = Number(eventId);
  const { ev, subEntry } = findEventAndSubscription(eid);
  if (!subEntry) {
    showToast('Hãy đăng ký hoạt động trước khi tải lên minh chứng.');
    return;
  }
  state.activeEvidenceEventId = eid;
  document.getElementById('evidenceModalActivityName').textContent = ev?.title || `Hoạt động #${eid}`;
  renderEvidenceModalList(subEntry.evidence_files || []);
  document.getElementById('evidenceUploadStatus').textContent = 'Các thay đổi được lưu tự động.';
  document.getElementById('evidenceModal').hidden = false;
}

function renderEvidenceModalList(files) {
  const badge = document.getElementById('evidenceCountBadge');
  const listEl = document.getElementById('evidenceFileList');
  const count = Array.isArray(files) ? files.length : 0;

  if (badge) {
    badge.textContent = `${count} minh chứng`;
    badge.className = count > 0 ? 'badge-mint' : 'badge-amber';
  }
  if (!listEl) return;

  if (!count) {
    listEl.innerHTML = '';
    return;
  }

  const eid = state.activeEvidenceEventId;
  listEl.innerHTML = files
    .map((f) => {
      const ftype = String(f.file_type || 'PDF').toUpperCase();
      const isPdf = ftype === 'PDF';
      const dateStr = formatDateVN(f.uploaded_at);
      const metaText = [ftype, formatBytes(f.size_bytes), dateStr ? `Tải lên ${dateStr}` : '']
        .filter(Boolean)
        .join(' · ');

      const iconSvg = isPdf
        ? `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/></svg>`
        : `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="3" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21"/></svg>`;

      return `
        <div class="evidence-file-card">
          <div class="evidence-file-left">
            <div class="file-type-box ${isPdf ? 'pdf' : 'img'}" aria-hidden="true">${iconSvg}</div>
            <div style="min-width:0;">
              <div class="evidence-filename" title="${escapeHtml(f.filename)}">${escapeHtml(f.filename)}</div>
              <div class="evidence-filemeta">${escapeHtml(metaText)}</div>
            </div>
          </div>
          <div class="hist-actions">
            ${
              f.url
                ? `<a class="icon-btn" href="${escapeHtml(f.url)}" target="_blank" rel="noopener noreferrer" title="Xem minh chứng">
                     <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>
                   </a>`
                : ''
            }
            <button type="button" class="icon-btn danger" title="Xóa minh chứng" onclick="deleteEvidenceFile(${eid}, '${escapeHtml(f.file_id)}')">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/></svg>
            </button>
          </div>
        </div>
      `;
    })
    .join('');
}

async function onEvidenceFilesSelected(fileList) {
  const eid = state.activeEvidenceEventId;
  if (!eid || !fileList || !fileList.length) return;

  const statusEl = document.getElementById('evidenceUploadStatus');
  const files = Array.from(fileList);

  for (const file of files) {
    if (file.size > 10 * 1024 * 1024) {
      showToast(`Tệp "${file.name}" vượt quá giới hạn 10 MB.`);
      continue;
    }
    if (statusEl) statusEl.textContent = `Đang tải lên "${file.name}"...`;

    try {
      const res = await fetch(
        `/api/client/subscriptions/${eid}/evidence?filename=${encodeURIComponent(file.name)}`,
        {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            'Content-Type': file.type || 'application/octet-stream',
            'ngrok-skip-browser-warning': 'true',
          },
          body: file,
        }
      );
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Không thể tải lên ${file.name}`);
      }
      applyDashboardPayload(data.dashboard);
      renderEvidenceModalList(data.evidence_files || []);
    } catch (err) {
      showToast(err.message);
    }
  }

  if (statusEl) statusEl.textContent = 'Các thay đổi được lưu tự động.';
  const input = document.getElementById('evidenceFileInput');
  if (input) input.value = '';
}

async function deleteEvidenceFile(eventId, fileId) {
  try {
    const res = await apiJson(
      `/api/client/subscriptions/${Number(eventId)}/evidence/${encodeURIComponent(fileId)}`,
      { method: 'DELETE' }
    );
    applyDashboardPayload(res.dashboard);
    renderEvidenceModalList(res.evidence_files || []);
    showToast('Đã xóa tệp minh chứng.');
  } catch (err) {
    showToast(err.message);
  }
}

function wireEvidenceDropzone() {
  const dz = document.getElementById('evidenceDropzone');
  if (!dz) return;
  ['dragenter', 'dragover'].forEach((evName) => {
    dz.addEventListener(evName, (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      dz.classList.add('dragover');
    });
  });
  ['dragleave', 'drop'].forEach((evName) => {
    dz.addEventListener(evName, (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      dz.classList.remove('dragover');
    });
  });
  dz.addEventListener('drop', (ev) => {
    const dt = ev.dataTransfer;
    if (dt && dt.files && dt.files.length) {
      onEvidenceFilesSelected(dt.files);
    }
  });
}

/* --------------------------------------------------------------------------
   Modal 3: HỒ SƠ, LỊCH (.ICS) & CHUYỂN TIẾP EMAIL (`SCH(U)` & `EML(U)`)
   -------------------------------------------------------------------------- */

function openSettingsModal(mode = 'profile') {
  closePopovers();
  state.settingsMode = mode;
  const isEmail = mode === 'email';
  const isFanpage = mode === 'fanpage';

  document.getElementById('settingsModalEyebrow').textContent = isEmail || isFanpage
    ? 'ĐÓNG GÓP DỮ LIỆU HOẠT ĐỘNG'
    : 'THIẾT LẬP CÁ NHÂN';
  document.getElementById('settingsModalTitle').textContent = isEmail
    ? 'Chuyển tiếp Email hoạt động'
    : isFanpage
    ? 'Đóng góp Fanpage Facebook'
    : 'Hồ sơ & Lịch học cá nhân';
  document.getElementById('settingsProfilePane').hidden = isEmail || isFanpage;
  document.getElementById('settingsEmailPane').hidden = !isEmail;
  const fanpagePane = document.getElementById('settingsFanpagePane');
  if (fanpagePane) fanpagePane.hidden = !isFanpage;
  document.getElementById('settingsPrimaryBtn').textContent = isEmail
    ? 'Gửi & Trích xuất sự kiện'
    : isFanpage
    ? 'Gửi Fanpage'
    : 'Lưu thiết lập';
  document.getElementById('settingsFooterMsg').textContent = '';

  if (isFanpage) {
    const statusEl = document.getElementById('clientFanpageStatusMsg');
    if (statusEl) {
      statusEl.hidden = true;
      statusEl.textContent = '';
    }
  }

  if (!isEmail && !isFanpage && state.dashboard?.user) {
    const u = state.dashboard.user;
    const uInp = document.getElementById('setUsernameInput');
    if (uInp) uInp.value = u.username || '';
    const yInp = document.getElementById('setStartYearInput');
    if (yInp) yInp.value = u.start_year || 2025;
    document.getElementById('setCoordInput').value = u.default_coordinate || '';
    document.getElementById('setTopicsInput').value = (u.preferred_topics || []).join(', ');
    document.getElementById('setFormatsInput').value = (u.preferred_formats || []).join(', ');
    refreshIcsStatusLabel();
  }

  document.getElementById('settingsModal').hidden = false;
  if (isFanpage) {
    document.getElementById('clientFanpageUrlInput')?.focus();
  }
}

function refreshIcsStatusLabel() {
  const lbl = document.getElementById('icsStatusLabel');
  if (!lbl) return;
  const savedName = localStorage.getItem(LOCAL_ICS_NAME_KEY);
  const savedText = localStorage.getItem(LOCAL_ICS_KEY);
  if (savedText) {
    lbl.textContent = `Đang áp dụng lịch: ${savedName || 'schedule.ics'} (${Math.round(savedText.length / 1024)} KB)`;
  } else {
    lbl.textContent = 'Chưa tải tệp .ics nào.';
  }
}

async function onIcsFileLoaded(files) {
  if (!files || !files.length) return;
  const file = files[0];
  const text = await file.text();
  localStorage.setItem(LOCAL_ICS_KEY, text);
  localStorage.setItem(LOCAL_ICS_NAME_KEY, file.name);
  refreshIcsStatusLabel();
  showToast(`Đã nạp thời khóa biểu "${file.name}" trên trình duyệt.`);
}

function clearLocalIcs() {
  localStorage.removeItem(LOCAL_ICS_KEY);
  localStorage.removeItem(LOCAL_ICS_NAME_KEY);
  const inp = document.getElementById('icsFileInput');
  if (inp) inp.value = '';
  refreshIcsStatusLabel();
  showToast('Đã xóa thời khóa biểu .ics cục bộ.');
}

async function submitSettingsModal() {
  const btn = document.getElementById('settingsPrimaryBtn');
  const msg = document.getElementById('settingsFooterMsg');
  if (btn) btn.disabled = true;

  try {
    if (state.settingsMode === 'fanpage') {
      await submitClientFanpage();
      return;
    }
    if (state.settingsMode === 'email') {
      const subject = document.getElementById('fwdSubjectInput').value.trim();
      const sender = document.getElementById('fwdSenderInput').value.trim();
      const content = document.getElementById('fwdBodyInput').value.trim();
      if (!content) throw new Error('Vui lòng nhập nội dung email hoạt động.');
      if (msg) msg.textContent = 'Đang trích xuất & phân loại sự kiện...';
      const res = await apiJson('/api/client/inbox', {
        method: 'POST',
        body: JSON.stringify({ subject, sender, content }),
      });
      const outcome = res.result || {};
      const action = String(outcome.status || '');
      document.getElementById('fwdSubjectInput').value = '';
      document.getElementById('fwdBodyInput').value = '';
      closeModal('settingsModal');
      if (action === 'created' || action === 'updated' || action === 'cancelled') {
        invalidateDiscoverCache();
        if (state.activeTab === 'discover') {
          await loadDiscoverEvents();
        }
        showToast(
          action === 'created'
            ? 'Đã gửi email tới Admin (ING) và trích xuất sự kiện mới!'
            : 'Đã gửi email và cập nhật thông tin sự kiện!'
        );
      } else if (outcome.is_duplicate || action === 'duplicate' || action === 'skipped_seen') {
        showToast('Email này đã tồn tại trong hộp thư hệ thống.');
      } else {
        showToast('Đã chuyển email tới hộp thư Admin (nội dung không phải sự kiện ĐRL mới).');
      }
    } else {
      const usernameEl = document.getElementById('setUsernameInput');
      const username = usernameEl ? usernameEl.value.trim() : '';
      if (!username) {
        throw new Error('Vui lòng nhập tên người dùng.');
      }
      const startYearEl = document.getElementById('setStartYearInput');
      const start_year = startYearEl ? parseInt(startYearEl.value, 10) : NaN;
      if (!Number.isInteger(start_year) || start_year < 2000 || start_year > 2100) {
        throw new Error('Năm nhập học phải từ 2000 đến 2100.');
      }
      const default_coordinate = document.getElementById('setCoordInput').value.trim();
      const preferred_topics = document
        .getElementById('setTopicsInput')
        .value.split(',')
        .map((s) => s.trim())
        .filter(Boolean);
      const preferred_formats = document
        .getElementById('setFormatsInput')
        .value.split(',')
        .map((s) => s.trim())
        .filter(Boolean);

      const dash = await apiJson('/api/client/profile', {
        method: 'PATCH',
        body: JSON.stringify({ username, start_year, default_coordinate, preferred_topics, preferred_formats }),
      });
      applyDashboardPayload(dash);
      closeModal('settingsModal');
      if (state.activeTab === 'discover') {
        await loadDiscoverEvents();
      }
      showToast('Đã cập nhật hồ sơ cá nhân.');
    }
  } catch (err) {
    if (msg) msg.textContent = err.message;
    showToast(err.message);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function setEmailSyncButtonsDisabled(provider, disabled) {
  document.querySelectorAll(`[data-sync-btn="${provider}"]`).forEach((btn) => {
    btn.disabled = disabled;
    btn.setAttribute('aria-busy', disabled ? 'true' : 'false');
  });
}

async function syncGmailEvents() {
  setEmailSyncButtonsDisabled('gmail', true);
  try {
    const resp = await fetch('/api/client/sync-gmail', {
      method: 'POST',
      credentials: 'same-origin',
    });
    const data = await resp.json().catch(() => ({}));
    if (resp.status === 403 && data.connect_url) {
      window.location.href = data.connect_url;
      return;
    }
    if (!resp.ok) {
      throw new Error(data.detail || `Lỗi HTTP ${resp.status}`);
    }
    const created = Number(data.created || 0);
    const updated = Number(data.updated || 0);
    const cancelled = Number(data.cancelled || 0);
    if (created + updated + cancelled > 0) {
      invalidateDiscoverCache();
      if (state.activeTab === 'discover') {
        await loadDiscoverEvents();
      }
    }
    showToast(
      `Gmail: quét ${data.fetched || 0} thư, hợp lệ ${data.verified || 0}, mới ${created}, cập nhật ${updated}.`
    );
  } catch (err) {
    showToast(err.message || 'Không thể đồng bộ Gmail.');
  } finally {
    setEmailSyncButtonsDisabled('gmail', false);
  }
}

let _outlookPollTimer = null;
let _outlookFlowInfo = null;
let _outlookPopupWin = null;

function closeOutlookPopup() {
  if (_outlookPopupWin && !_outlookPopupWin.closed) {
    try {
      _outlookPopupWin.close();
    } catch (_) {}
  }
  _outlookPopupWin = null;
}

function closeOutlookModal() {
  if (_outlookPollTimer) {
    clearInterval(_outlookPollTimer);
    _outlookPollTimer = null;
  }
  closeOutlookPopup();
  const modal = document.getElementById('outlookModal');
  if (modal) modal.hidden = true;
}

function openOutlookVerification() {
  if (!_outlookFlowInfo) return;
  const targetUrl = _outlookFlowInfo.verification_uri || 'https://microsoft.com/devicelogin';
  const w = 480;
  const h = 640;
  const dualScreenLeft = window.screenLeft !== undefined ? window.screenLeft : window.screenX || 0;
  const dualScreenTop = window.screenTop !== undefined ? window.screenTop : window.screenY || 0;
  const outerW = window.outerWidth || document.documentElement.clientWidth || screen.width;
  const outerH = window.outerHeight || document.documentElement.clientHeight || screen.height;
  const left = Math.max(0, Math.round(dualScreenLeft + (outerW - w) / 2));
  const top = Math.max(0, Math.round(dualScreenTop + (outerH - h) / 2));
  const features = `popup=yes,width=${w},height=${h},left=${left},top=${top},menubar=no,toolbar=no,location=yes,status=no,resizable=yes,scrollbars=yes`;

  closeOutlookPopup();
  _outlookPopupWin = window.open(targetUrl, 'outlookDeviceLogin', features);
  if (_outlookPopupWin && typeof _outlookPopupWin.focus === 'function') {
    _outlookPopupWin.focus();
  }

  const code = _outlookFlowInfo.user_code;
  if (!_outlookPopupWin) {
    showToast('Trình duyệt đang chặn cửa sổ bật lên (pop-up). Hãy cho phép pop-up hoặc mở microsoft.com/devicelogin.');
    return;
  }

  if (navigator.clipboard && code) {
    navigator.clipboard
      .writeText(code)
      .then(() => {
        showToast(`Đã copy mã ${code} — hãy dán vào cửa sổ Microsoft vừa mở.`);
      })
      .catch(() => {});
  }
}

async function runOutlookSyncRequest() {
  const resp = await fetch('/api/client/sync-outlook', {
    method: 'POST',
    credentials: 'same-origin',
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw { status: resp.status, data };
  }
  const created = Number(data.created || 0);
  const updated = Number(data.updated || 0);
  const cancelled = Number(data.cancelled || 0);
  if (created + updated + cancelled > 0) {
    invalidateDiscoverCache();
    if (state.activeTab === 'discover') {
      await loadDiscoverEvents();
    }
  }
  showToast(
    `Outlook: quét ${data.fetched || 0} thư, hợp lệ ${data.verified || 0}, mới ${created}, cập nhật ${updated}.`
  );
}

async function startOutlookDeviceFlow() {
  const modal = document.getElementById('outlookModal');
  const codeEl = document.getElementById('outlookUserCode');
  const statusEl = document.getElementById('outlookPollStatus');
  if (_outlookPollTimer) {
    clearInterval(_outlookPollTimer);
    _outlookPollTimer = null;
  }

  const resp = await fetch('/api/client/outlook/device-start', {
    method: 'POST',
    credentials: 'same-origin',
  });
  const flow = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(flow.detail || `Lỗi khởi tạo Outlook (${resp.status})`);
  }

  _outlookFlowInfo = flow;
  if (codeEl) codeEl.textContent = flow.user_code || '--------';
  if (statusEl) statusEl.textContent = 'Đang chờ bạn xác nhận đăng nhập trên Microsoft...';
  if (modal) modal.hidden = false;

  const pollMs = Math.max(3000, Number(flow.interval || 4) * 1000);
  _outlookPollTimer = setInterval(async () => {
    try {
      const pollResp = await fetch('/api/client/outlook/device-poll', {
        method: 'POST',
        credentials: 'same-origin',
      });
      const pollData = await pollResp.json().catch(() => ({}));
      if (pollData.status === 'connected') {
        closeOutlookModal();
        showToast('Đã kết nối Outlook! Đang đồng bộ email...');
        await runOutlookSyncRequest();
      } else if (pollData.status && pollData.status !== 'pending') {
        if (statusEl) statusEl.textContent = `Đăng nhập chưa hoàn tất (${pollData.status}).`;
        clearInterval(_outlookPollTimer);
        _outlookPollTimer = null;
      }
    } catch (_) {}
  }, pollMs);
}

async function syncOutlookEvents() {
  setEmailSyncButtonsDisabled('outlook', true);
  try {
    await runOutlookSyncRequest();
  } catch (err) {
    if (err && err.status === 403) {
      try {
        await startOutlookDeviceFlow();
      } catch (startErr) {
        showToast(startErr.message || 'Không thể kết nối Outlook.');
      }
    } else {
      const msg = (err && err.data && err.data.detail) || (err && err.message) || 'Không thể đồng bộ Outlook.';
      showToast(msg);
    }
  } finally {
    setEmailSyncButtonsDisabled('outlook', false);
  }
}

async function submitClientFanpage() {
  const urlInput = document.getElementById('clientFanpageUrlInput');
  const nameInput = document.getElementById('clientFanpageNameInput');
  const btn = document.getElementById('settingsPrimaryBtn') || document.getElementById('clientFanpageSubmitBtn');
  const statusEl = document.getElementById('clientFanpageStatusMsg');

  const url = (urlInput?.value || '').trim();
  const name = (nameInput?.value || '').trim();

  const showFanpageStatus = (text, kind) => {
    if (!statusEl) return;
    statusEl.textContent = text;
    statusEl.className = `fanpage-submit-status ${kind}`;
    statusEl.hidden = false;
  };

  if (!url) {
    showFanpageStatus('Vui lòng nhập đường dẫn Fanpage Facebook.', 'status-error');
    urlInput?.focus();
    return;
  }

  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Đang gửi...';
  }
  try {
    const res = await apiJson('/api/client/fanpages', {
      method: 'POST',
      body: JSON.stringify({ url, name: name || null }),
    });
    if (res.already_exists || !res.created) {
      const msg = res.message || 'Fanpage này đã tồn tại trong hệ thống.';
      showFanpageStatus(msg, 'status-exists');
      showToast(msg);
    } else {
      const msg = res.message || 'Đã thêm Fanpage mới và gửi tới Admin (ING)!';
      showFanpageStatus(msg, 'status-new');
      showToast(msg);
      if (urlInput) urlInput.value = '';
      if (nameInput) nameInput.value = '';
    }
  } catch (err) {
    const errMsg = err.message || 'Không thể gửi đường dẫn Fanpage.';
    showFanpageStatus(errMsg, 'status-error');
    showToast(errMsg);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = 'Gửi Fanpage';
    }
  }
}

async function logoutStudent() {
  clearClientCache();
  try {
    await apiJson('/api/auth/logout', { method: 'POST' });
  } catch (_) {}
  window.location.href = '/login';
}

/* --------------------------------------------------------------------------
   Bootstrap
   -------------------------------------------------------------------------- */

async function bootstrapClientApp() {
  const initialTab = _resolveClientTabFromPath();
  _applyActiveTabUi(initialTab);
  wireEvidenceDropzone();

  // 1) Paint instantly from the tab-session cache (if any) ...
  const cachedDash = cacheRead(CACHE_DASH_KEY);
  const cachedDiscover = cacheRead(CACHE_DISCOVER_KEY);
  if (cachedDash && cachedDash.data) applyDashboardPayload(cachedDash.data, true);
  if (cachedDiscover && cachedDiscover.data) {
    const isEnvelope =
      !Array.isArray(cachedDiscover.data) &&
      typeof cachedDiscover.data === 'object' &&
      Array.isArray(cachedDiscover.data.events);
    if (isEnvelope) {
      const cachedIncludeEnded = Boolean(cachedDiscover.data.include_ended);
      if (cachedIncludeEnded === Boolean(state.includeEnded)) {
        state.discoverLoadedAt = cachedDiscover.at || 0;
        state.discoverLoadedIncludeEnded = cachedIncludeEnded;
        applyDiscoverEvents(cachedDiscover.data.events);
      } else if (cachedIncludeEnded && !state.includeEnded) {
        // Cached superset includes ended events; paint filtered active subset while marking stale for clean sync
        applyDiscoverEvents(cachedDiscover.data.events);
      }
    }
  }

  // 2) ... and only refetch what is stale (also refetch if cached dashboard predates `upcoming_3days`).
  try {
    const dashFresh =
      cachedDash &&
      Boolean(cachedDash.data?.upcoming_3days) &&
      Boolean(cachedDash.data?.pet_state) &&
      Date.now() - (cachedDash.at || 0) < DASH_FRESH_MS;
    if (!dashFresh) {
      const dash = await apiJson('/api/client/dashboard', { method: 'GET' });
      applyDashboardPayload(dash);
    }
    if (initialTab === 'discover') {
      await ensureDiscoverLoaded();
    } else if (initialTab === 'following') {
      renderFollowingTab();
    } else if (initialTab === 'plan') {
      ensurePlanInit();
    } else if (initialTab === 'summary') {
      await ensureSummaryLoaded();
    }
  } catch (err) {
    showToast(err.message || 'Không thể tải dữ liệu bảng điều khiển.');
  }
}

window.addEventListener('DOMContentLoaded', bootstrapClientApp);

/* --------------------------------------------------------------------------
   Tab 4: KẾ HOẠCH TUẦN (`POST /api/recommendation/plan`)
   -------------------------------------------------------------------------- */
function ensurePlanInit() {
  const input = document.getElementById('planWeekStart');
  if (input && !input.value) {
    const now = new Date();
    const day = now.getDay();
    const diff = day === 0 ? -6 : 1 - day; // Monday of current week
    const monday = new Date(now.getFullYear(), now.getMonth(), now.getDate() + diff);
    const yyyy = monday.getFullYear();
    const mm = String(monday.getMonth() + 1).padStart(2, '0');
    const dd = String(monday.getDate()).padStart(2, '0');
    input.value = `${yyyy}-${mm}-${dd}`;
  }
}

async function loadWeeklyPlan() {
  ensurePlanInit();
  const btn = document.getElementById('planRunBtn');
  const container = document.getElementById('planContent');
  if (!container) return;

  const weekStart = document.getElementById('planWeekStart')?.value || '';
  const weeklyTargetRaw = document.getElementById('planWeeklyTarget')?.value;
  const mode = document.getElementById('planMode')?.value || 'balanced';
  const maxCore = Number(document.getElementById('planMaxCore')?.value || 4);
  const maxOpt = Number(document.getElementById('planMaxOpt')?.value || 2);
  const budgetRaw = document.getElementById('planMaxBudget')?.value;

  const planner = {
    mode,
    max_events_k: maxCore,
    max_optional_k: maxOpt,
  };
  if (weekStart) planner.week_start = weekStart;
  if (weeklyTargetRaw !== '' && weeklyTargetRaw !== null && weeklyTargetRaw !== undefined) {
    planner.weekly_target = Number(weeklyTargetRaw);
  }
  if (budgetRaw !== '' && budgetRaw !== null && budgetRaw !== undefined) {
    planner.max_budget_vnd = Number(budgetRaw);
  }

  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Đang lập kế hoạch...';
  }
  container.innerHTML = '<div class="card" style="padding:28px; text-align:center; color:var(--text-muted);">Đang tính toán lịch gợi ý...</div>';

  try {
    const data = await apiJson('/api/recommendation/plan', {
      method: 'POST',
      body: JSON.stringify({ use_db_user: true, planner }),
    });
    renderWeeklyPlan(data?.planner_result || {});
  } catch (err) {
    container.innerHTML = `<div class="card" style="padding:20px; color:var(--danger);">Không thể lập kế hoạch: ${escapeHtml(err.message || 'Lỗi không xác định')}</div>`;
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = 'Lập kế hoạch';
    }
  }
}

async function openPlanEventDetail(eventId) {
  await ensureDiscoverLoaded();
  openEventDetailModal(Number(eventId));
}

function renderWeeklyPlan(plan) {
  const container = document.getElementById('planContent');
  if (!container) return;

  if (!plan || plan.status === 'empty_pool') {
    container.innerHTML = '<div class="card" style="padding:28px; text-align:center; color:var(--text-muted);">Không có hoạt động phù hợp trong tuần đã chọn.</div>';
    return;
  }

  const core = Array.isArray(plan.core_events) ? plan.core_events : [];
  const opt = Array.isArray(plan.optional_events) ? plan.optional_events : [];
  const flex = Array.isArray(plan.flexible_events) ? plan.flexible_events : [];
  const grid = plan.session_grid || {};
  const eventById = {};
  [...core, ...opt, ...flex].forEach((ev) => {
    if (ev && ev.event_id) eventById[ev.event_id] = ev;
  });

  const corePts = Number(plan.core_points ?? plan.max_achievable_points ?? 0);
  const totalPts = Number(plan.total_points ?? corePts);
  const targetPts = Number(plan.target_points ?? 0);
  const statusOk = plan.status === 'optimal' || plan.is_target_feasible;
  const statusText = statusOk ? 'Đạt mục tiêu' : 'Chưa đủ mục tiêu';
  const statusBg = statusOk ? 'var(--mint-bg, #dcfce7)' : 'var(--amber-bg, #fef3c7)';
  const statusColor = statusOk ? 'var(--mint-text, #166534)' : 'var(--amber-text, #92400e)';

  // 7x3 weekly grid: session_grid is keyed by YYYY-MM-DD -> { morning, afternoon, evening }
  const dayNames = ['T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'CN'];
  const dateKeys = Object.keys(grid).sort().slice(0, 7);
  const sessions = [
    { key: 'morning', label: 'Sáng' },
    { key: 'afternoon', label: 'Chiều' },
    { key: 'evening', label: 'Tối' },
  ];
  const gridRows = sessions.map((s) => {
    const cells = (dateKeys.length ? dateKeys : dayNames).map((dk) => {
      const slot = grid[dk]?.[s.key] || null;
      if (!slot) return '<td style="padding:8px; border:1px solid var(--border, #e2e8f0); text-align:center; color:var(--text-muted);">—</td>';
      const ev = eventById[slot.event_id] || slot;
      const isOpt = slot.tier === 'optional' || ev.tier === 'optional' || ev.is_optional;
      const borderStyle = isOpt ? '1px dashed #94a3b8' : '1px solid #0d9488';
      const bg = isOpt ? '#f8fafc' : '#f0fdfa';
      const crit = ev.parent_group_id || ev.criterion || '';
      const pts = Number(ev.expected_points ?? ev.marginal_effective_points ?? ev.points ?? 0);
      return `<td style="padding:6px; border:1px solid var(--border, #e2e8f0); vertical-align:top;">
        <div style="padding:6px 8px; border-radius:6px; border:${borderStyle}; background:${bg}; font-size:12px;">
          <div style="font-weight:600; color:#0f766e;">${escapeHtml(crit)} +${pts}đ</div>
          <div style="margin-top:2px; line-height:1.3;">${escapeHtml(ev.title || ev.name || slot.event_id || '')}</div>
        </div>
      </td>`;
    }).join('');
    return `<tr><td style="padding:8px; border:1px solid var(--border, #e2e8f0); font-weight:600; white-space:nowrap;">${s.label}</td>${cells}</tr>`;
  }).join('');

  const renderEventCard = (ev, isOpt) => {
    const pts = Number(ev.expected_points ?? ev.marginal_effective_points ?? ev.points ?? ev.drl_points ?? 0);
    const fee = Number(ev.fee_vnd || ev.cost_vnd || 0);
    const crit = ev.parent_group_id || ev.criterion || '';
    const badge = isOpt ? 'Optional' : 'Core';
    const badgeBg = isOpt ? '#f1f5f9' : '#ccfbf1';
    const badgeColor = isOpt ? '#475569' : '#0f766e';
    const timeStr = ev.time_label || (ev.start_datetime ? new Date(ev.start_datetime).toLocaleString('vi-VN', { weekday: 'short', day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '');
    const numericId = String(ev.event_id || '').replace(/^db_/, '');
    return `<div class="card" style="padding:14px 16px; margin-bottom:10px; display:flex; justify-content:space-between; align-items:flex-start; gap:12px;${numericId ? ' cursor:pointer;' : ''}"${numericId ? ` onclick="openPlanEventDetail('${escapeHtml(numericId)}')"` : ''}>
      <div>
        <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin-bottom:4px;">
          <span style="font-size:11px; font-weight:600; padding:2px 8px; border-radius:999px; background:${badgeBg}; color:${badgeColor};">${badge}</span>
          ${crit ? `<span style="font-size:12px; font-weight:600; color:var(--text-muted);">${escapeHtml(crit)}</span>` : ''}
          ${ev.is_online_flexible || ev.online_mode === 'online' ? '<span style="font-size:11px; padding:2px 6px; border-radius:4px; background:#e0f2fe; color:#0369a1;">Online</span>' : ''}
        </div>
        <div style="font-weight:600; font-size:14px;">${escapeHtml(ev.title || ev.name || 'Hoạt động')}</div>
        <div style="font-size:12px; color:var(--text-muted); margin-top:4px;">
          ${timeStr ? `${escapeHtml(timeStr)} · ` : ''}${ev.location ? `${escapeHtml(ev.location)} · ` : ''}${fee > 0 ? `${fee.toLocaleString('vi-VN')}đ` : 'Miễn phí'}
        </div>
      </div>
      <div style="font-weight:700; color:#0f766e; white-space:nowrap;">+${pts}đ</div>
    </div>`;
  };

  container.innerHTML = `
    <div class="card" style="padding:16px 20px; margin-bottom:16px;">
      <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin-bottom:12px;">
        <div style="font-weight:700; font-size:16px;">Tuần ${escapeHtml(plan.week_start || '')} → ${escapeHtml(plan.week_end || '')}</div>
        <span style="font-size:12px; font-weight:600; padding:4px 10px; border-radius:999px; background:${statusBg}; color:${statusColor};">${statusText}</span>
      </div>
      <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(150px, 1fr)); gap:12px;">
        <div><div style="font-size:12px; color:var(--text-muted);">Điểm Core</div><div style="font-size:18px; font-weight:700;">+${corePts}đ ${targetPts > 0 ? `<span style="font-size:13px; font-weight:400; color:var(--text-muted);">/ ${targetPts}đ</span>` : ''}</div></div>
        <div><div style="font-size:12px; color:var(--text-muted);">Tổng (Core + Optional)</div><div style="font-size:18px; font-weight:700;">+${totalPts}đ</div></div>
        <div><div style="font-size:12px; color:var(--text-muted);">Số hoạt động</div><div style="font-size:18px; font-weight:700;">${core.length} Core + ${opt.length} Opt</div></div>
      </div>
    </div>

    <div class="card" style="padding:16px 20px; margin-bottom:16px; overflow-x:auto;">
      <div style="font-weight:700; margin-bottom:10px;">Lịch cố định trong tuần</div>
      <table style="width:100%; table-layout:fixed; border-collapse:collapse; font-size:13px;">
        <thead>
          <tr>
            <th style="padding:8px; border:1px solid var(--border, #e2e8f0); text-align:left;">Buổi</th>
            ${dayNames.map((d) => `<th style="padding:8px; border:1px solid var(--border, #e2e8f0); text-align:center;">${d}</th>`).join('')}
          </tr>
        </thead>
        <tbody>${gridRows}</tbody>
      </table>
    </div>

    ${flex.length ? `<div class="card" style="padding:16px 20px; margin-bottom:16px;">
      <div style="font-weight:700; margin-bottom:10px;">Hoạt động linh hoạt (${flex.length})</div>
      ${flex.map((ev) => renderEventCard(ev, Boolean(ev.is_optional))).join('')}
    </div>` : ''}

    <div>
      <div style="font-weight:700; margin-bottom:10px;">Danh sách hoạt động đề xuất (${core.length + opt.length})</div>
      ${core.map((ev) => renderEventCard(ev, false)).join('')}
      ${opt.map((ev) => renderEventCard(ev, true)).join('')}
    </div>
  `;
}

/* ==========================================================================
   Tab 5: TỔNG KẾT HỌC KỲ (`GET/PUT /api/client/semester-summary`)
   HCMUS 1028/QĐ-KHTN-CTSV live calculator + auto-save + Sticky Scoreboard
   ========================================================================== */

const SUMMARY_CAT_META = [
  { idx: 0, category: 1, title: 'Mục 1 · Học tập', color: 'var(--cat-1)' },
  { idx: 1, category: 2, title: 'Mục 2 · Nội quy, quy chế', color: 'var(--cat-2)' },
  { idx: 2, category: 3, title: 'Mục 3 · Hoạt động CT-XH', color: 'var(--cat-3)' },
  { idx: 3, category: 4, title: 'Mục 4 · Công dân, cộng đồng', color: 'var(--cat-4)' },
  { idx: 4, category: 5, title: 'Mục 5 · Khuyến khích', color: 'var(--cat-5)' },
];

const SUMMARY_RANK_BANDS = [
  { code: 'XUAT_SAC', label: 'Xuất sắc', min: 90, css: 'rank-xuat_sac' },
  { code: 'TOT', label: 'Tốt', min: 80, css: 'rank-tot' },
  { code: 'KHA', label: 'Khá', min: 65, css: 'rank-kha' },
  { code: 'TRUNG_BINH', label: 'Trung bình', min: 50, css: 'rank-trung_binh' },
  { code: 'YEU', label: 'Yếu', min: 35, css: 'rank-yeu' },
  { code: 'KEM', label: 'Kém', min: 0, css: 'rank-kem' },
];

function _defaultSummaryForm() {
  return {
    gpa_scale: '10',
    gpa: null,
    prev_gpa: null,
    maintained_excellent: false,
    no_academic_violation: true,
    no_university_rule_violation: true,
    completed_course_evaluation: true,
    no_law_violation: true,
    class_exec_completed: false,
    union_party_excellent: false,
    policy_hardship_scholarship: false,
    policy_orphan_both: false,
    policy_disabled: false,
    policy_poor_household: false,
    policy_tuition_exemption: false,
    residence_declared: true,
    civic_week_status: 'completed',
    discipline_level: 'none',
    missed_surveys_count: 0,
    failed_official_duty_count: 0,
    violation_notes: '',
    external_activities: [],
  };
}

const summaryState = {
  semester: null,
  status: 'unsaved',
  submittedAt: null,
  updatedAt: null,
  maxCaps: [30, 20, 25, 25, 30],
  autoCredits: [0, 0, 0, 0, 0],
  completedEvents: [],
  form: _defaultSummaryForm(),
  syncedListOpen: false,
  displayedScore: 0,
  scoreAnimFrame: null,
  autosaveTimer: null,
  saving: false,
  loadedSemester: null,
};

function _summaryLocalKey(semester) {
  const uid = state.dashboard?.user?.user_id || 'anon';
  return `nole_drl_sem_summary_v1_${uid}_${semester}`;
}

function _readSummaryLocalDraft(semester) {
  try {
    const raw = localStorage.getItem(_summaryLocalKey(semester));
    return raw ? JSON.parse(raw) : null;
  } catch (_) {
    return null;
  }
}

function _writeSummaryLocalDraft(semester, form) {
  try {
    const now = new Date();
    localStorage.setItem(
      _summaryLocalKey(semester),
      JSON.stringify({ savedAt: now.toISOString(), form }),
    );
    const label = document.getElementById('summaryAutosaveLabel');
    if (label) {
      label.textContent = `Đã lưu nháp cục bộ lúc ${pad2(now.getHours())}:${pad2(now.getMinutes())}`;
    }
  } catch (_) {}
}

function _clearSummaryLocalDraft(semester) {
  try {
    localStorage.removeItem(_summaryLocalKey(semester));
  } catch (_) {}
}

function _scheduleSummaryAutosave() {
  if (!summaryState.semester) return;
  if (summaryState.autosaveTimer) clearTimeout(summaryState.autosaveTimer);
  summaryState.autosaveTimer = setTimeout(() => {
    _writeSummaryLocalDraft(summaryState.semester, summaryState.form);
  }, 450);
}

function _parseOptionalNum(val, maxVal) {
  if (val === null || val === undefined || String(val).trim() === '') return null;
  const n = Number(String(val).trim().replace(',', '.'));
  if (!Number.isFinite(n)) return null;
  return Math.round(Math.max(0, Math.min(maxVal, n)) * 100) / 100;
}

function _gpa10FromForm(val, scale) {
  if (val === null || val === undefined) return null;
  return scale === '4'
    ? Math.round(Math.min(10, Math.max(0, val * 2.5)) * 100) / 100
    : Math.round(Math.min(10, Math.max(0, val)) * 100) / 100;
}

function _scoreGpa12(gpa10) {
  if (gpa10 === null || gpa10 < 5.0) return 0;
  if (gpa10 < 6.5) return 5;
  if (gpa10 < 8.0) return 7;
  if (gpa10 < 9.0) return 10;
  return 15;
}

function _scoreDelta14(delta10) {
  if (delta10 === null || delta10 < 0.1) return 0;
  if (delta10 < 0.2) return 2;
  if (delta10 < 0.4) return 4;
  if (delta10 < 0.6) return 6;
  if (delta10 < 0.8) return 8;
  return 10;
}

function computeSummaryClientSide(form, autoCredits, maxCaps) {
  const selfCredits = [0, 0, 0, 0, 0];
  const extCredits = [0, 0, 0, 0, 0];
  const warnings = [];

  const gpa10 = _gpa10FromForm(form.gpa, form.gpa_scale);
  const prevGpa10 = _gpa10FromForm(form.prev_gpa, form.gpa_scale);
  const gpaDelta10 =
    gpa10 !== null && prevGpa10 !== null ? Math.round((gpa10 - prevGpa10) * 100) / 100 : null;

  if (form.no_academic_violation) {
    selfCredits[0] += 15;
  } else {
    warnings.push({
      severity: 'warning',
      message: 'Vi phạm quy chế đào tạo/thi cử: không được cộng +15đ Mục 1.1.',
    });
  }

  const gpaPts = _scoreGpa12(gpa10);
  selfCredits[0] += gpaPts;
  if (form.maintained_excellent) selfCredits[0] += 5;
  const deltaPts = _scoreDelta14(gpaDelta10);
  selfCredits[0] += deltaPts;

  if (form.no_university_rule_violation) {
    selfCredits[1] += 15;
  } else {
    warnings.push({
      severity: 'warning',
      message: 'Vi phạm nội quy nhà trường: không được cộng +15đ Mục 2.1.',
    });
  }

  if (form.completed_course_evaluation) {
    selfCredits[1] += 5;
  } else {
    warnings.push({
      severity: 'info',
      message: 'Chưa đánh giá >50% số môn học (không cộng +5đ Mục 2.2).',
    });
  }

  if (form.no_law_violation) {
    selfCredits[3] += 10;
  } else {
    warnings.push({
      severity: 'danger',
      message: 'Có vi phạm pháp luật: không được cộng +10đ Mục 4.1. Vui lòng ghi rõ giải trình.',
    });
  }
  if (form.class_exec_completed) selfCredits[3] += 10;
  if (form.union_party_excellent) selfCredits[3] += 10;

  if (form.policy_hardship_scholarship) selfCredits[4] += 10;
  if (form.policy_orphan_both) selfCredits[4] += 20;
  if (form.policy_disabled) selfCredits[4] += 10;
  if (form.policy_poor_household) selfCredits[4] += 10;
  const has58to10 =
    form.policy_orphan_both || form.policy_disabled || form.policy_poor_household;
  if (form.policy_tuition_exemption && !has58to10) {
    selfCredits[4] += 10;
  } else if (form.policy_tuition_exemption && has58to10) {
    warnings.push({
      severity: 'info',
      message: 'Mục 5.11 không cộng dồn khi đã chọn Mục 5.8, 5.9 hoặc 5.10.',
    });
  }

  (form.external_activities || []).forEach((item) => {
    const idx = Math.max(0, Math.min(4, Number(item.category || 3) - 1));
    extCredits[idx] += Math.max(0, Number(item.points || 0));
  });

  let deductionPoints = 0;
  const missedSurveys = Math.max(0, Math.min(10, Number(form.missed_surveys_count || 0)));
  if (missedSurveys > 0) deductionPoints -= 5 * missedSurveys;
  if (!form.residence_declared) {
    deductionPoints -= 15;
    warnings.push({
      severity: 'danger',
      message: 'Chưa khai báo ngoại trú/tạm trú bị trừ 15đ (Mục 6.2).',
    });
  }
  const failedDuty = Math.max(0, Math.min(10, Number(form.failed_official_duty_count || 0)));
  if (failedDuty > 0) deductionPoints -= 5 * failedDuty;

  if (form.civic_week_status === 'failed_reflection') {
    deductionPoints -= 10;
    warnings.push({
      severity: 'warning',
      message: 'Thiếu bài thu hoạch / chưa đạt Tuần SHCD bị trừ 10đ (Mục 6.4).',
    });
  } else if (form.civic_week_status === 'missed') {
    deductionPoints -= 20;
    warnings.push({
      severity: 'danger',
      message: 'Vắng buổi bắt buộc Tuần SHCD bị trừ 20đ (Mục 6.4).',
    });
  }

  let article8CapScore = null;
  let article8CapReason = null;
  if (form.discipline_level === 'reprimand') {
    deductionPoints -= 10;
    article8CapScore = 79;
    article8CapReason =
      'Điều 8 Quy chế 1028: Kỷ luật mức Khiển trách — xếp loại tối đa Khá (trần 79 điểm).';
    warnings.push({ severity: 'danger', message: article8CapReason });
  } else if (form.discipline_level === 'warning') {
    deductionPoints -= 20;
    article8CapScore = 64;
    article8CapReason =
      'Điều 8 Quy chế 1028: Kỷ luật mức Cảnh cáo — xếp loại tối đa Trung bình (trần 64 điểm).';
    warnings.push({ severity: 'danger', message: article8CapReason });
  }

  const rawCredits = [0, 1, 2, 3, 4].map(
    (i) => (autoCredits[i] || 0) + selfCredits[i] + extCredits[i],
  );
  const cappedCredits = [0, 1, 2, 3, 4].map((i) =>
    Math.min(maxCaps[i] || 20, Math.max(0, rawCredits[i])),
  );
  const positiveSubtotal = cappedCredits.reduce((a, b) => a + b, 0);
  const rawTotal = Math.max(0, Math.min(100, positiveSubtotal + deductionPoints));

  let totalScore = rawTotal;
  let article8CapApplied = false;
  if (article8CapScore !== null && totalScore > article8CapScore) {
    totalScore = article8CapScore;
    article8CapApplied = true;
  }

  const rankBand =
    SUMMARY_RANK_BANDS.find((b) => totalScore >= b.min) || SUMMARY_RANK_BANDS[5];

  const ceiling = article8CapScore !== null ? article8CapScore : 100;
  let nextRank = null;
  for (let i = SUMMARY_RANK_BANDS.length - 1; i >= 0; i -= 1) {
    const b = SUMMARY_RANK_BANDS[i];
    if (b.min > totalScore && b.min <= ceiling) {
      nextRank = { ...b, pointsNeeded: b.min - totalScore };
      break;
    }
  }

  const hasAnyViolation =
    !form.no_academic_violation ||
    !form.no_university_rule_violation ||
    !form.no_law_violation ||
    !form.residence_declared ||
    form.civic_week_status !== 'completed' ||
    form.discipline_level !== 'none' ||
    missedSurveys > 0 ||
    failedDuty > 0;

  return {
    gpa10,
    prevGpa10,
    gpaDelta10,
    gpaPts,
    deltaPts,
    has58to10,
    selfCredits,
    extCredits,
    rawCredits,
    cappedCredits,
    deductionPoints,
    rawTotal,
    totalScore,
    article8CapScore,
    article8CapReason,
    article8CapApplied,
    rankBand,
    nextRank,
    warnings,
    hasAnyViolation,
  };
}

async function ensureSummaryLoaded(forceSemester) {
  const sel = document.getElementById('summarySemesterSelect');
  const sem = forceSemester || (sel && sel.value) || state.semesters[0] || 'HK1, 26-27';
  if (sel && sel.value !== sem && Array.from(sel.options).some((o) => o.value === sem)) {
    sel.value = sem;
  }
  try {
    const data = await apiJson(
      `/api/client/semester-summary?semester=${encodeURIComponent(sem)}`,
      { method: 'GET' },
    );
    if (Array.isArray(data.semesters) && data.semesters.length) {
      syncSemesterDropdownOptions(data.semesters);
      if (sel) sel.value = data.semester;
    }
    summaryState.semester = data.semester;
    summaryState.loadedSemester = data.semester;
    summaryState.status = data.status || 'unsaved';
    summaryState.submittedAt = data.submitted_at || null;
    summaryState.updatedAt = data.updated_at || null;
    summaryState.completedEvents = Array.isArray(data.completed_events)
      ? data.completed_events
      : [];
    summaryState.autoCredits = Array.isArray(data.computed?.auto_credits)
      ? data.computed.auto_credits
      : [0, 0, 0, 0, 0];
    summaryState.maxCaps = Array.isArray(data.computed?.max_caps)
      ? data.computed.max_caps
      : [30, 20, 25, 25, 30];

    let initialForm = {
      ..._defaultSummaryForm(),
      ...(data.computed?.form || {}),
    };

    // Restore newer local unsaved draft automatically if present
    const localDraft = _readSummaryLocalDraft(data.semester);
    const serverTime = data.updated_at ? Date.parse(data.updated_at) : 0;
    const localTime = localDraft?.savedAt ? Date.parse(localDraft.savedAt) : 0;
    const autosaveLabel = document.getElementById('summaryAutosaveLabel');
    if (localDraft && localDraft.form && localTime > serverTime) {
      initialForm = { ...initialForm, ...localDraft.form };
      const d = new Date(localTime);
      if (autosaveLabel) {
        autosaveLabel.textContent = `Đã khôi phục bản nháp cục bộ lúc ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
      }
    } else if (autosaveLabel) {
      autosaveLabel.textContent = data.updated_at
        ? `Cập nhật lần cuối: ${formatTimeVN(data.updated_at)} ${formatDateVN(data.updated_at)}`
        : '';
    }

    summaryState.form = initialForm;
    hydrateSummaryFormInputs();
    renderSummarySyncedEvents();
    renderSummaryExternalList();
    renderSummaryLiveView();
  } catch (err) {
    showToast(err.message || 'Không thể tải dữ liệu tổng kết học kỳ.');
  }
}

function onSummarySemesterChange(val) {
  if (!val) return;
  ensureSummaryLoaded(val);
}

function hydrateSummaryFormInputs() {
  const f = summaryState.form;
  const maxVal = f.gpa_scale === '4' ? '4' : '10';
  const suffixText = f.gpa_scale === '4' ? '/ 4.0' : '/ 10';
  const gpaInput = document.getElementById('sumGpaInput');
  const prevInput = document.getElementById('sumPrevGpaInput');

  if (gpaInput) {
    gpaInput.max = maxVal;
    gpaInput.placeholder = f.gpa_scale === '4' ? 'Ví dụ: 3.45' : 'Ví dụ: 8.35';
    gpaInput.value = f.gpa !== null && f.gpa !== undefined ? String(f.gpa) : '';
  }
  if (prevInput) {
    prevInput.max = maxVal;
    prevInput.placeholder = f.gpa_scale === '4' ? 'Ví dụ: 3.20' : 'Ví dụ: 7.90';
    prevInput.value = f.prev_gpa !== null && f.prev_gpa !== undefined ? String(f.prev_gpa) : '';
  }
  const s1 = document.getElementById('sumGpaSuffix');
  const s2 = document.getElementById('sumPrevGpaSuffix');
  if (s1) s1.textContent = suffixText;
  if (s2) s2.textContent = suffixText;

  document.getElementById('sumScale10Btn')?.classList.toggle('active', f.gpa_scale !== '4');
  document.getElementById('sumScale4Btn')?.classList.toggle('active', f.gpa_scale === '4');

  const setCheck = (id, val) => {
    const el = document.getElementById(id);
    if (el) el.checked = Boolean(val);
  };
  setCheck('sumMaintainedExcCheck', f.maintained_excellent);
  setCheck('sumClassExecCheck', f.class_exec_completed);
  setCheck('sumUnionPartyCheck', f.union_party_excellent);
  setCheck('sumPolicyHardship', f.policy_hardship_scholarship);
  setCheck('sumPolicyOrphan', f.policy_orphan_both);
  setCheck('sumPolicyDisabled', f.policy_disabled);
  setCheck('sumPolicyPoor', f.policy_poor_household);
  setCheck('sumPolicyTuition', f.policy_tuition_exemption);

  const ms = document.getElementById('sumMissedSurveysInput');
  if (ms) ms.value = String(f.missed_surveys_count || 0);
  const fd = document.getElementById('sumFailedDutyInput');
  if (fd) fd.value = String(f.failed_official_duty_count || 0);
  const notes = document.getElementById('sumViolationNotes');
  if (notes) notes.value = f.violation_notes || '';

  _syncSegmentedButtons();
}

function _syncSegmentedButtons() {
  const f = summaryState.form;
  document.querySelectorAll('[data-sum-group]').forEach((btn) => {
    const grp = btn.getAttribute('data-sum-group');
    const val = btn.getAttribute('data-sum-val');
    const current = String(f[grp]);
    btn.classList.toggle('active', current === val);
  });
}

function setSummaryGpaScale(scale) {
  const nextScale = scale === '4' ? '4' : '10';
  if (summaryState.form.gpa_scale === nextScale) return;
  const oldGpa = summaryState.form.gpa;
  const oldPrev = summaryState.form.prev_gpa;
  if (oldGpa !== null && oldGpa !== undefined) {
    summaryState.form.gpa =
      nextScale === '4'
        ? Math.round(Math.min(4, oldGpa / 2.5) * 100) / 100
        : Math.round(Math.min(10, oldGpa * 2.5) * 100) / 100;
  }
  if (oldPrev !== null && oldPrev !== undefined) {
    summaryState.form.prev_gpa =
      nextScale === '4'
        ? Math.round(Math.min(4, oldPrev / 2.5) * 100) / 100
        : Math.round(Math.min(10, oldPrev * 2.5) * 100) / 100;
  }
  summaryState.form.gpa_scale = nextScale;
  hydrateSummaryFormInputs();
  renderSummaryLiveView();
  _scheduleSummaryAutosave();
}

function setSummaryBool(field, boolVal) {
  summaryState.form[field] = Boolean(boolVal);
  _syncSegmentedButtons();
  renderSummaryLiveView();
  _scheduleSummaryAutosave();
}

function setSummaryEnum(field, strVal) {
  summaryState.form[field] = String(strVal);
  _syncSegmentedButtons();
  renderSummaryLiveView();
  _scheduleSummaryAutosave();
}

function onSummaryFieldChange() {
  const f = summaryState.form;
  const maxVal = f.gpa_scale === '4' ? 4.0 : 10.0;
  f.gpa = _parseOptionalNum(document.getElementById('sumGpaInput')?.value, maxVal);
  f.prev_gpa = _parseOptionalNum(document.getElementById('sumPrevGpaInput')?.value, maxVal);

  const getCheck = (id) => Boolean(document.getElementById(id)?.checked);
  f.maintained_excellent = getCheck('sumMaintainedExcCheck');
  f.class_exec_completed = getCheck('sumClassExecCheck');
  f.union_party_excellent = getCheck('sumUnionPartyCheck');
  f.policy_hardship_scholarship = getCheck('sumPolicyHardship');
  f.policy_orphan_both = getCheck('sumPolicyOrphan');
  f.policy_disabled = getCheck('sumPolicyDisabled');
  f.policy_poor_household = getCheck('sumPolicyPoor');
  f.policy_tuition_exemption = getCheck('sumPolicyTuition');

  f.missed_surveys_count = Math.max(
    0,
    Math.min(10, parseInt(document.getElementById('sumMissedSurveysInput')?.value || '0', 10) || 0),
  );
  f.failed_official_duty_count = Math.max(
    0,
    Math.min(10, parseInt(document.getElementById('sumFailedDutyInput')?.value || '0', 10) || 0),
  );
  f.violation_notes = String(document.getElementById('sumViolationNotes')?.value || '');

  renderSummaryLiveView();
  _scheduleSummaryAutosave();
}

function toggleSummarySyncedEvents() {
  summaryState.syncedListOpen = !summaryState.syncedListOpen;
  const list = document.getElementById('sumSyncedList');
  const btn = document.getElementById('sumToggleSyncedBtn');
  if (list) list.hidden = !summaryState.syncedListOpen;
  if (btn) btn.textContent = summaryState.syncedListOpen ? 'Thu gọn ▴' : 'Xem danh sách ▾';
}

function renderSummarySyncedEvents() {
  const evs = summaryState.completedEvents || [];
  const totalAuto = (summaryState.autoCredits || []).reduce((a, b) => a + b, 0);
  const head = document.getElementById('sumSyncedHeadline');
  if (head) {
    head.textContent = evs.length
      ? `${evs.length} hoạt động đã hoàn thành · Tổng +${totalAuto} điểm`
      : 'Chưa có hoạt động hoàn thành nào trong học kỳ này';
  }

  const chipsEl = document.getElementById('sumSyncedCatChips');
  if (chipsEl) {
    const chips = SUMMARY_CAT_META.map((m) => {
      const pts = summaryState.autoCredits[m.idx] || 0;
      if (pts <= 0) return '';
      return `<span class="summary-pts-chip is-positive">Mục ${m.category}: +${pts}đ</span>`;
    }).filter(Boolean);
    chipsEl.innerHTML = chips.length
      ? chips.join('')
      : '<span class="summary-pts-chip">0 điểm hoạt động</span>';
  }

  const listEl = document.getElementById('sumSyncedList');
  if (!listEl) return;
  if (!evs.length) {
    listEl.innerHTML =
      '<div style="font-size:12.5px; color:var(--muted);">Các hoạt động bạn đánh dấu hoàn thành ở tab Lịch sử sẽ tự động xuất hiện tại đây.</div>';
    return;
  }
  listEl.innerHTML = evs
    .map(
      (ev) => `
      <div class="summary-synced-row">
        <div style="min-width:0;">
          <div style="font-weight:600; color:var(--text);">${escapeHtml(ev.title)}</div>
          <div class="summary-synced-row-meta">
            Mục ${escapeHtml(ev.rubric_item || ev.category)} · ${escapeHtml(roleLabelVN(ev.role))} · ${ev.evidence_count > 0 ? `${ev.evidence_count} minh chứng` : 'Chưa có minh chứng'}
          </div>
        </div>
        <span class="summary-pts-chip is-positive">+${Number(ev.points || 0)}đ</span>
      </div>`,
    )
    .join('');
}

function toggleSummaryExtForm(forceState) {
  const el = document.getElementById('sumExtForm');
  if (!el) return;
  const show = typeof forceState === 'boolean' ? forceState : el.hidden;
  el.hidden = !show;
  if (show) document.getElementById('sumExtTitle')?.focus();
}

function addSummaryExternalActivity() {
  const titleEl = document.getElementById('sumExtTitle');
  const catEl = document.getElementById('sumExtCat');
  const ptsEl = document.getElementById('sumExtPts');
  const noteEl = document.getElementById('sumExtNote');
  const title = String(titleEl?.value || '').trim();
  if (!title) {
    showToast('Vui lòng nhập tên hoạt động ngoài hệ thống.');
    titleEl?.focus();
    return;
  }
  const category = Math.max(1, Math.min(5, parseInt(catEl?.value || '3', 10) || 3));
  const points = Math.max(1, Math.min(30, parseInt(ptsEl?.value || '5', 10) || 5));
  const evidence_note = String(noteEl?.value || '').trim();

  if (!Array.isArray(summaryState.form.external_activities)) {
    summaryState.form.external_activities = [];
  }
  summaryState.form.external_activities.push({
    id: `ext_${Date.now()}`,
    title,
    category,
    points,
    evidence_note,
  });

  if (titleEl) titleEl.value = '';
  if (noteEl) noteEl.value = '';
  if (ptsEl) ptsEl.value = '5';
  toggleSummaryExtForm(false);
  renderSummaryExternalList();
  renderSummaryLiveView();
  _scheduleSummaryAutosave();
}

function removeSummaryExternalActivity(extId) {
  summaryState.form.external_activities = (summaryState.form.external_activities || []).filter(
    (item) => item.id !== extId,
  );
  renderSummaryExternalList();
  renderSummaryLiveView();
  _scheduleSummaryAutosave();
}

function renderSummaryExternalList() {
  const listEl = document.getElementById('sumExtList');
  if (!listEl) return;
  const items = summaryState.form.external_activities || [];
  if (!items.length) {
    listEl.innerHTML = '';
    return;
  }
  listEl.innerHTML = items
    .map(
      (item) => `
      <div class="summary-ext-item">
        <div style="min-width:0;">
          <div style="font-size:13px; font-weight:700; color:var(--text);">${escapeHtml(item.title)}</div>
          <div style="font-size:11.5px; color:var(--muted); margin-top:2px;">
            Mục ${Number(item.category)} ${item.evidence_note ? `· ${escapeHtml(item.evidence_note)}` : ''}
          </div>
        </div>
        <div style="display:flex; align-items:center; gap:8px;">
          <span class="summary-pts-chip is-positive">+${Number(item.points)}đ</span>
          <button type="button" class="summary-ext-remove" title="Xóa hoạt động này"
            onclick="removeSummaryExternalActivity('${escapeHtml(item.id)}')">✕</button>
        </div>
      </div>`,
    )
    .join('');
}

function _animateSummaryScore(targetScore) {
  const el = document.getElementById('sumLiveScore');
  if (!el) return;
  if (summaryState.scoreAnimFrame) cancelAnimationFrame(summaryState.scoreAnimFrame);
  const startScore = summaryState.displayedScore;
  if (startScore === targetScore) {
    el.textContent = String(targetScore);
    return;
  }
  const duration = 260;
  const startTime = performance.now();
  const step = (now) => {
    const t = Math.min(1, (now - startTime) / duration);
    const eased = 1 - Math.pow(1 - t, 3);
    const cur = Math.round(startScore + (targetScore - startScore) * eased);
    el.textContent = String(cur);
    if (t < 1) {
      summaryState.scoreAnimFrame = requestAnimationFrame(step);
    } else {
      summaryState.displayedScore = targetScore;
      summaryState.scoreAnimFrame = null;
    }
  };
  summaryState.scoreAnimFrame = requestAnimationFrame(step);
}

function renderSummaryLiveView() {
  const f = summaryState.form;
  const res = computeSummaryClientSide(f, summaryState.autoCredits, summaryState.maxCaps);

  // Status pill
  const pill = document.getElementById('summaryStatusPill');
  if (pill) {
    pill.classList.remove('is-unsaved', 'is-draft', 'is-submitted');
    if (summaryState.status === 'submitted') {
      pill.classList.add('is-submitted');
      pill.textContent = '✓ Đã gửi tổng kết';
    } else if (summaryState.status === 'draft') {
      pill.classList.add('is-draft');
      pill.textContent = 'Bản nháp đã lưu';
    } else {
      pill.classList.add('is-unsaved');
      pill.textContent = 'Chưa lưu';
    }
  }

  // Inline GPA 1.2 badge
  const gpaBadge = document.getElementById('sumGpaBadge');
  if (gpaBadge) {
    gpaBadge.className = 'summary-inline-badge';
    if (res.gpa10 === null) {
      gpaBadge.classList.add('is-neutral');
      gpaBadge.textContent = 'Nhập GPA để tính điểm Mục 1.2';
    } else {
      const convNote = f.gpa_scale === '4' ? `≈ ${res.gpa10.toFixed(2)}/10 · ` : '';
      if (res.gpaPts > 0) {
        gpaBadge.classList.add('is-positive');
        gpaBadge.textContent = `${convNote}→ +${res.gpaPts} điểm học tập (Mục 1.2)`;
      } else {
        gpaBadge.classList.add('is-warn');
        gpaBadge.textContent = `${convNote}Dưới 5.0 → +0 điểm (Mục 1.2)`;
      }
    }
  }

  // Inline GPA Delta 1.4 badge
  const deltaBadge = document.getElementById('sumDeltaBadge');
  if (deltaBadge) {
    if (res.gpaDelta10 === null) {
      deltaBadge.hidden = true;
    } else {
      deltaBadge.hidden = false;
      deltaBadge.className = 'summary-inline-badge';
      if (res.deltaPts > 0) {
        deltaBadge.classList.add('is-positive');
        deltaBadge.textContent = `Tăng +${res.gpaDelta10.toFixed(2)}đ (hệ 10) → +${res.deltaPts} điểm (Mục 1.4)`;
      } else if (res.gpaDelta10 > 0) {
        deltaBadge.classList.add('is-neutral');
        deltaBadge.textContent = `Tăng +${res.gpaDelta10.toFixed(2)}đ (cần ≥ +0.10 để cộng Mục 1.4)`;
      } else {
        deltaBadge.classList.add('is-neutral');
        deltaBadge.textContent = `Chênh lệch ${res.gpaDelta10.toFixed(2)}đ · +0 điểm Mục 1.4`;
      }
    }
  }

  // Per-criterion inline point chips
  const setChip = (id, pts, isNeg = false) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.className = 'summary-pts-chip';
    if (pts > 0) {
      el.classList.add('is-positive');
      el.textContent = `+${pts}đ`;
    } else if (pts < 0 || isNeg) {
      el.classList.add('is-negative');
      el.textContent = `${pts}đ`;
    } else {
      el.textContent = '0đ';
    }
  };
  setChip('sumBadge11', f.no_academic_violation ? 15 : 0);
  setChip('sumBadge21', f.no_university_rule_violation ? 15 : 0);
  setChip('sumBadge22', f.completed_course_evaluation ? 5 : 0);
  setChip('sumBadge41', f.no_law_violation ? 10 : 0);
  setChip('sumBadge62', f.residence_declared ? 0 : -15, !f.residence_declared);
  setChip(
    'sumBadge64',
    f.civic_week_status === 'missed' ? -20 : f.civic_week_status === 'failed_reflection' ? -10 : 0,
    f.civic_week_status !== 'completed',
  );
  setChip(
    'sumBadgeDisc',
    f.discipline_level === 'warning' ? -20 : f.discipline_level === 'reprimand' ? -10 : 0,
    f.discipline_level !== 'none',
  );

  // Additional deductions hint tag
  const extraCount = Number(f.missed_surveys_count || 0) + Number(f.failed_official_duty_count || 0);
  const moreTag = document.getElementById('sumMoreDeductionsTag');
  if (moreTag) {
    moreTag.textContent = extraCount > 0 ? `${extraCount} lần (-${extraCount * 5}đ)` : '0 lần';
  }

  // Policy 5.7-5.11 hint tag & mutual exclusion note
  const policyPts =
    (f.policy_hardship_scholarship ? 10 : 0) +
    (f.policy_orphan_both ? 20 : 0) +
    (f.policy_disabled ? 10 : 0) +
    (f.policy_poor_household ? 10 : 0) +
    (f.policy_tuition_exemption && !res.has58to10 ? 10 : 0);
  const policyTag = document.getElementById('sumPolicyTag');
  if (policyTag) policyTag.textContent = policyPts > 0 ? `+${policyPts}đ` : 'Không chọn';
  document.getElementById('sumPolicyTuitionCard')?.classList.toggle('is-disabled-note', res.has58to10);

  // Progressive Disclosure: Violation Alert & Explanation Box
  const vioBox = document.getElementById('sumViolationDisclosure');
  const vioBanner = document.getElementById('sumViolationBanner');
  if (vioBox && vioBanner) {
    vioBox.hidden = !res.hasAnyViolation;
    if (res.hasAnyViolation) {
      const hasDanger =
        !f.no_law_violation ||
        !f.residence_declared ||
        f.civic_week_status === 'missed' ||
        f.discipline_level !== 'none';
      vioBox.classList.toggle('is-danger', hasDanger);
      const msgs = [];
      if (res.deductionPoints < 0) msgs.push(`Tổng điểm trừ hiện tại: ${res.deductionPoints} điểm.`);
      if (res.article8CapReason) msgs.push(res.article8CapReason);
      if (!msgs.length) {
        msgs.push('Bạn đã chọn mục có vi phạm — điểm cộng tiêu chí tương ứng đã được điều chỉnh về 0đ.');
      }
      vioBanner.textContent = msgs.join(' ');
    }
  }

  // --- Sticky Live Scoreboard ---
  _animateSummaryScore(res.totalScore);

  const rankBadge = document.getElementById('sumLiveRankBadge');
  if (rankBadge) {
    rankBadge.className = `summary-rank-badge ${res.rankBand.css}`;
    rankBadge.textContent = res.rankBand.label;
  }

  const art8El = document.getElementById('sumArticle8Note');
  if (art8El) {
    art8El.hidden = !res.article8CapApplied;
    if (res.article8CapApplied) {
      art8El.textContent = `Trần Điều 8 đang áp dụng (từ ${res.rawTotal}đ → ${res.totalScore}đ · tối đa ${res.rankBand.label}).`;
    }
  }

  const nextText = document.getElementById('sumNextTierText');
  const nextPct = document.getElementById('sumNextTierPct');
  const progFill = document.getElementById('sumProgressFill');
  const discoverBtn = document.getElementById('sumGoDiscoverBtn');
  if (res.nextRank) {
    const pct = Math.max(0, Math.min(100, Math.round((res.totalScore / res.nextRank.min) * 100)));
    if (nextText) {
      nextText.textContent = `Còn thiếu ${res.nextRank.pointsNeeded} điểm để đạt ${res.nextRank.label} (${res.nextRank.min}đ)`;
    }
    if (nextPct) nextPct.textContent = `${pct}%`;
    if (progFill) progFill.style.width = `${pct}%`;
    if (discoverBtn) discoverBtn.hidden = false;
  } else {
    const pct = Math.min(100, res.totalScore);
    if (nextText) {
      nextText.textContent = res.article8CapScore !== null
        ? `Đã chạm trần xếp loại tối đa theo Điều 8 (${res.rankBand.label})`
        : 'Chúc mừng! Bạn đã đạt mốc xếp loại Xuất sắc (≥ 90đ)';
    }
    if (nextPct) nextPct.textContent = `${pct}%`;
    if (progFill) progFill.style.width = `${pct}%`;
    if (discoverBtn) discoverBtn.hidden = true;
  }

  // 5-Category mini breakdown bars
  const barsEl = document.getElementById('sumCategoryBars');
  if (barsEl) {
    barsEl.innerHTML = SUMMARY_CAT_META.map((m) => {
      const cap = summaryState.maxCaps[m.idx] || 20;
      const achieved = res.cappedCredits[m.idx] || 0;
      const raw = res.rawCredits[m.idx] || 0;
      const pct = cap > 0 ? Math.min(100, Math.round((achieved / cap) * 100)) : 0;
      const capNote = raw > cap ? ` (đạt trần)` : '';
      return `
        <div class="summary-cat-row">
          <div class="summary-cat-row-head">
            <span class="summary-cat-name">${m.title}</span>
            <span class="summary-cat-val">${achieved} / ${cap}đ<span style="font-weight:500; color:var(--muted);">${capNote}</span></span>
          </div>
          <div class="summary-cat-track">
            <div class="summary-cat-fill" style="width:${pct}%; background:${m.color};"></div>
          </div>
        </div>`;
    }).join('');
  }

  const dedLine = document.getElementById('sumDeductionLine');
  const dedVal = document.getElementById('sumDeductionVal');
  if (dedLine && dedVal) {
    dedLine.hidden = res.deductionPoints >= 0;
    dedVal.textContent = `${res.deductionPoints}đ`;
  }

  // Warnings box
  const warnBox = document.getElementById('sumWarningsBox');
  if (warnBox) {
    warnBox.hidden = res.warnings.length === 0;
    warnBox.innerHTML = res.warnings
      .slice(0, 4)
      .map(
        (w) =>
          `<div class="summary-warn-item ${w.severity === 'danger' ? 'is-danger' : w.severity === 'info' ? 'is-info' : ''}">${escapeHtml(w.message)}</div>`,
      )
      .join('');
  }
}

function openSummaryConfirmModal() {
  const f = summaryState.form;
  if (f.gpa === null || f.gpa === undefined) {
    showToast('Vui lòng nhập Điểm trung bình học kỳ (GPA) trước khi gửi tổng kết.');
    const inp = document.getElementById('sumGpaInput');
    if (inp) {
      inp.focus();
      inp.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
    return;
  }
  const res = computeSummaryClientSide(f, summaryState.autoCredits, summaryState.maxCaps);
  const gpaDisplay =
    f.gpa_scale === '4'
      ? `${f.gpa.toFixed(2)} / 4.0 (≈ ${res.gpa10.toFixed(2)} / 10)`
      : `${f.gpa.toFixed(2)} / 10`;

  const complianceText = !res.hasAnyViolation
    ? 'Không vi phạm nội quy, quy chế & pháp luật'
    : `Có mục vi phạm / trừ điểm (${res.deductionPoints}đ)`;

  const card = document.getElementById('summaryConfirmCard');
  if (card) {
    card.innerHTML = `
      <div class="summary-confirm-row">
        <span class="summary-confirm-label">Học kỳ &amp; Điểm trung bình (GPA)</span>
        <span class="summary-confirm-val">${escapeHtml(summaryState.semester || '')} · ${escapeHtml(gpaDisplay)}</span>
      </div>
      <div class="summary-confirm-row">
        <span class="summary-confirm-label">Chấp hành nội quy &amp; pháp luật</span>
        <span class="summary-confirm-val" style="color:${res.hasAnyViolation ? 'var(--danger)' : 'var(--success)'};">${escapeHtml(complianceText)}</span>
      </div>
      <div class="summary-confirm-row">
        <span class="summary-confirm-label">Tổng điểm &amp; Xếp loại dự kiến</span>
        <span class="summary-confirm-val" style="color:var(--brand); font-size:15px;">${res.totalScore} / 100 điểm · ${escapeHtml(res.rankBand.label)}</span>
      </div>`;
  }
  const modal = document.getElementById('summaryConfirmModal');
  if (modal) modal.hidden = false;
}

async function confirmSubmitSummary() {
  closeModal('summaryConfirmModal');
  await saveSummaryToServer('submitted');
}

async function saveSummaryToServer(targetStatus) {
  if (summaryState.saving) return;
  const sem = summaryState.semester || document.getElementById('summarySemesterSelect')?.value || 'HK1, 26-27';
  summaryState.saving = true;
  const submitBtn = document.getElementById('sumSubmitBtn');
  const draftBtn = document.getElementById('sumDraftBtn');
  if (submitBtn) submitBtn.disabled = true;
  if (draftBtn) draftBtn.disabled = true;

  try {
    const res = await apiJson('/api/client/semester-summary', {
      method: 'PUT',
      body: JSON.stringify({
        semester: sem,
        status: targetStatus,
        form: summaryState.form,
      }),
    });
    summaryState.status = res.status;
    summaryState.submittedAt = res.submitted_at || null;
    summaryState.updatedAt = res.updated_at || null;
    summaryState.form = { ..._defaultSummaryForm(), ...(res.computed?.form || {}) };
    summaryState.autoCredits = res.computed?.auto_credits || summaryState.autoCredits;
    summaryState.completedEvents = res.completed_events || summaryState.completedEvents;
    _clearSummaryLocalDraft(sem);

    const autosaveLabel = document.getElementById('summaryAutosaveLabel');
    if (autosaveLabel && res.updated_at) {
      autosaveLabel.textContent =
        targetStatus === 'submitted'
          ? `Đã gửi lúc ${formatTimeVN(res.updated_at)} ${formatDateVN(res.updated_at)}`
          : `Đã lưu nháp lên hệ thống lúc ${formatTimeVN(res.updated_at)}`;
    }
    hydrateSummaryFormInputs();
    renderSummarySyncedEvents();
    renderSummaryExternalList();
    renderSummaryLiveView();
    showToast(res.message || 'Đã lưu tổng kết học kỳ.');
  } catch (err) {
    showToast(err.message || 'Không thể lưu tổng kết học kỳ.');
  } finally {
    summaryState.saving = false;
    if (submitBtn) submitBtn.disabled = false;
    if (draftBtn) draftBtn.disabled = false;
  }
}
