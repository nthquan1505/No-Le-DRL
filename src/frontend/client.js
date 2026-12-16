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
const CACHE_FANPAGES_KEY = 'nole_drl_cache_fanpages';
const DASH_FRESH_MS = 60 * 1000; // dashboard: refetch in background if older than 1 min
const DISCOVER_FRESH_MS = 5 * 60 * 1000; // discover feed: refetch if older than 5 min
const FANPAGES_FRESH_MS = 15 * 60 * 1000; // fanpage list: keep cached for 15 min across feed refreshes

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
    sessionStorage.removeItem(CACHE_FANPAGES_KEY);
  } catch (_) { }
}

function invalidateRecommendCache() {
  if (typeof recState !== 'undefined') {
    recState.loadedAt = 0;
    recState.dirty = true;
  }
}

function invalidateDiscoverCache() {
  state.discoverLoadedAt = 0;
  state.discoverLoadedIncludeEnded = null;
  invalidateRecommendCache();
  try {
    sessionStorage.removeItem(CACHE_DISCOVER_KEY);
  } catch (_) { }
}

const recState = {
  loadedAt: 0,
  loading: null,
  requestSeq: 0,
  requestedTopN: null,
  appliedTopN: null,
  eligibleCount: 0,
  payload: null,
  eventIndex: new Map(),
  openDismissId: null,
  bannerOpen: false,
  dirty: false,
  plannerLoadedOnce: false,
  plannerLoading: false,
  plannerRequestSeq: 0,
  plannerPayload: null,
  plannerPreview: null,
  plannerPreviewSeq: 0,
  plannerLastError: null,
  plannerAdvancedOpen: false,
  plannerShowPersonal: true,
  calViewMode: 'week', // 'day' | 'week' | 'month'
  calAnchorDate: null, // YYYY-MM-DD
};

const state = {
  activeTab: 'overview',
  dashboard: null,
  allEvents: [],
  filteredEvents: [],
  discoverPage: 1,
  discoverSubTab: 'all',
  fanpages: [],
  fanpagesLoadedAt: 0,
  fanpagesSignature: '',
  selectedFanpageIds: new Set(),
  followedFanpagesOnly: false,
  openOnly: false,
  formatOnline: false,
  formatOffline: false,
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
  discoverFilterSeq: 0,
  discoverSearchTimer: null,
  discoverSemester: 'all',
  progressSemester: 'all',
  progressSeq: 0,
  progressResult: null,
  semesters: ['HK1, 26-27', 'HK2, 25-26', 'HK1, 25-26'],
  pendingSubEventIds: new Set(),
  trackedClickEventIds: new Set(),
  openDismissEventId: null,
  hiddenEvents: [],
  hiddenLoaded: false,
  hiddenLoading: null,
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

function safeExternalUrl(raw) {
  const s = String(raw || '').trim();
  if (!s) return '';
  try {
    const u = new URL(s);
    if ((u.protocol === 'https:' || u.protocol === 'http:') && !u.username && !u.password) {
      return u.href;
    }
  } catch (_) { }
  return '';
}

const TRUSTED_LINK_SUFFIXES = [
  'edu.vn',
  'forms.gle',
  'docs.google.com',
  'forms.office.com',
  'myaloha.vn',
  'lu.ma',
  'eventbrite.com',
  'facebook.com',
  'fb.com',
];

const SHORTENER_LINK_HOSTS = [
  'bit.ly',
  'bitly.com',
  'tinyurl.com',
  't.co',
  't.ly',
  'rebrand.ly',
  'rb.gy',
  'cutt.ly',
  'shorturl.at',
  's.net.vn',
  's.id',
  'rg.link',
  'goo.gl',
  'is.gd',
  'v.gd',
  'ow.ly',
  'buff.ly',
  'by.com.vn',
  'by.tn',
  'bom.so',
  'bom.to',
  'link.hcmus.edu.vn',
  't.sab.edu.vn',
];

function getExternalUrlTrust(raw) {
  const cleanUrl = safeExternalUrl(raw);
  if (!cleanUrl) return null;
  let host = '';
  try {
    host = new URL(cleanUrl).hostname.replace(/\.$/, '').toLowerCase();
  } catch (_) {
    return null;
  }
  const displayHost = host.replace(/^www\./i, '');
  if (SHORTENER_LINK_HOSTS.includes(host)) {
    return {
      url: cleanUrl,
      host,
      displayHost,
      tier: 'shortener',
      trustedText: '',
      warningText: `Liên kết rút gọn (${displayHost}) — hãy kiểm tra kỹ địa chỉ đích trước khi đăng nhập hoặc nhập thông tin cá nhân.`,
    };
  }
  if (TRUSTED_LINK_SUFFIXES.some((s) => host === s || host.endsWith(`.${s}`))) {
    return {
      url: cleanUrl,
      host,
      displayHost,
      tier: 'trusted',
      trustedText: `Tên miền đáng tin cậy: ${displayHost}`,
      warningText: '',
    };
  }
  return {
    url: cleanUrl,
    host,
    displayHost,
    tier: 'external',
    trustedText: '',
    warningText: `Liên kết ngoài trường (${displayHost}) — hãy kiểm tra kỹ tên miền trước khi nhập thông tin cá nhân.`,
  };
}

function confirmExternalUrlNavigation(trustInfo) {
  if (!trustInfo || trustInfo.tier === 'trusted') return true;
  const prefix =
    trustInfo.tier === 'shortener'
      ? `Liên kết rút gọn (${trustInfo.displayHost}) có thể chuyển hướng tới trang bên ngoài.`
      : `Liên kết dẫn tới trang ngoài trường (${trustInfo.displayHost}).`;
  return window.confirm(
    `${prefix}\n\nĐịa chỉ: ${trustInfo.url}\n\nHãy kiểm tra kỹ tên miền trước khi đăng nhập hoặc nhập thông tin cá nhân. Bạn có muốn tiếp tục mở liên kết này không?`
  );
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

const DEFAULT_LOADING_TEXT = 'Trang đang tải, bạn đợi chút nhé.';

function buildRaccoonLoaderHtml(options = {}) {
  const { text = DEFAULT_LOADING_TEXT, compact = false, card = false, extraStyle = '' } = options;
  const classes = ['raccoon-loader'];
  if (compact) classes.push('is-compact');
  if (card) classes.push('card');
  const styleAttr = extraStyle ? ` style="${escapeHtml(extraStyle)}"` : '';
  return `
    <div class="${classes.join(' ')}" role="status" aria-live="polite"${styleAttr}>
      <div class="raccoon-loader-ring">
        <img src="/assets/pet/loading_raccoon.png" class="raccoon-loader-img" alt="Đang tải" />
      </div>
      <div class="raccoon-loader-text">${escapeHtml(text)}</div>
    </div>
  `;
}

function setContainerLoading(targetOrId, isLoading, message = 'Đang tải...', { compact = false } = {}) {
  const el = typeof targetOrId === 'string' ? document.getElementById(targetOrId) : targetOrId;
  if (!el) return;
  el.classList.add('ui-loading-host');
  el.classList.toggle('is-loading-compact', Boolean(compact));

  if (isLoading) {
    el.classList.add('is-loading');
    el.setAttribute('aria-busy', 'true');
    let overlay = null;
    for (const child of Array.from(el.children || [])) {
      if (child.classList && child.classList.contains('ui-loading-overlay')) {
        overlay = child;
        break;
      }
    }
    if (!overlay) {
      overlay = document.createElement('div');
      overlay.className = 'ui-loading-overlay';
      overlay.setAttribute('role', 'status');
      overlay.setAttribute('aria-live', 'polite');
      el.appendChild(overlay);
    }
    const isTall = Number(el.offsetHeight || 0) > 420;
    overlay.classList.toggle('is-tall', isTall);
    overlay.innerHTML = `
      <div class="ui-loading-pill">
        <span class="ui-spinner" aria-hidden="true"></span>
        ${message ? `<span class="ui-loading-label">${escapeHtml(message)}</span>` : ''}
      </div>
    `;
  } else {
    el.classList.remove('is-loading', 'is-loading-compact');
    el.removeAttribute('aria-busy');
    for (const child of Array.from(el.children || [])) {
      if (child.classList && child.classList.contains('ui-loading-overlay')) {
        child.remove();
      }
    }
  }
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
      return 'Đang quan tâm';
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
  interested: '/client/feeds',
  registered: '/client/feeds',
  hidden: '/client/hidden',
  history: '/client/progress',
  recommend: '/client/recommend',
  plan: '/client/calendar',
  timetable: '/client/calendar',
  summary: '/client/summary',
};

function _resolveClientTabFromPath(pathname = window.location.pathname) {
  const path = String(pathname || '').replace(/\/+$/, '');
  if (path === '/client/feeds') return 'discover';
  if (path === '/client/following') return 'registered';
  if (path === '/client/hidden') return 'hidden';
  if (path === '/client/progress') return 'history';
  if (path === '/client/recommend') return 'recommend';
  if (path === '/client/calendar' || path === '/client/timetable' || path === '/client/plan') return 'timetable';
  if (path === '/client/summary') return 'summary';
  return 'overview';
}

function _applyActiveTabUi(tabName) {
  const isInterestedSub = tabName === 'interested';
  const isRegisteredSub = tabName === 'registered' || tabName === 'following';
  const isHiddenSub = tabName === 'hidden';
  const isSubDiscover = isInterestedSub || isRegisteredSub || isHiddenSub;
  const mainTab = isSubDiscover ? 'discover' : tabName === 'plan' ? 'timetable' : tabName;
  if (mainTab === 'discover') {
    if (isInterestedSub) state.discoverSubTab = 'interested';
    else if (isRegisteredSub) state.discoverSubTab = 'registered';
    else if (isHiddenSub) state.discoverSubTab = 'hidden';
    else if (!['all', 'interested', 'registered', 'hidden'].includes(state.discoverSubTab)) {
      state.discoverSubTab = 'all';
    }
  }
  state.activeTab = mainTab;

  const tabs = ['overview', 'discover', 'history', 'recommend', 'plan', 'timetable', 'summary'];
  tabs.forEach((t) => {
    const view = document.getElementById(`tab-${t}`);
    if (view) view.classList.toggle('active', t === mainTab);
  });
  document.getElementById('navTabOverview')?.classList.toggle('active', mainTab === 'overview');
  document.getElementById('navTabDiscover')?.classList.toggle('active', mainTab === 'discover');
  document.getElementById('navTabHistory')?.classList.toggle('active', mainTab === 'history');
  document.getElementById('navTabRecommend')?.classList.toggle('active', mainTab === 'recommend');
  document.getElementById('navTabPlan')?.classList.toggle('active', mainTab === 'plan' || mainTab === 'recommend');
  document.getElementById('navTabTimetable')?.classList.toggle('active', mainTab === 'timetable');
  document.getElementById('navTabSummary')?.classList.toggle('active', mainTab === 'summary');

  _syncDiscoverRightTabButtons();
}

function _syncDiscoverRightTabButtons() {
  const curTab = ['all', 'interested', 'registered', 'hidden'].includes(state.discoverSubTab)
    ? state.discoverSubTab
    : 'all';
  const showHiddenSub = curTab === 'hidden';
  document.getElementById('discoverSubViewAll')?.classList.toggle('active', !showHiddenSub);
  document.getElementById('discoverSubViewHidden')?.classList.toggle('active', showHiddenSub);

  const subAllBtn = document.getElementById('discoverSubTabAll');
  const subIntBtn = document.getElementById('discoverSubTabInterested');
  const subRegBtn = document.getElementById('discoverSubTabRegistered');
  const subHidBtn = document.getElementById('discoverSubTabHidden');
  if (subAllBtn) {
    const active = curTab === 'all';
    subAllBtn.classList.toggle('active', active);
    subAllBtn.setAttribute('aria-selected', active ? 'true' : 'false');
  }
  if (subIntBtn) {
    const active = curTab === 'interested';
    subIntBtn.classList.toggle('active', active);
    subIntBtn.setAttribute('aria-selected', active ? 'true' : 'false');
  }
  if (subRegBtn) {
    const active = curTab === 'registered';
    subRegBtn.classList.toggle('active', active);
    subRegBtn.setAttribute('aria-selected', active ? 'true' : 'false');
  }
  if (subHidBtn) {
    const active = curTab === 'hidden';
    subHidBtn.classList.toggle('active', active);
    subHidBtn.setAttribute('aria-selected', active ? 'true' : 'false');
  }
}

function switchDiscoverRightTab(tab) {
  switchDiscoverSubTab(tab === 'registered' ? 'registered' : 'interested');
}

function switchDiscoverSubTab(subTab, opts = {}) {
  const next =
    subTab === 'interested'
      ? 'interested'
      : subTab === 'registered' || subTab === 'following'
      ? 'registered'
      : subTab === 'hidden'
      ? 'hidden'
      : 'all';
  state.discoverSubTab = next;
  if (next === 'interested' || next === 'registered') {
    state.discoverRightTab = next;
  }
  _syncDiscoverRightTabButtons();
  if (next === 'hidden') {
    if (state.activeTab !== 'discover') {
      switchTab('hidden', opts);
    } else {
      ensureHiddenEventsLoaded();
    }
    return;
  }
  if (state.activeTab !== 'discover') {
    switchTab(next === 'all' ? 'discover' : next, opts);
  } else {
    ensureDiscoverLoaded();
    applyDiscoverFiltersAndRender(true);
  }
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
  if (tabName === 'discover' || tabName === 'following' || tabName === 'interested' || tabName === 'registered') {
    ensureDiscoverLoaded(); // fetches only if never loaded or older than DISCOVER_FRESH_MS
    applyDiscoverFiltersAndRender(true);
  } else if (tabName === 'hidden') {
    ensureHiddenEventsLoaded();
  } else if (tabName === 'history') {
    renderHistoryTab();
  } else if (tabName === 'recommend') {
    ensureRecommendMmrLoaded();
  } else if (tabName === 'timetable' || tabName === 'plan') {
    ensurePlannerLoaded();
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
  const fp = document.getElementById('fanpagePopover');
  const fpBtn = document.getElementById('fanpagePopoverBtn');
  if (np) np.hidden = true;
  if (ud) ud.hidden = true;
  if (fp) fp.hidden = true;
  if (fpBtn) fpBtn.setAttribute('aria-expanded', 'false');
}

function toggleFanpagePopover(ev) {
  if (ev) ev.stopPropagation();
  const fp = document.getElementById('fanpagePopover');
  const fpBtn = document.getElementById('fanpagePopoverBtn');
  if (!fp) return;
  const willOpen = fp.hidden;
  closePopovers();
  fp.hidden = !willOpen;
  if (fpBtn) fpBtn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
  if (willOpen) {
    renderDiscoverFanpageFilter();
    const searchInp = document.getElementById('discoverFanpageSearch');
    if (searchInp) setTimeout(() => searchInp.focus(), 20);
  }
}

function switchDiscoverSidebarTab(mode) {
  const isFp = mode === 'fanpages';
  const fBtn = document.getElementById('sidebarTabFilters');
  const fpBtn = document.getElementById('sidebarTabFanpages');
  const fPane = document.getElementById('sidebarPaneFilters');
  const fpPane = document.getElementById('sidebarPaneFanpages');
  if (fBtn) {
    fBtn.classList.toggle('active', !isFp);
    fBtn.setAttribute('aria-selected', !isFp ? 'true' : 'false');
  }
  if (fpBtn) {
    fpBtn.classList.toggle('active', isFp);
    fpBtn.setAttribute('aria-selected', isFp ? 'true' : 'false');
  }
  if (fPane) fPane.hidden = isFp;
  if (fpPane) fpPane.hidden = !isFp;
  if (isFp) {
    renderDiscoverFanpageFilter();
  }
}

function _syncFanpageQuickBtnUi() {
  const badge = document.getElementById('fanpageSelectedBadge');
  const selCount = state.selectedFanpageIds ? state.selectedFanpageIds.size : 0;
  const followedOnly = Boolean(state.followedFanpagesOnly);
  if (badge) {
    if (selCount > 0) {
      badge.textContent = String(selCount);
      badge.hidden = false;
    } else if (followedOnly) {
      badge.textContent = '★';
      badge.hidden = false;
    } else {
      badge.hidden = true;
    }
  }
  _syncMobileDiscoverPillsUi();
}

function openDiscoverFilterSheet(mode = 'filters') {
  const sidebar = document.getElementById('discoverFilterSidebar');
  const backdrop = document.getElementById('discoverFilterBackdrop');
  if (!sidebar) return;
  switchDiscoverSidebarTab(mode === 'fanpages' ? 'fanpages' : 'filters');
  if (backdrop) backdrop.hidden = false;
  sidebar.classList.add('is-sheet-open');
  document.body.classList.add('discover-sheet-lock');
  document.getElementById('mobileFilterTriggerBtn')?.setAttribute('aria-expanded', 'true');
  _syncMobileDiscoverPillsUi();
}

function closeDiscoverFilterSheet() {
  const sidebar = document.getElementById('discoverFilterSidebar');
  const backdrop = document.getElementById('discoverFilterBackdrop');
  if (sidebar) sidebar.classList.remove('is-sheet-open');
  if (backdrop) backdrop.hidden = true;
  document.body.classList.remove('discover-sheet-lock');
  document.getElementById('mobileFilterTriggerBtn')?.setAttribute('aria-expanded', 'false');
}

function toggleMobileQuickFilter(kind) {
  if (kind === 'openOnly') {
    const cb = document.getElementById('openOnlyCheck');
    if (cb) {
      cb.checked = !cb.checked;
      onOpenOnlyCheckToggle(cb.checked);
    }
    return;
  }
  if (kind === 'online') {
    const cb = document.getElementById('formatOnlineCheck');
    if (cb) {
      cb.checked = !cb.checked;
      onFormatFilterToggle();
    }
    return;
  }
  if (kind === 'offline') {
    const cb = document.getElementById('formatOfflineCheck');
    if (cb) {
      cb.checked = !cb.checked;
      onFormatFilterToggle();
    }
  }
}

function _syncMobileDiscoverPillsUi() {
  const termVal = document.getElementById('discoverTermSelect')?.value || 'all';
  const yearVal = document.getElementById('discoverYearSelect')?.value || 'all';
  const checkedCats = Array.from(document.querySelectorAll('.cat-filter-cb')).filter((cb) => cb.checked).length;
  const openOnly = Boolean(document.getElementById('openOnlyCheck')?.checked);
  const online = Boolean(document.getElementById('formatOnlineCheck')?.checked);
  const offline = Boolean(document.getElementById('formatOfflineCheck')?.checked);

  let filterCount = 0;
  if (termVal !== 'all') filterCount += 1;
  if (yearVal !== 'all') filterCount += 1;
  filterCount += checkedCats;
  if (online) filterCount += 1;
  if (offline) filterCount += 1;

  const filterBtn = document.getElementById('mobileFilterTriggerBtn');
  const filterBadge = document.getElementById('mobileFilterCountBadge');
  if (filterBtn) filterBtn.classList.toggle('is-active', filterCount > 0);
  if (filterBadge) {
    filterBadge.textContent = String(filterCount);
    filterBadge.hidden = filterCount === 0;
  }

  const selFpCount = state.selectedFanpageIds ? state.selectedFanpageIds.size : 0;
  const followedOnly = Boolean(state.followedFanpagesOnly);
  const fpBtn = document.getElementById('mobileFanpageTriggerBtn');
  const fpBadge = document.getElementById('mobileFanpageCountBadge');
  if (fpBtn) fpBtn.classList.toggle('is-active', selFpCount > 0 || followedOnly);
  if (fpBadge) {
    if (selFpCount > 0) {
      fpBadge.textContent = String(selFpCount);
      fpBadge.hidden = false;
    } else if (followedOnly) {
      fpBadge.textContent = '★';
      fpBadge.hidden = false;
    } else {
      fpBadge.hidden = true;
    }
  }

  const syncTogglePill = (id, active) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.classList.toggle('is-active', active);
    el.setAttribute('aria-pressed', active ? 'true' : 'false');
  };
  syncTogglePill('mobileOpenOnlyPill', openOnly);
  syncTogglePill('mobileOnlinePill', online);
  syncTogglePill('mobileOfflinePill', offline);

  const applyBtn = document.getElementById('discoverSheetApplyBtn');
  if (applyBtn) {
    const total = Array.isArray(state.filteredEvents) ? state.filteredEvents.length : 0;
    applyBtn.textContent = `Xem ${total} hoạt động`;
  }
}

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && document.body.classList.contains('discover-sheet-lock')) {
    closeDiscoverFilterSheet();
  }
});

window.addEventListener('resize', () => {
  if (window.innerWidth > 960 && document.body.classList.contains('discover-sheet-lock')) {
    closeDiscoverFilterSheet();
  }
});

function _positionNotifPopoverNearPet() {
  const np = document.getElementById('notifPopover');
  const petEl = document.getElementById('dashboardRaccoon');
  if (!np || np.hidden) return;
  const pw = np.offsetWidth || 360;
  const ph = np.offsetHeight || 420;
  if (!petEl || petEl.hidden) {
    np.style.left = `${Math.max(12, window.innerWidth - pw - 16)}px`;
    np.style.top = '76px';
    return;
  }
  const r = petEl.getBoundingClientRect();
  // Prefer placing to the right of the raccoon, fallback to left, then clamped
  let left = r.right + 12;
  if (left + pw > window.innerWidth - 12) {
    left = r.left - pw - 12;
  }
  left = Math.max(12, Math.min(window.innerWidth - pw - 12, Math.round(left)));
  let top = Math.round(r.bottom - ph);
  if (top < 74) top = Math.max(74, Math.min(window.innerHeight - ph - 12, Math.round(r.top)));
  np.style.left = `${left}px`;
  np.style.top = `${top}px`;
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
    if (!np.hidden) {
      _positionNotifPopoverNearPet();
    }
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
  const dashRaccoon = document.getElementById('dashboardRaccoon');
  const inNav = navActions && navActions.contains(ev.target);
  const inPet =
    (petWidget && petWidget.contains(ev.target)) ||
    (dashRaccoon && dashRaccoon.contains(ev.target));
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
    resolveRegisterConflictModal(false);
    const plannerModalEl = document.getElementById('plannerConfigModal');
    if (plannerModalEl && !plannerModalEl.hidden) {
      cancelPlannerConfigModal();
    }
    ['detailModal', 'evidenceModal', 'dismissConfirmModal', 'settingsModal', 'calendarEventModal', 'onboardingModal', 'summaryConfirmModal'].forEach(closeModal);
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

function getDiscoverSemesterValue() {
  const termSel = document.getElementById('discoverTermSelect');
  const yearSel = document.getElementById('discoverYearSelect');
  if (!termSel && !yearSel) {
    const legacySel = document.getElementById('discoverSemesterSelect');
    return (legacySel ? legacySel.value : state.discoverSemester) || 'all';
  }
  const term = (termSel ? termSel.value : 'all').trim() || 'all';
  const year = (yearSel ? yearSel.value : 'all').trim() || 'all';
  if (term !== 'all' && year !== 'all') return `${term}, ${year}`;
  if (term !== 'all') return term;
  if (year !== 'all') return year;
  return 'all';
}

function syncSemesterDropdownOptions(semestersList) {
  if (!Array.isArray(semestersList) || !semestersList.length) return;
  state.semesters = semestersList.slice();
  ['progressSemesterSelect', 'overviewSemesterSelect'].forEach((selId) => {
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
  const yearSel = document.getElementById('discoverYearSelect');
  if (yearSel) {
    const prevYear = yearSel.value || 'all';
    const yearSet = new Set();
    state.semesters.forEach((s) => {
      const m = String(s || '').match(/(\d{2}-\d{2})/);
      if (m) {
        const y = m[1];
        const startYr = Number(y.slice(0, 2));
        if (y !== '96-97' && startYr < 90) yearSet.add(y);
      }
    });
    const years = Array.from(yearSet).sort((a, b) => b.localeCompare(a));
    if (years.length) {
      yearSel.innerHTML = [
        `<option value="all">Tất cả năm</option>`,
        ...years.map((y) => `<option value="${escapeHtml(y)}">${escapeHtml(y)}</option>`),
      ].join('');
      yearSel.value = prevYear === 'all' || years.includes(prevYear) ? prevYear : 'all';
    }
  }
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
  updateHiddenNavBadge();
  updateDiscoverSubscriptionBadges();
  renderFollowingTab();
  if (state.hiddenLoaded) {
    renderHiddenTab();
  }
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
  if (!fromCache) {
    recState.dirty = true;
    if (state.activeTab === 'recommend' && recState.payload) {
      renderRecommendMmr();
    } else if (state.activeTab === 'timetable') {
      _syncActiveCalendarAfterSubChange();
    }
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
  walk: ['walk_0.png', 'walk_1.png', 'walk_2.png', 'walk_3.png', 'walk_4.png', 'walk_5.png'],
  walk_back: ['walk_back_0.png', 'walk_back_1.png', 'walk_back_2.png', 'walk_back_3.png', 'walk_back_4.png', 'walk_back_5.png'],
  sleep: ['sleep_0.png', 'sleep_1.png', 'sleep_2.png'],
  mailbox: ['mailbox_0.png', 'mailbox_1.png', 'mailbox_2.png', 'mailbox_3.png', 'mailbox_4.png', 'mailbox_5.png', 'mailbox_6.png', 'mailbox_7.png'],
  dig_bin: ['dig_bin_0.png', 'dig_bin_1.png', 'dig_bin_2.png', 'dig_bin_3.png', 'dig_bin_4.png', 'dig_bin_5.png', 'dig_bin_6.png', 'dig_bin_7.png'],
  read_paper: ['read_paper_0.png', 'read_paper_1.png', 'read_paper_2.png', 'read_paper_3.png', 'read_paper_4.png', 'read_paper_5.png', 'read_paper_6.png', 'read_paper_7.png'],
  eat_apple: ['eat_apple_0.png', 'eat_apple_1.png', 'eat_apple_2.png', 'eat_apple_3.png'],
  run: ['run_0.png', 'run_1.png', 'run_2.png', 'run_3.png', 'run_4.png', 'run_5.png'],
  jump: ['jump_0.png', 'jump_1.png', 'jump_2.png', 'jump_3.png'],
  climb: ['climb_0.png', 'climb_1.png', 'climb_2.png', 'climb_3.png'],
  climb_read: ['climb_read_0.png', 'climb_read_1.png', 'climb_read_2.png', 'climb_read_3.png'],
  climb_bin: ['climb_bin_0.png', 'climb_bin_1.png', 'climb_bin_2.png', 'climb_bin_3.png', 'climb_bin_4.png', 'climb_bin_5.png'],
  climb_bin_empty: ['climb_bin_empty_0.png', 'climb_bin_empty_1.png', 'climb_bin_empty_2.png'],
  climb_bin_found: ['climb_bin_found_0.png', 'climb_bin_found_1.png', 'climb_bin_found_2.png'],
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
    } catch (_) { }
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
    } catch (_) { }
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
        .catch(() => { });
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
  petCompanion.frameDataUrls = petCompanion.frameDataUrls || {};

  // Fetch states + bundled frames once (reduces 200+ req/min to 1 cached request)
  const PET_ASSET_VER = 'orange8';
  fetch(`/assets/pet/states.json?v=${PET_ASSET_VER}`)
    .then((r) => (r.ok ? r.json() : null))
    .then((data) => {
      if (data && typeof data === 'object') {
        petCompanion.framesByMood = { ...PET_DEFAULT_FRAMES, ...data };
      }
    })
    .catch(() => { });

  fetch(`/assets/pet/frames_bundle.json?v=${PET_ASSET_VER}`)
    .then((r) => (r.ok ? r.json() : null))
    .then((bundle) => {
      if (bundle && typeof bundle === 'object') {
        petCompanion.frameDataUrls = bundle;
        const img = document.getElementById('petSpriteImg');
        const frames = petCompanion.framesByMood[petCompanion.mood] || PET_DEFAULT_FRAMES.idle;
        const initialFrame = frames[petCompanion.frameIdx % frames.length];
        if (img && initialFrame && bundle[initialFrame]) {
          img.src = bundle[initialFrame];
        }
      }
    })
    .catch(() => { });

  petCompanion.timerId = window.setInterval(() => {
    if (document.hidden) return;
    const img = document.getElementById('petSpriteImg');
    if (!img) return;
    if (petCompanion.celebrateUntil && Date.now() > petCompanion.celebrateUntil) {
      petCompanion.celebrateUntil = 0;
      const dash = state.dashboard || {};
      updatePetCompanion(dash.summary, petCompanion.lastNotifObj, dash.prg_prompts || []);
    }
    const frames = petCompanion.framesByMood[petCompanion.mood] || PET_DEFAULT_FRAMES.idle;
    petCompanion.frameIdx = (petCompanion.frameIdx + 1) % frames.length;
    const fname = frames[petCompanion.frameIdx];
    const inMem = petCompanion.frameDataUrls && petCompanion.frameDataUrls[fname];
    if (inMem) {
      img.src = inMem;
    }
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
  syncPetHabitatFromDashboard(summary, notifObj);
  const unread = Number(notifObj?.unread_count || 0);
  dashPet.unreadCount = unread;
  const unreadBadge = document.getElementById('dashPetUnreadBadge');
  if (unreadBadge) {
    unreadBadge.textContent = unread > 99 ? '99+' : String(unread);
    unreadBadge.hidden = unread <= 0;
  }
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
  const targetScore = Number(summary?.target_score || 90);
  if (summary && ptsLeft === 0 && Number(summary.total_score || 0) >= targetScore) {
    setPetMood('celebrate', 'Bạn đã đạt mục tiêu ĐRL rồi!');
    return;
  }
  setPetMood('idle', ptsLeft > 0 ? `Còn thiếu ${ptsLeft}đ để đạt mục tiêu ĐRL` : '');
}

/* ==========================================================================
   FREE-ROAMING PHYSICS RACCOON & CAVE SLEEP (`#dashboardRaccoon` + `#overviewPetCard`)
   ========================================================================== */
const dashPet = {
  wired: false,
  rafId: null,
  lastTs: 0,
  mode: 'sleep', // 'sleep' | 'entering_cave' | 'drag' | 'fall' | 'idle' | 'run' | 'climb' | 'card_drop' | 'card_approach' | 'card_climb' | 'card_cling' | 'notif_open'
  preNotifMode: null,
  notifMailPlayed: false,
  x: 0,
  y: 0,
  vx: 0,
  vy: 0,
  w: 156,
  h: 126,
  footPad: 9,
  facing: 1, // 1 = right, -1 = left
  standingEl: null,
  stateTimer: 2.2,
  frameIdx: 0,
  frameAccum: 0,
  pointerId: null,
  dragMoved: false,
  dragStartX: 0,
  dragStartY: 0,
  grabOffX: 0,
  grabOffY: 0,
  lastPointerX: 0,
  lastPointerY: 0,
  lastPointerTs: 0,
  unreadCount: 0,
  target: null, // { x, y, targetEl?, goCave?, age }
  climbWall: null, // { x, topY, side: 1|-1, el }
  climbCooldown: 0,
  landBounce: 0, // 0..1 damped squash-and-stretch on landing
  caveEnterProgress: 0,
  caveEnterStartX: 0,
  caveEnterStartY: 0,
  hoveredCardEl: null,
  navHoverEl: null,
  navHoverTimer: 0,
  navHoverSwitchedEl: null,
  analyzeEvent: null,
  analyzeTimer: 0,
  cardClingOffsetY: 16,
  cardClimbStartOffsetY: 80,
  bubbleHideTimer: 0,
};

function _dashPetFrameSrc(fname) {
  if (petCompanion.frameDataUrls && petCompanion.frameDataUrls[fname]) {
    return petCompanion.frameDataUrls[fname];
  }
  return `/assets/pet/${fname}?v=bin3`;
}

function _setDashPetSprite(stateName, idx) {
  const img = document.getElementById('dashboardRaccoonImg');
  if (!img) return;
  const list =
    (petCompanion.framesByMood && petCompanion.framesByMood[stateName]) ||
    PET_DEFAULT_FRAMES[stateName] ||
    PET_DEFAULT_FRAMES.idle;
  const fname = list[idx % list.length];
  if (fname) {
    const src = _dashPetFrameSrc(fname);
    if (img.getAttribute('data-frame') !== fname || (src.startsWith('data:') && !img.src.startsWith('data:'))) {
      img.src = src;
      img.setAttribute('data-frame', fname);
    }
  }
}

function _isOverviewActive() {
  const tabOverview = document.getElementById('tab-overview');
  return Boolean(tabOverview && tabOverview.classList.contains('active'));
}

function _getCaveSleepPos() {
  if (!_isOverviewActive()) return null;
  const cave = document.getElementById('overviewPetCard');
  if (!cave) return null;
  const r = cave.getBoundingClientRect();
  if (r.width < 20 || r.height < 20) return null;
  return {
    x: r.left + (r.width - dashPet.w) * 0.5,
    y: r.bottom - dashPet.h - Math.max(8, r.height * 0.08),
    rect: r,
  };
}

function _isOverCave(cx, cy) {
  if (!_isOverviewActive()) return false;
  const cave = document.getElementById('overviewPetCard');
  if (!cave) return false;
  const r = cave.getBoundingClientRect();
  if (r.width < 20 || r.height < 20) return false;
  return cx >= r.left && cx <= r.right && cy >= r.top && cy <= r.bottom;
}

function _collectOverviewPlatforms() {
  const plats = [];
  const selectors = [
    '.tab-view.active .card:not(.pet-habitat-card):not(.gcal-calendar-card)',
    '.tab-view.active .goal-banner',
    '.tab-view.active .accordion-item',
    '.tab-view.active .acc-section',
    '.tab-view.active .rec-mmr-card',
    '.tab-view.active .rec-cal-block',
    '.tab-view.active .gcal-month-pill',
    '.tab-view.active .gcal-month-cell',
    '.tab-view.active .rec-cal-head-cell',
    '.tab-view.active .rec-cal-legend-panel',
    '.tab-view.active .tt-day-col',
    '.tab-view.active .search-box',
  ];
  const seen = new Set();
  document.querySelectorAll(selectors.join(', ')).forEach((el) => {
    if (seen.has(el)) return;
    seen.add(el);
    if (el.offsetParent === null) return;
    const r = el.getBoundingClientRect();
    const isCalSlot =
      el.classList.contains('rec-cal-block') ||
      el.classList.contains('gcal-month-pill') ||
      el.classList.contains('gcal-month-cell');
    const minW = isCalSlot ? 32 : 48;
    const minH = isCalSlot ? 16 : 20;
    if (r.width > minW && r.height > minH && r.top > 56 && r.top < window.innerHeight + 24) {
      plats.push({ el, left: r.left, right: r.right, top: r.top, bottom: r.bottom });
    }
  });
  // Sort top-to-bottom so swept landing hits the highest platform first
  plats.sort((a, b) => a.top - b.top);
  return plats;
}

function _pulseScheduleSlotImpact(el) {
  if (!el) return;
  if (
    !el.classList.contains('rec-cal-block') &&
    !el.classList.contains('gcal-month-pill') &&
    !el.classList.contains('gcal-month-cell')
  ) {
    return;
  }
  el.classList.remove('is-pet-landed');
  void el.offsetWidth;
  el.classList.add('is-pet-landed');
  window.setTimeout(() => el.classList.remove('is-pet-landed'), 400);
}

function _findGapJumpPlatform(fromEl, fromRect, dir) {
  const plats = _collectOverviewPlatforms();
  let best = null;
  let bestDist = Infinity;
  for (const p of plats) {
    if (p.el === fromEl) continue;
    const gap = dir > 0 ? p.left - fromRect.right : fromRect.left - p.right;
    const dy = p.top - fromRect.top; // negative = higher card, positive = lower card
    if (gap >= -18 && gap <= 240 && dy >= -140 && dy <= 180) {
      const score = Math.max(0, gap) + Math.abs(dy) * 0.45;
      if (score < bestDist) {
        bestDist = score;
        best = { plat: p, gap: Math.max(24, gap), dy };
      }
    }
  }
  return best;
}

function _launchGapJump(dir, gapInfo) {
  const g = 1550;
  // Choose upward impulse enough to clear higher cards or arc gracefully over flat gaps
  const lift = gapInfo ? Math.max(60, -gapInfo.dy + 52) : 65;
  const vy = -Math.min(640, Math.max(380, Math.sqrt(2 * g * lift)));
  const dy = gapInfo ? gapInfo.dy : 0;
  const disc = Math.max(0, vy * vy + 2 * g * Math.max(0, dy));
  const airTime = Math.max(0.32, (-vy + Math.sqrt(disc)) / g);
  const travel = gapInfo ? gapInfo.gap + 56 : 140;
  const vx = dir * Math.min(480, Math.max(210, travel / airTime));

  dashPet.standingEl = null;
  dashPet.mode = 'fall';
  dashPet.vy = vy;
  dashPet.vx = vx;
  dashPet.facing = dir;
}

function _applyDashPetDom(el, extraScale = 1) {
  let sx = extraScale;
  let sy = extraScale;
  if (dashPet.landBounce > 0 && dashPet.mode !== 'drag' && dashPet.mode !== 'fall') {
    // Damped squash -> pop stretch -> settle (t goes 0 -> 1 as landBounce decays 1 -> 0)
    const t = 1 - dashPet.landBounce;
    const wave = Math.sin(t * Math.PI * 2.0) * Math.pow(1 - t, 1.35);
    sx *= 1 + 0.16 * wave;
    sy *= 1 - 0.18 * wave;
  }
  const scaleStr = Math.abs(sx - 1) > 0.002 || Math.abs(sy - 1) > 0.002
    ? ` scale(${sx.toFixed(3)}, ${sy.toFixed(3)})`
    : '';
  el.style.transform = `translate3d(${Math.round(dashPet.x)}px, ${Math.round(dashPet.y)}px, 0)${scaleStr}`;
  el.classList.toggle('is-flipped', dashPet.facing < 0);
  el.classList.toggle('is-dragging', dashPet.mode === 'drag');
}

function _spawnDashPetRipple(clientX, clientY) {
  const dot = document.createElement('span');
  dot.className = 'dash-pet-click-ripple';
  dot.style.left = `${clientX}px`;
  dot.style.top = `${clientY}px`;
  document.body.appendChild(dot);
  window.setTimeout(() => dot.remove(), 500);
}

function _findEventCardUnderPoint(cx, cy) {
  const cards = document.querySelectorAll(
    '.tab-view.active .event-card[data-event-id], .tab-view.active .history-event-row[data-event-id], .tab-view.active .rec-cal-block, .tab-view.active .gcal-month-pill'
  );
  for (const card of cards) {
    if (card.offsetParent === null) continue;
    const r = card.getBoundingClientRect();
    if (cx >= r.left && cx <= r.right && cy >= r.top && cy <= r.bottom) {
      return card;
    }
  }
  return null;
}

function _clearHoveredEventCard() {
  if (dashPet.hoveredCardEl) {
    dashPet.hoveredCardEl.classList.remove('is-pet-drop-target');
    dashPet.hoveredCardEl = null;
  }
}

function _findNavTabUnderPoint(px, py) {
  const tabs = document.querySelectorAll('.top-nav .nav-tab-btn');
  for (const btn of tabs) {
    if (btn.offsetParent === null) continue;
    const r = btn.getBoundingClientRect();
    if (px >= r.left - 4 && px <= r.right + 4 && py >= r.top - 10 && py <= r.bottom + 14) {
      return btn;
    }
  }
  return null;
}

function _clearNavHover() {
  if (dashPet.navHoverEl) {
    dashPet.navHoverEl.classList.remove('is-pet-nav-hover');
    dashPet.navHoverEl = null;
  }
  dashPet.navHoverTimer = 0;
  dashPet.navHoverSwitchedEl = null;
}

function closeDashPetBubble() {
  const b = document.getElementById('dashPetChatBubble');
  if (b) b.hidden = true;
  dashPet.bubbleHideTimer = 0;
  if (
    dashPet.mode === 'card_drop' ||
    dashPet.mode === 'card_approach' ||
    dashPet.mode === 'card_climb' ||
    dashPet.mode === 'card_cling' ||
    dashPet.mode === 'hist_drop' ||
    dashPet.mode === 'hist_approach' ||
    dashPet.mode === 'hist_climb' ||
    dashPet.mode === 'hist_climb_read'
  ) {
    dashPet.standingEl = null;
    dashPet.mode = 'fall';
    dashPet.vy = 0;
    dashPet.vx = 0;
  }
}

function _positionDashPetBubble() {
  const b = document.getElementById('dashPetChatBubble');
  if (!b || b.hidden) return;
  const bw = b.offsetWidth || 372;
  const bh = b.offsetHeight || 150;
  const cx = dashPet.x + dashPet.w * 0.5;
  const left = Math.max(12, Math.min(window.innerWidth - bw - 12, Math.round(cx - bw * 0.5)));
  const placeBelow = dashPet.mode === 'hist_climb_read';
  let top;
  if (placeBelow) {
    const petVisualBottom = dashPet.y + dashPet.h;
    top = Math.min(window.innerHeight - bh - 12, Math.round(petVisualBottom + 10));
    if (top < petVisualBottom - 12 && dashPet.y - bh - 12 >= 72) {
      top = Math.max(72, Math.round(dashPet.y - bh - 10));
    }
  } else {
    top = Math.max(72, Math.round(dashPet.y - bh - 12));
  }
  b.style.left = `${left}px`;
  b.style.top = `${top}px`;
}

function _showDashPetBubble({ tone = 'thinking', verdict = '', title = '', reasons = [] }) {
  const b = document.getElementById('dashPetChatBubble');
  if (!b) return;
  const reasonsHtml = reasons.length
    ? `<ul class="dash-pet-chat-reasons">${reasons.map((r) => `<li>${escapeHtml(r)}</li>`).join('')}</ul>`
    : '';
  b.innerHTML = `
    <div class="dash-pet-chat-head">
      <span class="dash-pet-verdict is-${escapeHtml(tone)}">${escapeHtml(verdict)}</span>
      <button type="button" class="dash-pet-chat-close" aria-label="Đóng" onclick="closeDashPetBubble()">✕</button>
    </div>
    ${title ? `<div class="dash-pet-chat-title">${escapeHtml(title)}</div>` : ''}
    ${reasonsHtml}
  `;
  b.hidden = false;
  _positionDashPetBubble();
}

function _evaluateEventSuitability(ev) {
  if (!ev) {
    return {
      tone: 'warn',
      verdict: 'Không có dữ liệu',
      title: 'Không tìm thấy thông tin hoạt động',
      reasons: ['Thử thả gấu mèo lên một thẻ hoạt động khác nhé.'],
    };
  }

  const title = ev.title || 'Hoạt động ĐRL';
  const isRegClosed = typeof isClientRegistrationClosed === 'function' && isClientRegistrationClosed(ev);
  const hasConflict = Boolean(ev.schedule_conflict || ev.has_conflict);
  const score = Number(ev.score_total);
  const gain = Number(ev.gain);
  const fit = Number(ev.fit);
  const interest = Number(ev.interested ?? ev.interest);
  const urgency = Number(ev.urgency);
  const pts = Number(ev.estimated_points ?? ev.credit_points ?? ev.points ?? 0);
  const catId = Number(ev.category_id || 0);

  // Check if user's rubric category still needs points
  let catNeedText = '';
  let catFull = false;
  const cats = state.dashboard?.summary?.categories || [];
  if (catId && cats.length) {
    const match = cats.find((c) => Number(c.category_id ?? c.id) === catId);
    if (match) {
      const earned = Number(match.earned ?? match.score ?? 0);
      const cap = Number(match.max_score ?? match.cap ?? 0);
      if (cap > 0 && earned >= cap) {
        catFull = true;
        catNeedText = `Mục ${catId} của bạn đã đạt trần (${earned}/${cap}đ).`;
      } else if (cap > 0) {
        catNeedText = `Mục ${catId} còn thiếu ${Math.max(0, cap - earned)}đ (hoạt động cộng +${pts || '?'}đ).`;
      }
    }
  }

  const reasons = [];
  if (isRegClosed) {
    reasons.push('Hoạt động này đã hết hạn đăng ký.');
    return { tone: 'bad', verdict: 'Đã quá hạn đăng ký', title, reasons };
  }
  if (hasConflict) {
    reasons.push('Bị trùng giờ với lịch trên Google Calendar của bạn.');
  }
  if (catNeedText) {
    reasons.push(catNeedText);
  } else if (pts > 0) {
    reasons.push(`Dự kiến cộng +${pts} điểm rèn luyện${catId ? ` (Mục ${catId})` : ''}.`);
  }
  if (!Number.isNaN(interest) && interest >= 0.65) {
    reasons.push('Rất khớp với chủ đề & sở thích của bạn.');
  } else if (!Number.isNaN(interest) && interest < 0.3) {
    reasons.push('Ít liên quan đến nhóm sở thích bạn đã chọn.');
  }
  if (!Number.isNaN(fit) && fit >= 0.7 && !hasConflict) {
    reasons.push('Thời gian và hình thức thuận tiện với lịch học.');
  }
  if (!Number.isNaN(urgency) && urgency >= 0.7) {
    reasons.push('Sắp hết hạn đăng ký — nên chốt sớm nếu muốn đi.');
  }
  if (ev.is_online) {
    reasons.push('Hình thức Online, dễ sắp xếp tham gia.');
  }
  if (!reasons.length) {
    reasons.push('Hoạt động đang mở đăng ký và phù hợp để tích lũy ĐRL.');
  }

  let tone = 'good';
  let verdict = 'Khá phù hợp';
  if (hasConflict) {
    tone = 'bad';
    verdict = 'Trùng lịch học!';
  } else if (catFull && (Number.isNaN(interest) || interest < 0.65)) {
    tone = 'warn';
    verdict = 'Chưa thật sự tối ưu';
  } else if ((!Number.isNaN(score) && score >= 0.68) || (!Number.isNaN(gain) && gain >= 0.6 && !catFull)) {
    tone = 'great';
    verdict = 'Rất phù hợp với bạn!';
  } else if (!Number.isNaN(score) && score < 0.42) {
    tone = 'warn';
    verdict = 'Cân nhắc thêm';
  }

  return { tone, verdict, title, reasons: reasons.slice(0, 3) };
}

function _startAnalyzeEventCard(cardEl, eventId) {
  const eid = Number(eventId);
  const ev =
    (state.allEvents || []).find((e) => Number(e.event_id) === eid) ||
    (state.filteredEvents || []).find((e) => Number(e.event_id) === eid) ||
    null;

  closeDashPetBubble();

  // Smoothly center the analyzed event card in the viewport so the pet and chat bubble stay clearly visible
  try {
    cardEl.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'nearest' });
  } catch (_) {
    cardEl.scrollIntoView(true);
  }

  const r = cardEl.getBoundingClientRect();
  const targetOffsetY = Math.max(8, Math.min(34, (r.height - dashPet.h) * 0.2));
  const dropFloorOffsetY = Math.max(targetOffsetY + 28, r.height - dashPet.h + dashPet.footPad);
  const rightEdgeX = Math.min(window.innerWidth - dashPet.w + 10, r.right - dashPet.w * 0.34);
  const bottomLandY = Math.min(window.innerHeight - dashPet.h + dashPet.footPad, Math.max(68, r.top + dropFloorOffsetY));

  const dx = rightEdgeX - dashPet.x;
  const dy = Math.max(0, bottomLandY - dashPet.y);
  const g = 2200;
  // Give a snappy little hop toward the right side while falling
  const vy = dy < 36 ? -260 : -140;
  const flightT = Math.max(0.22, (-vy + Math.sqrt(Math.max(0, vy * vy + 2 * g * dy))) / g);
  const vx = Math.max(-720, Math.min(720, dx / flightT));

  dashPet.standingEl = cardEl;
  dashPet.cardClingOffsetY = targetOffsetY;
  dashPet.cardClimbStartOffsetY = dropFloorOffsetY;
  dashPet.vx = vx;
  dashPet.vy = vy;
  dashPet.facing = dx >= 0 ? 1 : -1;
  dashPet.mode = 'card_drop';
  dashPet.analyzeEvent = ev;
  dashPet.analyzeTimer = 0.52;
  dashPet.frameIdx = 0;
  dashPet.frameAccum = 0;
  dashPet.bubbleHideTimer = 0;
}

function _showDashPetEvidencePopup(ev, files, eventId) {
  const b = document.getElementById('dashPetChatBubble');
  if (!b) return;
  const eid = Number(eventId);
  const title = ev?.title || `Hoạt động #${eid}`;
  const list = Array.isArray(files) ? files : [];

  if (!list.length) {
    b.innerHTML = `
      <div class="dash-pet-chat-head">
        <span class="dash-pet-verdict is-warn">Chưa có minh chứng!</span>
        <button type="button" class="dash-pet-chat-close" aria-label="Đóng" onclick="closeDashPetBubble()">✕</button>
      </div>
      <div class="dash-pet-chat-title">${escapeHtml(title)}</div>
      <ul class="dash-pet-chat-reasons">
        <li>Mình lục tung thùng rác rồi mà vẫn chưa thấy minh chứng nào cho hoạt động này.</li>
      </ul>
      <div class="dash-pet-ev-actions">
        <span style="font-size:11.5px; color:var(--muted);">Bổ sung để đảm bảo điểm ĐRL</span>
        <button type="button" class="btn btn-primary btn-sm" onclick="closeDashPetBubble(); openEvidenceModal(${eid});">
          Tải minh chứng
        </button>
      </div>
    `;
    b.hidden = false;
    _positionDashPetBubble();
    return;
  }

  const first = list[0];
  const ftype = String(first.file_type || '').toUpperCase();
  const isImage =
    ftype === 'PNG' ||
    ftype === 'JPG' ||
    ftype === 'JPEG' ||
    ftype === 'WEBP' ||
    ftype === 'GIF' ||
    /\.(png|jpe?g|webp|gif)$/i.test(String(first.filename || ''));
  const fileUrl = first.url || '';
  const previewBody = isImage && fileUrl
    ? `<a href="${escapeHtml(fileUrl)}" target="_blank" rel="noopener noreferrer" title="Mở ảnh gốc">
         <img src="${escapeHtml(fileUrl)}" alt="${escapeHtml(first.filename || 'Minh chứng')}" class="dash-pet-ev-img" />
       </a>`
    : `<div class="dash-pet-ev-pdf-box">
         <span class="file-type-box pdf" aria-hidden="true" style="width:32px;height:32px;flex-shrink:0;">
           <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/></svg>
         </span>
         <div style="min-width:0; flex:1;">
           <div class="dash-pet-ev-fname">${escapeHtml(first.filename || 'Minh chứng.pdf')}</div>
           <div style="font-size:11.5px; color:var(--muted);">${escapeHtml(ftype || 'PDF')}${first.size_bytes ? ` · ${escapeHtml(formatBytes(first.size_bytes))}` : ''}</div>
         </div>
         ${fileUrl ? `<a class="btn btn-outline btn-sm" href="${escapeHtml(fileUrl)}" target="_blank" rel="noopener noreferrer">Xem ↗</a>` : ''}
       </div>`;

  const extraCount = list.length - 1;
  b.innerHTML = `
    <div class="dash-pet-chat-head">
      <span class="dash-pet-verdict is-good">Tìm thấy ${list.length} minh chứng!</span>
      <button type="button" class="dash-pet-chat-close" aria-label="Đóng" onclick="closeDashPetBubble()">✕</button>
    </div>
    <div class="dash-pet-chat-title">${escapeHtml(title)}</div>
    <div class="dash-pet-ev-preview">
      ${previewBody}
      ${isImage ? `
        <div class="dash-pet-ev-meta">
          <span class="dash-pet-ev-fname" title="${escapeHtml(first.filename || '')}">${escapeHtml(first.filename || 'Minh chứng')}</span>
          ${fileUrl ? `<a href="${escapeHtml(fileUrl)}" target="_blank" rel="noopener noreferrer" style="color:var(--brand); font-weight:600; flex-shrink:0;">Xem lớn ↗</a>` : ''}
        </div>
      ` : ''}
    </div>
    <div class="dash-pet-ev-actions">
      <span style="font-size:11.5px; color:var(--muted);">${extraCount > 0 ? `+${extraCount} tệp khác` : 'Đã đính kèm minh chứng'}</span>
      <button type="button" class="btn btn-outline btn-sm" onclick="closeDashPetBubble(); openEvidenceModal(${eid});">
        Quản lý minh chứng
      </button>
    </div>
  `;
  b.hidden = false;
  _positionDashPetBubble();
}

function _startHistoryAppleClimb(rowEl, eventId) {
  const eid = Number(eventId);
  const { ev } = findEventAndSubscription(eid);
  const isDoneBeforeEnd = rowEl.getAttribute('data-done-before-end') === '1';
  const rowPts = Number(rowEl.getAttribute('data-points') || 0);
  const rowEndTime = rowEl.getAttribute('data-end-time') || ev?.event_end_datetime || '';

  closeDashPetBubble();
  try {
    rowEl.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'nearest' });
  } catch (_) {
    rowEl.scrollIntoView(true);
  }

  const r = rowEl.getBoundingClientRect();
  const boardEl = rowEl.closest('.acc-section') || rowEl;
  const boardRight = boardEl.getBoundingClientRect().right;
  const climbEdgeX = Math.min(window.innerWidth - dashPet.w * 0.44, boardRight - dashPet.w * 0.44);
  const landY = Math.min(
    window.innerHeight - dashPet.h + dashPet.footPad,
    Math.max(68, r.bottom - dashPet.h + dashPet.footPad)
  );
  const dx = climbEdgeX - dashPet.x;
  const dy = Math.max(0, landY - dashPet.y);
  const g = 2200;
  const vy = dy < 36 ? -240 : -140;
  const flightT = Math.max(0.22, (-vy + Math.sqrt(Math.max(0, vy * vy + 2 * g * dy))) / g);
  const vx = Math.max(-720, Math.min(720, dx / flightT));

  dashPet.standingEl = rowEl;
  dashPet.vx = vx;
  dashPet.vy = vy;
  dashPet.facing = dx >= 0 ? 1 : -1;
  dashPet.mode = 'hist_drop';
  dashPet.analyzeEvent = ev || { event_id: eid, title: `Hoạt động #${eid}` };
  dashPet.histDoneBeforeEnd = isDoneBeforeEnd;
  dashPet.histPoints = rowPts;
  dashPet.histEndTime = rowEndTime;
  dashPet.histClimbTimer = 0.48;
  dashPet.frameIdx = 0;
  dashPet.frameAccum = 0;
  dashPet.bubbleHideTimer = 0;
}

function _startInspectScheduleSlot(slotEl) {
  closeDashPetBubble();
  try {
    slotEl.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'nearest' });
  } catch (_) {
    slotEl.scrollIntoView(true);
  }
  const r = slotEl.getBoundingClientRect();
  dashPet.standingEl = slotEl;
  dashPet.x = Math.max(0, Math.min(window.innerWidth - dashPet.w, r.left + (r.width - dashPet.w) * 0.5));
  dashPet.y = Math.max(68, r.top - dashPet.h + dashPet.footPad);
  dashPet.vx = 0;
  dashPet.vy = 0;
  dashPet.mode = 'idle';
  dashPet.landBounce = 1.0;
  dashPet.stateTimer = 5.0;
  dashPet.frameIdx = 0;
  dashPet.frameAccum = 0;
  _pulseScheduleSlotImpact(slotEl);

  const kind = slotEl.getAttribute('data-slot-kind') || 'personal-busy';
  const title = slotEl.getAttribute('data-slot-title') || slotEl.getAttribute('title') || 'Lịch cá nhân';
  const timeLabel = slotEl.getAttribute('data-slot-time') || '';
  if (kind === 'personal-exam') {
    _showDashPetBubble({
      tone: 'warn',
      verdict: 'Lịch thi quan trọng!',
      title,
      reasons: [
        timeLabel ? `Khung giờ: ${timeLabel}` : 'Hãy dành thời gian ôn tập thật tốt nhé!',
        'Mình sẽ tự động tránh xếp hoạt động ĐRL trùng giờ thi này.',
      ],
    });
  } else if (kind === 'personal-free') {
    _showDashPetBubble({
      tone: 'good',
      verdict: 'Khung giờ rảnh',
      title,
      reasons: [
        timeLabel ? `Khung giờ: ${timeLabel}` : 'Trạng thái: Rảnh trên Google Calendar.',
        'Bạn có thể tranh thủ tham gia thêm hoạt động ĐRL trong khoảng thời gian này!',
      ],
    });
  } else {
    _showDashPetBubble({
      tone: 'ok',
      verdict: 'Lịch cá nhân (Bận)',
      title,
      reasons: [
        timeLabel ? `Khung giờ: ${timeLabel}` : 'Đã ghi nhận lịch bận của bạn.',
        'Bộ Lập kế hoạch tuần sẽ né khung giờ này để tránh trùng lịch.',
      ],
    });
  }
  dashPet.bubbleHideTimer = 8.0;
}

function _startEnteringCave() {
  const pos = _getCaveSleepPos();
  if (!pos) {
    dashPet.mode = 'sleep';
    return;
  }
  dashPet.mode = 'entering_cave';
  dashPet.target = null;
  dashPet.climbWall = null;
  dashPet.standingEl = null;
  dashPet.vx = 0;
  dashPet.vy = 0;
  dashPet.facing = 1;
  dashPet.frameIdx = 0;
  dashPet.frameAccum = 0;
  dashPet.caveEnterProgress = 0;
  // Start at the mouth/front edge of the cave so walk_back visibly walks INTO the hollow
  dashPet.caveEnterStartX = pos.x;
  dashPet.caveEnterStartY = Math.min(window.innerHeight - dashPet.h, pos.rect.bottom - dashPet.h + 10);
  dashPet.x = dashPet.caveEnterStartX;
  dashPet.y = dashPet.caveEnterStartY;
}

function _resolveClickTarget(clientX, clientY) {
  const plats = _collectOverviewPlatforms();
  // 1. If user clicked inside a card (or just above its top edge), snap onto that card's top surface
  for (const p of plats) {
    const r = p.el.getBoundingClientRect();
    if (clientX >= r.left && clientX <= r.right && clientY >= r.top - 26 && clientY <= r.bottom) {
      const clampedX = Math.max(r.left + 22, Math.min(r.right - 22, clientX));
      return { x: clampedX, y: r.top, targetEl: p.el, goCave: false, age: 0 };
    }
  }
  // 2. Otherwise (empty gap between cards / background), snap down to the nearest real surface below the click
  let bestTop = window.innerHeight;
  let bestEl = null;
  for (const p of plats) {
    if (clientX >= p.left + 12 && clientX <= p.right - 12 && p.top >= clientY && p.top < bestTop) {
      bestTop = p.top;
      bestEl = p.el;
    }
  }
  const clampedX = Math.max(dashPet.w * 0.5, Math.min(window.innerWidth - dashPet.w * 0.5, clientX));
  return { x: clampedX, y: bestTop, targetEl: bestEl, goCave: false, age: 0 };
}

function _findBestClimbWall(currentCenterX, currentFeetY, target) {
  const walls = [];
  const plats = _collectOverviewPlatforms();
  // Prefer the exact target card's left/right walls if climbing onto a specific card
  const candidates = target.targetEl
    ? plats.filter((p) => p.el === target.targetEl)
    : plats.filter((p) => {
        const r = p.el.getBoundingClientRect();
        return r.top < currentFeetY - 22 && r.bottom > target.y - 20;
      });

  const pool = candidates.length ? candidates : plats;
  for (const p of pool) {
    const r = p.el.getBoundingClientRect();
    if (r.top < currentFeetY - 22) {
      walls.push({
        x: r.left - dashPet.w * 0.56,
        topY: r.top,
        side: 1,
        el: p.el,
        landX: r.left + 14,
      });
      walls.push({
        x: r.right - dashPet.w * 0.44,
        topY: r.top,
        side: -1,
        el: p.el,
        landX: r.right - dashPet.w - 14,
      });
    }
  }
  if (!walls.length) {
    walls.push({ x: -10, topY: Math.max(72, target.y), side: -1, el: null, landX: 16 });
    walls.push({
      x: window.innerWidth - dashPet.w + 10,
      topY: Math.max(72, target.y),
      side: 1,
      el: null,
      landX: window.innerWidth - dashPet.w - 16,
    });
  }

  let best = null;
  let bestScore = Infinity;
  for (const w of walls) {
    const wallCenterX = w.x + dashPet.w * 0.5;
    const distFromPet = Math.abs(wallCenterX - currentCenterX);
    const distToTarget = Math.abs(wallCenterX - target.x);
    const score = distFromPet * 0.75 + distToTarget * 0.45;
    if (score < bestScore) {
      bestScore = score;
      best = w;
    }
  }
  return best;
}

function _tickDashPet(ts) {
  dashPet.rafId = window.requestAnimationFrame(_tickDashPet);
  const el = document.getElementById('dashboardRaccoon');
  if (!el) return;

  const inCave = dashPet.mode === 'sleep' || dashPet.mode === 'entering_cave';
  const shouldShow = !document.hidden && (!inCave || _isOverviewActive());
  el.hidden = !shouldShow;
  if (!shouldShow) {
    dashPet.lastTs = ts;
    return;
  }

  const dt = dashPet.lastTs ? Math.min(0.04, Math.max(0.001, (ts - dashPet.lastTs) / 1000)) : 0.016;
  dashPet.lastTs = ts;
  if (dashPet.climbCooldown > 0) dashPet.climbCooldown = Math.max(0, dashPet.climbCooldown - dt);
  if (dashPet.landBounce > 0) dashPet.landBounce = Math.max(0, dashPet.landBounce - dt / 0.28);
  if (dashPet.bubbleHideTimer > 0) {
    dashPet.bubbleHideTimer = Math.max(0, dashPet.bubbleHideTimer - dt);
    if (dashPet.bubbleHideTimer === 0) closeDashPetBubble();
  }
  if (dashPet.target) {
    dashPet.target.age = (dashPet.target.age || 0) + dt;
    // Keep target.y synced if targetEl moved on scroll
    if (dashPet.target.targetEl) {
      const tr = dashPet.target.targetEl.getBoundingClientRect();
      dashPet.target.y = tr.top;
    }
    // Safety timeout so an unreachable gap can never loop forever
    if (dashPet.target.age > 6.5) {
      dashPet.target = null;
    }
  }

  const navEl = document.querySelector('.top-nav');
  const minY = (navEl ? navEl.getBoundingClientRect().bottom : 66) + 2;
  const maxX = Math.max(0, window.innerWidth - dashPet.w);
  const floorY = window.innerHeight - dashPet.h + dashPet.footPad;

  if (dashPet.mode === 'entering_cave') {
    const pos = _getCaveSleepPos();
    if (!pos) {
      dashPet.mode = 'sleep';
      return;
    }
    dashPet.caveEnterProgress = Math.min(1, dashPet.caveEnterProgress + dt / 0.68);
    const t = dashPet.caveEnterProgress;
    const ease = 1 - Math.pow(1 - t, 2);
    dashPet.x = dashPet.caveEnterStartX + (pos.x - dashPet.caveEnterStartX) * ease;
    dashPet.y = dashPet.caveEnterStartY + (pos.y - dashPet.caveEnterStartY) * ease;
    dashPet.facing = 1;

    dashPet.frameAccum += dt;
    if (dashPet.frameAccum >= 0.095) {
      dashPet.frameAccum = 0;
      dashPet.frameIdx = (dashPet.frameIdx + 1) % 6;
    }
    _setDashPetSprite('walk_back', dashPet.frameIdx);
    _applyDashPetDom(el, 1 - 0.08 * ease);

    if (dashPet.caveEnterProgress >= 1) {
      dashPet.mode = 'sleep';
      dashPet.x = pos.x;
      dashPet.y = pos.y;
      dashPet.frameIdx = 0;
      dashPet.frameAccum = 0;
    }
    return;
  }

  if (dashPet.mode === 'sleep') {
    const pos = _getCaveSleepPos();
    if (!pos) {
      el.hidden = true;
      return;
    }
    dashPet.x = pos.x;
    dashPet.y = pos.y;
    dashPet.facing = 1;
    dashPet.frameAccum += dt;
    if (dashPet.frameAccum >= 0.52) {
      dashPet.frameAccum = 0;
      dashPet.frameIdx = (dashPet.frameIdx + 1) % 3;
    }
    _setDashPetSprite('sleep', dashPet.frameIdx);
    _applyDashPetDom(el);
    return;
  }

  if (
    dashPet.mode === 'hist_drop' ||
    dashPet.mode === 'hist_approach' ||
    dashPet.mode === 'hist_climb' ||
    dashPet.mode === 'hist_climb_read'
  ) {
    const stillVisible =
      dashPet.standingEl &&
      dashPet.standingEl.isConnected &&
      dashPet.standingEl.offsetParent !== null &&
      Boolean(dashPet.standingEl.closest('.tab-view.active'));
    if (!stillVisible) {
      closeDashPetBubble();
      dashPet.standingEl = null;
      dashPet.mode = 'fall';
      return;
    }

    const r = dashPet.standingEl.getBoundingClientRect();
    const boardEl = dashPet.standingEl.closest('.acc-section') || dashPet.standingEl;
    const boardRight = boardEl.getBoundingClientRect().right;
    // Match _findBestClimbWall right-wall anchor (0.44) for climb_0..3, and paw anchor (0.30) for climb_bin
    const climbEdgeX = Math.min(window.innerWidth - dashPet.w * 0.44, boardRight - dashPet.w * 0.44);
    const binEdgeX = Math.min(window.innerWidth - dashPet.w * 0.35, boardRight - dashPet.w * 0.30);
    // Run on the exact bottom line of the row, then climb up to row center
    const climbStartY = Math.min(floorY, Math.max(minY, r.bottom - dashPet.h + dashPet.footPad));
    const clingY = Math.min(floorY, Math.max(minY, Math.min(climbStartY - 24, r.top + (r.height - dashPet.h) * 0.5)));
    dashPet.frameAccum += dt;

    if (dashPet.mode === 'hist_drop') {
      dashPet.vy += 2200 * dt;
      dashPet.x += dashPet.vx * dt;
      dashPet.y += dashPet.vy * dt;
      if ((dashPet.vx > 0 && dashPet.x >= climbEdgeX) || (dashPet.vx < 0 && dashPet.x <= climbEdgeX)) {
        dashPet.x = climbEdgeX;
        dashPet.vx = 0;
      }
      if (dashPet.y >= climbStartY && dashPet.vy >= 0) {
        dashPet.y = climbStartY;
        dashPet.vy = 0;
        dashPet.vx = 0;
        dashPet.landBounce = 0.8;
        dashPet.mode = 'hist_approach';
        dashPet.frameIdx = 0;
        dashPet.frameAccum = 0;
      } else {
        _setDashPetSprite('jump', dashPet.vy < -40 ? 2 : dashPet.vy < 140 ? 3 : 1);
      }
    } else if (dashPet.mode === 'hist_approach') {
      dashPet.y = climbStartY;
      const dx = climbEdgeX - dashPet.x;
      if (Math.abs(dx) <= 10) {
        dashPet.x = climbEdgeX;
        dashPet.facing = -1;
        dashPet.mode = 'hist_climb';
        dashPet.histClimbTimer = 0.48;
        dashPet.frameIdx = 0;
        dashPet.frameAccum = 0;
        _setDashPetSprite('climb', 0);
      } else {
        dashPet.facing = dx > 0 ? 1 : -1;
        const step = Math.min(Math.abs(dx), 420 * dt);
        dashPet.x += dashPet.facing * step;
        if (dashPet.frameAccum >= 0.07) {
          dashPet.frameAccum = 0;
          dashPet.frameIdx = (dashPet.frameIdx + 1) % 6;
        }
        _setDashPetSprite('run', dashPet.frameIdx);
      }
    } else if (dashPet.mode === 'hist_climb') {
      // Climb up flush along the board's right border
      dashPet.x = climbEdgeX;
      dashPet.facing = -1;
      dashPet.histClimbTimer = Math.max(0, (dashPet.histClimbTimer || 0) - dt);
      const t = 1 - dashPet.histClimbTimer / 0.48;
      const ease = 1 - Math.pow(1 - t, 2);
      dashPet.y = climbStartY + (clingY - climbStartY) * ease;
      if (dashPet.frameAccum >= 0.1) {
        dashPet.frameAccum = 0;
        dashPet.frameIdx = (dashPet.frameIdx + 1) % 4;
      }
      _setDashPetSprite('climb', dashPet.frameIdx);
      if (dashPet.histClimbTimer <= 0) {
        dashPet.y = clingY;
        dashPet.frameIdx = 0;
        dashPet.frameAccum = 0;
        if (dashPet.histDoneBeforeEnd) {
          dashPet.mode = 'hist_climb_read';
          dashPet.x = Math.min(window.innerWidth - dashPet.w * 0.35, boardRight - dashPet.w * 0.267);
          dashPet.facing = -1;
          dashPet.bubbleHideTimer = 10.0;
          _setDashPetSprite('climb_read', 0);
          const endLabel = dashPet.histEndTime ? formatDateTimeVN(dashPet.histEndTime) : '';
          const ptsText = Number(dashPet.histPoints || 0);
          _showDashPetBubble({
            tone: 'warn',
            verdict: 'Điểm dự tính (chưa qua thời gian kết thúc)',
            title: dashPet.analyzeEvent?.title || 'Hoạt động đang diễn ra',
            reasons: [
              `Điểm +${ptsText}đ hiện tại là điểm dự tính vì hoạt động chưa qua thời gian kết thúc${endLabel ? ` (${endLabel})` : ''}.`,
              'Điểm rèn luyện chính thức sẽ được cộng sau khi hoạt động kết thúc hoàn toàn!',
            ],
          });
        } else {
          dashPet.standingEl = null;
          dashPet.mode = 'fall';
          dashPet.vy = 0;
          dashPet.vx = 0;
        }
      }
    } else {
      // hist_climb_read: cling to the right edge of the completed-before-end row while reading book
      dashPet.x = Math.min(window.innerWidth - dashPet.w * 0.35, boardRight - dashPet.w * 0.267);
      dashPet.y = clingY;
      dashPet.facing = -1;
      if (dashPet.frameAccum >= 0.34) {
        dashPet.frameAccum = 0;
        dashPet.frameIdx = (dashPet.frameIdx + 1) % 4;
      }
      _setDashPetSprite('climb_read', dashPet.frameIdx);
    }

    _applyDashPetDom(el, 1);
    _positionDashPetBubble();
    return;
  }

  if (
    dashPet.mode === 'card_drop' ||
    dashPet.mode === 'card_approach' ||
    dashPet.mode === 'card_climb' ||
    dashPet.mode === 'card_cling'
  ) {
    const stillVisible =
      dashPet.standingEl &&
      dashPet.standingEl.isConnected &&
      dashPet.standingEl.offsetParent !== null &&
      Boolean(dashPet.standingEl.closest('.tab-view.active'));
    if (!stillVisible) {
      closeDashPetBubble();
      dashPet.standingEl = null;
      dashPet.mode = 'fall';
      return;
    }

    const r = dashPet.standingEl.getBoundingClientRect();
    const boardEl = dashPet.standingEl.closest('.acc-section') || dashPet.standingEl;
    const boardRight = boardEl.getBoundingClientRect().right;
    // Align the sprite's vertical pole (at ~26.7% from left when flipped) flush with the board's right outer border
    const rightEdgeX = Math.min(window.innerWidth - dashPet.w * 0.35, boardRight - dashPet.w * 0.267);
    const bottomLandY = Math.min(floorY, Math.max(minY, r.top + dashPet.cardClimbStartOffsetY));
    dashPet.frameAccum += dt;

    if (dashPet.mode === 'card_drop') {
      // Stage 1: Jump/fall directly toward the right edge of the card
      dashPet.vy += 2200 * dt;
      dashPet.x += dashPet.vx * dt;
      dashPet.y += dashPet.vy * dt;
      // Don't overshoot past rightEdgeX
      if ((dashPet.vx > 0 && dashPet.x >= rightEdgeX) || (dashPet.vx < 0 && dashPet.x <= rightEdgeX)) {
        dashPet.x = rightEdgeX;
        dashPet.vx = 0;
      }
      if (dashPet.y >= bottomLandY && dashPet.vy >= 0) {
        dashPet.y = bottomLandY;
        dashPet.vy = 0;
        dashPet.vx = 0;
        dashPet.landBounce = 0.8;
        dashPet.mode = 'card_approach';
        dashPet.frameIdx = 0;
        dashPet.frameAccum = 0;
      } else {
        _setDashPetSprite('jump', dashPet.vy < -40 ? 2 : dashPet.vy < 140 ? 3 : 1);
      }
    } else if (dashPet.mode === 'card_approach') {
      // Stage 2: Fast sprint to finish reaching the right edge if needed
      dashPet.y = bottomLandY;
      const dx = rightEdgeX - dashPet.x;
      if (Math.abs(dx) <= 10) {
        dashPet.x = rightEdgeX;
        dashPet.facing = -1;
        dashPet.mode = 'card_climb';
        dashPet.analyzeTimer = 0.52;
        dashPet.frameIdx = 0;
        dashPet.frameAccum = 0;
        _showDashPetBubble({
          tone: 'thinking',
          verdict: 'Đang đọc & phân tích...',
          title: dashPet.analyzeEvent?.title || 'Đang kiểm tra hoạt động...',
          reasons: ['Đang đối chiếu điểm ĐRL, sở thích và lịch học của bạn...'],
        });
      } else {
        dashPet.facing = dx > 0 ? 1 : -1;
        const step = Math.min(Math.abs(dx), 420 * dt);
        dashPet.x += dashPet.facing * step;
        if (dashPet.frameAccum >= 0.07) {
          dashPet.frameAccum = 0;
          dashPet.frameIdx = (dashPet.frameIdx + 1) % 6;
        }
        _setDashPetSprite('run', dashPet.frameIdx);
      }
    } else if (dashPet.mode === 'card_climb') {
      // Stage 3: Climb up the right edge of the card while reading
      dashPet.x = rightEdgeX;
      dashPet.facing = -1;
      dashPet.analyzeTimer = Math.max(0, dashPet.analyzeTimer - dt);
      const t = 1 - dashPet.analyzeTimer / 0.52;
      const ease = 1 - Math.pow(1 - t, 2);
      const curOffY =
        dashPet.cardClimbStartOffsetY +
        (dashPet.cardClingOffsetY - dashPet.cardClimbStartOffsetY) * ease;
      dashPet.y = Math.max(minY, r.top + curOffY);

      if (dashPet.frameAccum >= 0.11) {
        dashPet.frameAccum = 0;
        dashPet.frameIdx = (dashPet.frameIdx + 1) % 4;
      }
      _setDashPetSprite('climb_read', dashPet.frameIdx);

      if (dashPet.analyzeTimer <= 0) {
        const verdictObj = _evaluateEventSuitability(dashPet.analyzeEvent);
        _showDashPetBubble(verdictObj);
        dashPet.mode = 'card_cling';
        dashPet.bubbleHideTimer = 14.0;
        dashPet.frameIdx = 0;
        dashPet.frameAccum = 0;
      }
    } else {
      // Stick comfortably to the right border of the card while reading
      dashPet.x = rightEdgeX;
      dashPet.facing = -1;
      dashPet.y = Math.max(minY, r.top + dashPet.cardClingOffsetY);
      if (dashPet.frameAccum >= 0.34) {
        dashPet.frameAccum = 0;
        dashPet.frameIdx = (dashPet.frameIdx + 1) % 4;
      }
      _setDashPetSprite('climb_read', dashPet.frameIdx);
    }

    _applyDashPetDom(el);
    _positionDashPetBubble();
    return;
  }

  if (dashPet.mode === 'notif_open') {
    const np = document.getElementById('notifPopover');
    if (!np || np.hidden) {
      // Notifications closed -> restore previous mode (sleep if in cave, otherwise idle)
      dashPet.mode = dashPet.preNotifMode === 'sleep' ? 'sleep' : 'idle';
      dashPet.preNotifMode = null;
      dashPet.stateTimer = 1.6 + Math.random() * 1.8;
      dashPet.frameIdx = 0;
      dashPet.frameAccum = 0;
      _applyDashPetDom(el);
      return;
    }

    // Keep anchored to cave or card if page scrolls while reading notifications
    if (dashPet.preNotifMode === 'sleep') {
      const pos = _getCaveSleepPos();
      if (pos) {
        dashPet.x = pos.x;
        dashPet.y = pos.y;
      }
    } else if (dashPet.standingEl && dashPet.standingEl.isConnected && dashPet.standingEl.offsetParent !== null) {
      const r = dashPet.standingEl.getBoundingClientRect();
      dashPet.y = Math.max(minY, r.top - dashPet.h + dashPet.footPad);
    }

    dashPet.frameAccum += dt;
    // Standing still in idle while notifications remain open (no running/moving)
    if (dashPet.frameAccum >= 0.36) {
      dashPet.frameAccum = 0;
      dashPet.frameIdx = (dashPet.frameIdx + 1) % 5;
    }
    _setDashPetSprite('idle', dashPet.frameIdx);

    _applyDashPetDom(el);
    _positionNotifPopoverNearPet();
    return;
  }

  if (dashPet.mode === 'drag') {
    dashPet.frameAccum += dt;
    if (dashPet.frameAccum >= 0.14) {
      dashPet.frameAccum = 0;
      dashPet.frameIdx = (dashPet.frameIdx + 1) % 2;
    }
    // 0.5s dwell on a top-nav tab while dragging switches to that page!
    if (dashPet.navHoverEl && dashPet.navHoverEl !== dashPet.navHoverSwitchedEl) {
      dashPet.navHoverTimer += dt;
      if (dashPet.navHoverTimer >= 0.5) {
        const btnToClick = dashPet.navHoverEl;
        dashPet.navHoverSwitchedEl = btnToClick;
        btnToClick.classList.remove('is-pet-nav-hover');
        btnToClick.click();
      }
    }
    _setDashPetSprite('jump', dashPet.frameIdx === 0 ? 2 : 3);
    _applyDashPetDom(el);
    return;
  }

  if (dashPet.mode === 'climb') {
    const wall = dashPet.climbWall;
    if (!wall) {
      dashPet.mode = 'fall';
      return;
    }
    // Keep hugging the wall even if page scrolls
    if (wall.el) {
      const r = wall.el.getBoundingClientRect();
      wall.x = wall.side === 1 ? r.left - dashPet.w * 0.56 : r.right - dashPet.w * 0.44;
      wall.topY = r.top;
      wall.landX = wall.side === 1 ? r.left + 12 : r.right - dashPet.w - 12;
    }
    dashPet.x = wall.x;
    dashPet.facing = wall.side;
    dashPet.y -= 142 * dt;

    dashPet.frameAccum += dt;
    if (dashPet.frameAccum >= 0.105) {
      dashPet.frameAccum = 0;
      dashPet.frameIdx = (dashPet.frameIdx + 1) % 4;
    }
    _setDashPetSprite('climb', dashPet.frameIdx);

    const feetY = dashPet.y + dashPet.h - dashPet.footPad;
    const stopY = Math.max(minY + 12, wall.topY);
    if (feetY <= stopY) {
      if (wall.el) {
        // Mantle cleanly onto the top edge of the climbed card!
        dashPet.y = wall.topY - dashPet.h + dashPet.footPad;
        dashPet.x = Math.max(0, Math.min(maxX, wall.landX));
        dashPet.standingEl = wall.el;
        dashPet.climbWall = null;
        dashPet.climbCooldown = 0.55;
        dashPet.mode = dashPet.target ? 'run' : 'idle';
        dashPet.stateTimer = 2.0;
      } else {
        // Reached target height on a viewport wall: leap toward target!
        dashPet.climbWall = null;
        dashPet.mode = 'fall';
        const tx = dashPet.target ? dashPet.target.x : window.innerWidth * 0.5;
        dashPet.facing = tx >= dashPet.x + dashPet.w * 0.5 ? 1 : -1;
        dashPet.vx = dashPet.facing * 240;
        dashPet.vy = -210;
      }
    }
    _applyDashPetDom(el);
    return;
  }

  if (dashPet.mode === 'fall') {
    const prevFeetY = dashPet.y + dashPet.h - dashPet.footPad;
    dashPet.vy += 1550 * dt;
    // Gentle air drag so gap jumps preserve horizontal momentum
    dashPet.vx *= Math.pow(0.992, dt * 60);
    dashPet.x += dashPet.vx * dt;
    dashPet.y += dashPet.vy * dt;

    // Ceiling & Wall collisions
    if (dashPet.y < minY) {
      dashPet.y = minY;
      if (dashPet.vy < 0) dashPet.vy = -dashPet.vy * 0.25;
    }
    if (dashPet.x <= 0) {
      dashPet.x = 0;
      dashPet.vx = Math.abs(dashPet.vx) * 0.45;
      dashPet.facing = 1;
    } else if (dashPet.x >= maxX) {
      dashPet.x = maxX;
      dashPet.vx = -Math.abs(dashPet.vx) * 0.45;
      dashPet.facing = -1;
    }

    const nextFeetY = dashPet.y + dashPet.h - dashPet.footPad;
    const footCenterX = dashPet.x + dashPet.w * 0.5;
    let landed = false;

    if (dashPet.vy >= 0) {
      const plats = _collectOverviewPlatforms();
      for (const p of plats) {
        if (
          footCenterX >= p.left + 8 &&
          footCenterX <= p.right - 8 &&
          prevFeetY <= p.top + 18 &&
          nextFeetY >= p.top - 2
        ) {
          dashPet.y = p.top - dashPet.h + dashPet.footPad;
          dashPet.vy = 0;
          dashPet.vx = 0;
          dashPet.standingEl = p.el;
          _pulseScheduleSlotImpact(p.el);
          landed = true;
          break;
        }
      }
    }

    if (!landed && dashPet.y >= floorY) {
      dashPet.y = floorY;
      dashPet.vy = 0;
      dashPet.vx = 0;
      dashPet.standingEl = null;
      landed = true;
    }

    if (landed) {
      dashPet.landBounce = 1.0;
      dashPet.mode = dashPet.target ? 'run' : 'idle';
      dashPet.stateTimer = 1.4 + Math.random() * 2.2;
      dashPet.frameIdx = 0;
      dashPet.frameAccum = 0;
    } else {
      const jumpIdx = dashPet.vy < -80 ? 2 : dashPet.vy < 120 ? 3 : 1;
      _setDashPetSprite('jump', jumpIdx);
    }
    _applyDashPetDom(el);
    return;
  }

  // Grounded states: 'idle' or 'run'
  let platLeft = 0;
  let platRight = window.innerWidth;
  if (dashPet.standingEl) {
    const stillVisible =
      dashPet.standingEl.isConnected &&
      dashPet.standingEl.offsetParent !== null &&
      Boolean(dashPet.standingEl.closest('.tab-view.active'));
    const r = stillVisible ? dashPet.standingEl.getBoundingClientRect() : { width: 0, top: -999 };
    if (!stillVisible || r.width < 20 || r.top > window.innerHeight + 10 || r.top < minY - 10) {
      dashPet.standingEl = null;
      dashPet.mode = 'fall';
      dashPet.vy = 0;
    } else {
      dashPet.y = r.top - dashPet.h + dashPet.footPad;
      platLeft = r.left + 6;
      platRight = r.right - 6;
      const footCenterX = dashPet.x + dashPet.w * 0.5;
      if (footCenterX < platLeft - 6 || footCenterX > platRight + 6) {
        const gapInfo = _findGapJumpPlatform(dashPet.standingEl, r, dashPet.facing);
        if (gapInfo) {
          _launchGapJump(dashPet.facing, gapInfo);
        } else {
          dashPet.standingEl = null;
          dashPet.mode = 'fall';
          dashPet.vy = 0;
        }
      }
    }
  } else {
    dashPet.y = floorY;
  }

  // If user clicked a destination, steer toward it (running, jumping, or climbing!)
  if (dashPet.target && dashPet.mode !== 'fall') {
    const curCenterX = dashPet.x + dashPet.w * 0.5;
    const curFeetY = dashPet.y + dashPet.h - dashPet.footPad;
    const tgt = dashPet.target;

    // If user clicked the cave and we arrived near it, walk inside to sleep!
    if (tgt.goCave && Math.abs(curCenterX - tgt.x) < 34 && Math.abs(curFeetY - tgt.y) < 70) {
      _startEnteringCave();
      return;
    }

    const onTargetSurface =
      (tgt.targetEl && dashPet.standingEl === tgt.targetEl) ||
      (!tgt.targetEl && !dashPet.standingEl);
    const needClimb = !onTargetSurface && tgt.y < curFeetY - 32 && dashPet.climbCooldown <= 0;
    let desiredX = tgt.x;
    let wallCandidate = null;
    if (needClimb) {
      wallCandidate = _findBestClimbWall(curCenterX, curFeetY, tgt);
      if (wallCandidate) {
        desiredX = wallCandidate.x + dashPet.w * 0.5;
      }
    }

    const dxToDesired = desiredX - curCenterX;
    if (needClimb && wallCandidate && Math.abs(dxToDesired) <= 28) {
      // Grab the wall and climb up!
      dashPet.climbWall = wallCandidate;
      dashPet.standingEl = null;
      dashPet.mode = 'climb';
      dashPet.frameIdx = 0;
      dashPet.frameAccum = 0;
      _applyDashPetDom(el);
      return;
    }

    if (onTargetSurface && Math.abs(tgt.x - curCenterX) <= 22) {
      dashPet.target = null;
      dashPet.mode = 'idle';
      dashPet.stateTimer = 1.8 + Math.random() * 2.0;
      dashPet.frameIdx = 0;
      dashPet.frameAccum = 0;
    } else if (!needClimb && Math.abs(tgt.x - curCenterX) <= 22) {
      // Horizontally aligned: if target surface is below our current card, hop off nearest edge; else done!
      if (dashPet.standingEl && tgt.y > curFeetY + 42) {
        const distL = Math.abs(curCenterX - platLeft);
        const distR = Math.abs(platRight - curCenterX);
        dashPet.facing = distL < distR ? -1 : 1;
        dashPet.mode = 'run';
      } else {
        dashPet.target = null;
        dashPet.mode = 'idle';
        dashPet.stateTimer = 1.8 + Math.random() * 2.0;
        dashPet.frameIdx = 0;
        dashPet.frameAccum = 0;
      }
    } else {
      dashPet.mode = 'run';
      dashPet.facing = dxToDesired >= 0 ? 1 : -1;
    }
  }

  if (dashPet.mode === 'idle') {
    dashPet.stateTimer -= dt;
    dashPet.frameAccum += dt;
    if (dashPet.frameAccum >= 0.36) {
      dashPet.frameAccum = 0;
      dashPet.frameIdx = (dashPet.frameIdx + 1) % 5;
    }
    _setDashPetSprite('idle', dashPet.frameIdx);
    if (dashPet.stateTimer <= 0) {
      dashPet.mode = 'run';
      dashPet.facing = Math.random() < 0.5 ? -1 : 1;
      dashPet.stateTimer = 1.8 + Math.random() * 2.4;
      dashPet.frameIdx = 0;
      dashPet.frameAccum = 0;
    }
  } else if (dashPet.mode === 'run') {
    const speed = dashPet.target ? 168 : 118;
    dashPet.x += dashPet.facing * speed * dt;
    if (!dashPet.target) dashPet.stateTimer -= dt;

    const footCenterX = dashPet.x + dashPet.w * 0.5;
    if (dashPet.standingEl) {
      if (footCenterX <= platLeft + 8 || footCenterX >= platRight - 8) {
        const curRect = dashPet.standingEl.getBoundingClientRect();
        const gapInfo = _findGapJumpPlatform(dashPet.standingEl, curRect, dashPet.facing);
        const wantOff = dashPet.target
          ? (dashPet.facing < 0 && dashPet.target.x < platLeft) ||
            (dashPet.facing > 0 && dashPet.target.x > platRight) ||
            dashPet.target.y > dashPet.y + dashPet.h + 24
          : gapInfo
            ? Math.random() < 0.45
            : Math.random() < 0.25;
        if (wantOff) {
          if (gapInfo && (!dashPet.target || dashPet.target.y <= curRect.top + 160)) {
            _launchGapJump(dashPet.facing, gapInfo);
          } else {
            dashPet.standingEl = null;
            dashPet.mode = 'fall';
            dashPet.vy = -260;
            dashPet.vx = dashPet.facing * 200;
          }
        } else {
          dashPet.facing = footCenterX <= platLeft + 8 ? 1 : -1;
          dashPet.x = Math.min(Math.max(dashPet.x, platLeft - dashPet.w * 0.5 + 10), platRight - dashPet.w * 0.5 - 10);
        }
      }
    } else {
      if (dashPet.x <= 2) {
        dashPet.x = 2;
        if (!dashPet.target) dashPet.facing = 1;
      } else if (dashPet.x >= maxX - 2) {
        dashPet.x = maxX - 2;
        if (!dashPet.target) dashPet.facing = -1;
      }
    }

    dashPet.frameAccum += dt;
    if (dashPet.frameAccum >= 0.09) {
      dashPet.frameAccum = 0;
      dashPet.frameIdx = (dashPet.frameIdx + 1) % 6;
    }
    _setDashPetSprite('run', dashPet.frameIdx);

    if (!dashPet.target && dashPet.mode === 'run' && dashPet.stateTimer <= 0) {
      dashPet.mode = 'idle';
      dashPet.stateTimer = 1.5 + Math.random() * 2.5;
      dashPet.frameIdx = 0;
      dashPet.frameAccum = 0;
    }
  }

  _applyDashPetDom(el);
  _positionDashPetBubble();
}

function _syncDashPetSize() {
  const isMobile = window.innerWidth <= 640;
  dashPet.w = isMobile ? 112 : 156;
  dashPet.h = isMobile ? 90 : 126;
  dashPet.footPad = isMobile ? 6 : 9;
}

function initDashboardPhysicsRaccoon() {
  const el = document.getElementById('dashboardRaccoon');
  if (!el) return;
  if (dashPet.wired) return;
  dashPet.wired = true;

  _syncDashPetSize();
  window.addEventListener('resize', () => {
    _syncDashPetSize();
    _positionNotifPopoverNearPet();
  });

  const pos = _getCaveSleepPos();
  if (pos) {
    dashPet.x = pos.x;
    dashPet.y = pos.y;
  } else {
    dashPet.x = 120;
    dashPet.y = 320;
  }
  dashPet.mode = 'sleep';
  _applyDashPetDom(el);

  el.addEventListener('pointerdown', (ev) => {
    if (ev.button !== undefined && ev.button !== 0) return;
    ev.preventDefault();
    ev.stopPropagation();
    dashPet.pointerId = ev.pointerId;
    dashPet.dragMoved = false;
    dashPet.dragStartX = ev.clientX;
    dashPet.dragStartY = ev.clientY;
    dashPet.grabOffX = ev.clientX - dashPet.x;
    dashPet.grabOffY = ev.clientY - dashPet.y;
    dashPet.lastPointerX = ev.clientX;
    dashPet.lastPointerY = ev.clientY;
    dashPet.lastPointerTs = performance.now();
    try {
      el.setPointerCapture(ev.pointerId);
    } catch (_) { }
  });

  el.addEventListener('pointermove', (ev) => {
    if (dashPet.pointerId === null || ev.pointerId !== dashPet.pointerId) return;
    if (!dashPet.dragMoved) {
      if (Math.hypot(ev.clientX - dashPet.dragStartX, ev.clientY - dashPet.dragStartY) < 6) {
        return;
      }
      dashPet.dragMoved = true;
      closeDashPetBubble();
      const np = document.getElementById('notifPopover');
      if (np) np.hidden = true;
      dashPet.mode = 'drag';
      dashPet.target = null;
      dashPet.climbWall = null;
      dashPet.standingEl = null;
      dashPet.vx = 0;
      dashPet.vy = 0;
    }

    const now = performance.now();
    const dt = Math.max(0.008, (now - dashPet.lastPointerTs) / 1000);
    const dx = ev.clientX - dashPet.lastPointerX;
    const dy = ev.clientY - dashPet.lastPointerY;

    dashPet.vx = Math.max(-850, Math.min(850, dx / dt));
    dashPet.vy = Math.max(-850, Math.min(850, dy / dt));
    if (Math.abs(dx) > 1.5) dashPet.facing = dx > 0 ? 1 : -1;

    dashPet.x = Math.max(0, Math.min(window.innerWidth - dashPet.w, ev.clientX - dashPet.grabOffX));
    dashPet.y = Math.max(0, Math.min(window.innerHeight - dashPet.h, ev.clientY - dashPet.grabOffY));
    dashPet.lastPointerX = ev.clientX;
    dashPet.lastPointerY = ev.clientY;
    dashPet.lastPointerTs = now;

    const cx = dashPet.x + dashPet.w * 0.5;
    const cy = dashPet.y + dashPet.h * 0.55;
    document.getElementById('overviewPetCard')?.classList.toggle('is-drop-target', _isOverCave(cx, cy));

    const hitCard = _findEventCardUnderPoint(cx, cy);
    if (hitCard !== dashPet.hoveredCardEl) {
      _clearHoveredEventCard();
      if (hitCard) {
        hitCard.classList.add('is-pet-drop-target');
        dashPet.hoveredCardEl = hitCard;
      }
    }

    const hitNav =
      _findNavTabUnderPoint(ev.clientX, ev.clientY) ||
      _findNavTabUnderPoint(cx, dashPet.y + 24);
    if (hitNav !== dashPet.navHoverEl) {
      _clearNavHover();
      if (hitNav && !hitNav.classList.contains('active')) {
        hitNav.classList.add('is-pet-nav-hover');
        dashPet.navHoverEl = hitNav;
        dashPet.navHoverTimer = 0;
      }
    }
  });

  const finishDrag = (ev) => {
    if (dashPet.pointerId === null || ev.pointerId !== dashPet.pointerId) return;
    try {
      el.releasePointerCapture(ev.pointerId);
    } catch (_) { }
    dashPet.pointerId = null;
    document.getElementById('overviewPetCard')?.classList.remove('is-drop-target');
    _clearHoveredEventCard();
    _clearNavHover();

    // Clean click / tap (no drag) -> toggle the notifications popup right beside the raccoon!
    if (!dashPet.dragMoved) {
      closeDashPetBubble();
      toggleNotifPopover(ev);
      const np = document.getElementById('notifPopover');
      if (np && !np.hidden) {
        dashPet.preNotifMode = dashPet.mode === 'notif_open' ? dashPet.preNotifMode : dashPet.mode;
        dashPet.mode = 'notif_open';
        dashPet.frameIdx = 0;
        dashPet.frameAccum = 0;
        dashPet.vx = 0;
        dashPet.vy = 0;
        _setDashPetSprite('idle', 0);
      }
      return;
    }

    const cx = dashPet.x + dashPet.w * 0.5;
    const cy = dashPet.y + dashPet.h * 0.55;
    const droppedCard = _findEventCardUnderPoint(cx, cy);
    if (_isOverCave(cx, cy)) {
      _startEnteringCave();
    } else if (droppedCard) {
      const droppedEid = droppedCard.getAttribute('data-event-id');
      if (droppedCard.classList.contains('history-event-row') && droppedEid) {
        _startHistoryAppleClimb(droppedCard, droppedEid);
      } else if (droppedEid) {
        _startAnalyzeEventCard(droppedCard, droppedEid);
      } else {
        _startInspectScheduleSlot(droppedCard);
      }
    } else {
      dashPet.mode = 'fall';
      // Gently dampen throw velocity so drops feel weighty and cute
      dashPet.vx *= 0.55;
      dashPet.vy = Math.min(dashPet.vy * 0.45, 200);
    }
  };

  el.addEventListener('pointerup', finishDrag);
  el.addEventListener('pointercancel', finishDrag);

  if (!dashPet.rafId) {
    dashPet.rafId = window.requestAnimationFrame(_tickDashPet);
  }
}

function syncPetHabitatFromDashboard() {
  initDashboardPhysicsRaccoon();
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
      const ntype = String(n.type || '');
      const isSummaryReminder =
        ntype === 'semester_summary_reminder' ||
        /phiếu khảo sát tổng kết tại đây/i.test(String(n.content || ''));
      let contentHtml = escapeHtml(n.content);
      if (isSummaryReminder) {
        contentHtml = contentHtml.replace(
          'tại đây',
          `tại <a href="/client/summary" class="notif-inline-link" style="color:var(--primary,#146C54);text-decoration:underline;font-weight:700;" onclick="event.stopPropagation(); onClickSummaryNotification(${nid}); return false;">đây</a>`
        );
      }
      const clickHandler = isSummaryReminder
        ? `onClickSummaryNotification(${nid})`
        : `onClickNotification(${nid}, ${eid})`;
      return `
        <div class="notif-item ${isUnread ? 'unread' : ''}" style="cursor:pointer;" onclick="${clickHandler}">
          <div style="font-weight:${isUnread ? '700' : '500'}; color:var(--text);">${contentHtml}</div>
          <div class="notif-time">${escapeHtml(formatDateVN(n.created_at) || 'Gần đây')}</div>
        </div>
      `;
    })
    .join('');
}

function onClickSummaryNotification(notificationId) {
  closePopovers();
  apiJson('/api/client/notifications/read', {
    method: 'POST',
    keepalive: true,
    body: JSON.stringify({ notification_id: notificationId }),
  })
    .then((res) => {
      renderNotifications(res);
      const dash = state.dashboard || {};
      updatePetCompanion(dash.summary, res, dash.prg_prompts || []);
    })
    .catch(() => { });
  if (typeof openOverviewSemesterSummary === 'function') {
    openOverviewSemesterSummary();
  } else {
    window.location.href = '/client/summary';
  }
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
  } catch (_) { }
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

  const trackedIds = new Set(
    (state.dashboard?.subscriptions || [])
      .filter((s) => ['interested', 'registered', 'in_progress', 'done'].includes(_normalizeSubStatus(s.status)))
      .map((s) => Number(s.event_id || s.event?.event_id))
      .filter(Boolean)
  );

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
      const rawEvs = (Array.isArray(dayObj.events) ? dayObj.events : []).filter((ev) =>
        trackedIds.has(Number(ev?.event_id))
      );
      const hiddenParentIds = new Set(
        rawEvs
          .map((ev) => ev?.parent_event_id)
          .filter((pid) => pid !== null && pid !== undefined && Number(pid) > 0)
          .map((pid) => Number(pid))
      );
      const evs = rawEvs.filter((ev) => !hiddenParentIds.has(Number(ev?.event_id)));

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
  syncPetHabitatFromDashboard(summary, petCompanion.lastNotifObj);

  // Semester Timeline Progress Banner (`TIẾN ĐỘ HỌC KỲ` + >=80% Summary Survey Notice)
  _renderSemesterTimelineBanner();
}

function _normalizeUserProgram(raw) {
  const s = String(raw || '').trim().toLowerCase();
  if (s === 'dai_tra' || s === 'đại trà' || s === 'dai tra') return 'dai_tra';
  return 'de_an';
}

function _getCurrentUserProgram() {
  return _normalizeUserProgram(state.dashboard?.user?.program);
}

function _inferCurrentSemesterLabel(now = new Date(), program = _getCurrentUserProgram()) {
  const y = now.getFullYear();
  const m = now.getMonth() + 1;
  const d = now.getDate();
  const prog = _normalizeUserProgram(program);
  let term;
  let y1;
  let y2;
  if (prog === 'dai_tra') {
    if ((m === 9 && d >= 15) || m >= 10) {
      term = 'HK1';
      y1 = y % 100;
      y2 = (y + 1) % 100;
    } else if (m === 1) {
      term = 'HK1';
      y1 = (y - 1) % 100;
      y2 = y % 100;
    } else {
      term = 'HK2';
      y1 = (y - 1) % 100;
      y2 = y % 100;
    }
  } else if ((m === 9 && d >= 16) || m >= 10) {
    term = 'HK1';
    y1 = y % 100;
    y2 = (y + 1) % 100;
  } else if (m <= 4 || (m === 5 && d <= 15)) {
    term = 'HK2';
    y1 = (y - 1) % 100;
    y2 = y % 100;
  } else {
    term = 'HK3';
    y1 = (y - 1) % 100;
    y2 = y % 100;
  }
  const pad2 = (n) => String(n).padStart(2, '0');
  return `${term}, ${pad2(y1)}-${pad2(y2)}`;
}

function _getSemesterDateBounds(semesterLabel, program = _getCurrentUserProgram()) {
  const label = String(semesterLabel || '').trim();
  const m = label.match(/^(HK[123])\s*,\s*(\d{2})-(\d{2})$/i);
  if (!m) return null;
  const term = m[1].toUpperCase();
  const y1 = Number(m[2]);
  const startYear = y1 >= 90 ? 1900 + y1 : 2000 + y1;
  const prog = _normalizeUserProgram(program);
  if (prog === 'dai_tra') {
    if (term === 'HK1') {
      return {
        label: `HK1, ${m[2]}-${m[3]}`,
        start: new Date(startYear, 8, 15, 0, 0, 0),
        end: new Date(startYear + 1, 0, 31, 23, 59, 59),
      };
    }
    if (term === 'HK2') {
      return {
        label: `HK2, ${m[2]}-${m[3]}`,
        start: new Date(startYear + 1, 1, 1, 0, 0, 0),
        end: new Date(startYear + 1, 8, 14, 23, 59, 59),
      };
    }
    return null;
  }
  if (term === 'HK1') {
    return {
      label: `HK1, ${m[2]}-${m[3]}`,
      start: new Date(startYear, 8, 16, 0, 0, 0),
      end: new Date(startYear, 11, 31, 23, 59, 59),
    };
  }
  if (term === 'HK2') {
    return {
      label: `HK2, ${m[2]}-${m[3]}`,
      start: new Date(startYear + 1, 0, 1, 0, 0, 0),
      end: new Date(startYear + 1, 4, 15, 23, 59, 59),
    };
  }
  return {
    label: `HK3, ${m[2]}-${m[3]}`,
    start: new Date(startYear + 1, 4, 16, 0, 0, 0),
    end: new Date(startYear + 1, 8, 15, 23, 59, 59),
  };
}

function _formatShortDateDMY(dt) {
  const dd = String(dt.getDate()).padStart(2, '0');
  const mm = String(dt.getMonth() + 1).padStart(2, '0');
  return `${dd}/${mm}/${dt.getFullYear()}`;
}

function _getOverviewTimelineSemesterLabel() {
  const selVal = String(state.progressSemester || '').trim();
  if (selVal && selVal !== 'all' && _getSemesterDateBounds(selVal)) {
    return selVal;
  }
  return _inferCurrentSemesterLabel(new Date());
}

function openOverviewSemesterSummary() {
  const semLabel = _getOverviewTimelineSemesterLabel();
  const sumSel = document.getElementById('summarySemesterSelect');
  if (sumSel && semLabel) {
    const hasOpt = Array.from(sumSel.options).some((o) => o.value === semLabel);
    if (hasOpt) sumSel.value = semLabel;
  }
  switchTab('summary');
}

function _renderSemesterTimelineBanner() {
  const now = new Date();
  const semLabel = _getOverviewTimelineSemesterLabel();
  const bounds = _getSemesterDateBounds(semLabel) || _getSemesterDateBounds(_inferCurrentSemesterLabel(now));
  if (!bounds) return;

  const startMs = bounds.start.getTime();
  const endMs = bounds.end.getTime();
  const nowMs = now.getTime();
  const totalSpan = Math.max(1, endMs - startMs);
  const rawRatio = (nowMs - startMs) / totalSpan;
  const pct = Math.round(Math.min(100, Math.max(0, rawRatio * 100)));
  const daysLeft = Math.max(0, Math.ceil((endMs - nowMs) / 86400000));
  const isPast80 = pct >= 80;

  const eyebrowEl = document.getElementById('goalEyebrow');
  const headlineEl = document.getElementById('goalHeadline');
  const markerEl = document.getElementById('goalMarker');
  const markerLabelEl = document.getElementById('goalMarkerLabel');
  const fillEl = document.getElementById('goalFillBar');
  const startLabelEl = document.getElementById('goalStartDateLabel');
  const currentLabelEl = document.getElementById('goalCurrentLabel');
  const endLabelEl = document.getElementById('goalEndDateLabel');
  const noticeEl = document.getElementById('semesterSummaryNotice');
  const noticeTitleEl = document.getElementById('semesterSummaryNoticeTitle');
  const noticeDescEl = document.getElementById('semesterSummaryNoticeDesc');

  if (eyebrowEl) eyebrowEl.textContent = `TIẾN ĐỘ HỌC KỲ · ${bounds.label}`;
  if (headlineEl) {
    if (nowMs < startMs) {
      const daysUntil = Math.ceil((startMs - nowMs) / 86400000);
      headlineEl.textContent = `Học kỳ ${bounds.label} sẽ bắt đầu sau ${daysUntil} ngày nữa`;
    } else if (nowMs >= endMs) {
      headlineEl.textContent = `Học kỳ ${bounds.label} đã kết thúc (100%)`;
    } else {
      headlineEl.textContent = `Đã đi qua ${pct}% học kỳ — còn ${daysLeft} ngày nữa kết thúc`;
    }
  }
  if (markerEl) markerEl.style.left = '80%';
  if (markerLabelEl) markerLabelEl.textContent = '80% · Mở tổng kết';
  if (fillEl) fillEl.style.width = `${pct}%`;
  if (startLabelEl) startLabelEl.textContent = _formatShortDateDMY(bounds.start);
  if (endLabelEl) endLabelEl.textContent = _formatShortDateDMY(bounds.end);
  if (currentLabelEl) {
    const clampedPos = Math.min(82, Math.max(18, pct));
    currentLabelEl.style.left = `${clampedPos}%`;
    const dd = String(now.getDate()).padStart(2, '0');
    const mm = String(now.getMonth() + 1).padStart(2, '0');
    currentLabelEl.textContent =
      nowMs < startMs
        ? 'Chưa bắt đầu (0%)'
        : nowMs >= endMs
          ? 'Đã kết thúc (100%)'
          : `Hôm nay ${dd}/${mm} (${pct}%)`;
  }
  if (noticeEl) {
    noticeEl.hidden = !isPast80;
    if (isPast80) {
      if (noticeTitleEl) {
        noticeTitleEl.textContent =
          nowMs >= endMs
            ? `Học kỳ ${bounds.label} đã kết thúc — hoàn tất phiếu tổng kết ngay!`
            : `Học kỳ ${bounds.label} đã qua ${pct}% — đã mở phiếu khảo sát tổng kết!`;
      }
      if (noticeDescEl) {
        noticeDescEl.textContent =
          'Hãy điền phiếu tổng kết học kỳ để bổ sung các mục ĐRL thủ công (điểm GPA, nội quy, đánh giá học phần, khen thưởng...).';
      }
    }
  }
}

/* --------------------------------------------------------------------------
   Tab 2: KHÁM PHÁ (`POST /api/client/discover`, Filters & Pagination)
   -------------------------------------------------------------------------- */

function isUserCompletedEvent(ev) {
  return String(ev?.subscription?.status || '').trim().toLowerCase() === 'done';
}

const RIGHT_PANEL_SUB_STATUSES = new Set(['interested', 'registered', 'in_progress', 'done']);

function isUserTrackedEvent(ev) {
  const inlineSt = String(ev?.subscription?.status || '').trim().toLowerCase();
  if (RIGHT_PANEL_SUB_STATUSES.has(inlineSt)) return true;
  const eid = Number(ev?.event_id);
  if (!eid) return false;
  const subs = Array.isArray(state.dashboard?.subscriptions) ? state.dashboard.subscriptions : [];
  const match = subs.find((s) => Number(s.event_id) === eid);
  if (!match) return false;
  return RIGHT_PANEL_SUB_STATUSES.has(String(match.status || '').trim().toLowerCase());
}

function inferCurrentSemesterLabel(nowDate = new Date()) {
  const utc7Ms = nowDate.getTime() + 7 * 60 * 60 * 1000;
  const d = new Date(utc7Ms);
  const y = d.getUTCFullYear();
  const m = d.getUTCMonth() + 1;
  const day = d.getUTCDate();
  const pad2 = (n) => String(((n % 100) + 100) % 100).padStart(2, '0');
  if ((m === 9 && day >= 16) || m >= 10) {
    return `HK1, ${pad2(y)}-${pad2(y + 1)}`;
  }
  if (m <= 4 || (m === 5 && day <= 15)) {
    return `HK2, ${pad2(y - 1)}-${pad2(y)}`;
  }
  return `HK3, ${pad2(y - 1)}-${pad2(y)}`;
}

function isClientEventEnded(ev) {
  const evSem = String(ev?.semester || '').trim();
  const curSem = inferCurrentSemesterLabel();
  if (evSem && curSem && evSem.toLowerCase() !== curSem.toLowerCase()) return true;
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

function hasEventRegistrationUrl(ev) {
  return Boolean(String(ev?.registration_url || '').trim());
}

function isClientEventOpenForRegistration(ev) {
  if (isClientEventEnded(ev)) return false;
  if (!hasEventRegistrationUrl(ev)) return true;
  return Boolean(ev?.is_open);
}

function isClientRegistrationClosed(ev) {
  return !isClientEventOpenForRegistration(ev);
}

function applyDiscoverEvents(events) {
  const list = (Array.isArray(events) ? events : []).filter(
    (e) => e?.parent_event_id == null && !isUserCompletedEvent(e)
  );
  const keepEnded = Boolean(state.includeEnded || (state.discoverSemester && state.discoverSemester !== 'all'));
  state.allEvents = keepEnded ? list.slice() : list.filter((e) => !isClientEventEnded(e));

  // Smart fallback: if selected semester or sample DB only has past-date events, relax `openOnly` so feed isn't blank
  if ((keepEnded || !state.autoRelaxedOpenFilter) && state.openOnly && state.allEvents.length > 0) {
    const hasAnyOpen = state.allEvents.some((e) => isClientEventOpenForRegistration(e));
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
  const semVal = state.discoverSemester || 'all';
  state.discoverSemester = semVal;
  const reqIncludeEnded = Boolean(state.includeEnded);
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
  const feedEl = document.getElementById('discoverFeedList');
  const hadExistingEvents = state.allEvents.length > 0;
  if (feedEl) {
    if (!hadExistingEvents) {
      feedEl.innerHTML = buildRaccoonLoaderHtml({ card: true });
    } else {
      setContainerLoading(feedEl, true, 'Đang tải hoạt động...');
    }
  }
  const startedAt = Date.now();
  const promise = (async () => {
    await _waitNextPaint();
    if (reqSeq !== state.discoverRequestSeq) return;
    try {
      const res = await apiJson('/api/client/discover', {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      if (reqSeq !== state.discoverRequestSeq) return;
      if (Array.isArray(res.semesters) && res.semesters.length) {
        syncSemesterDropdownOptions(res.semesters);
      }
      if (Array.isArray(res.fanpages) && res.fanpages.length) {
        const isAllSem = !semVal || semVal === 'all';
        const fpFresh = state.fanpages.length > 0 && Date.now() - (state.fanpagesLoadedAt || 0) < FANPAGES_FRESH_MS;
        if (!fpFresh || (isAllSem && _fanpagesSignature(res.fanpages) !== state.fanpagesSignature)) {
          _applyFanpagesCache(res.fanpages, true);
        }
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
      if (hadExistingEvents && reqSeq === state.discoverRequestSeq) {
        const elapsed = Date.now() - startedAt;
        if (elapsed < 180) {
          await new Promise((r) => setTimeout(r, 180 - elapsed));
        }
      }
      if (reqSeq === state.discoverRequestSeq) {
        state.discoverLoading = null;
        state.discoverLoadingIncludeEnded = null;
        state.discoverLoadingSemester = null;
        setContainerLoading(document.getElementById('discoverFeedList'), false);
      }
    }
  })();
  state.discoverLoading = promise;
  return promise;
}

/** Load the discover feed only when it is missing, stale, or for a different `includeEnded`/semester mode. */
async function ensureDiscoverLoaded(force = false) {
  const semVal = state.discoverSemester || 'all';
  const reqIncludeEnded = Boolean(state.includeEnded);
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
  const onlineCb = document.getElementById('formatOnlineCheck');
  document.getElementById('formatOnlineRow')?.classList.toggle('checked', Boolean(onlineCb?.checked));
  const offlineCb = document.getElementById('formatOfflineCheck');
  document.getElementById('formatOfflineRow')?.classList.toggle('checked', Boolean(offlineCb?.checked));
}

function onToggleAllCategories(checked) {
  const cbs = Array.from(document.querySelectorAll('.cat-filter-cb'));
  if (checked) {
    cbs.forEach((cb) => {
      cb.checked = false;
    });
  }
  syncCategoryCheckRowStyles();
  applyDiscoverFilterCard();
}

function onToggleCategoryCheckbox() {
  const cbs = Array.from(document.querySelectorAll('.cat-filter-cb'));
  const anyChecked = cbs.some((cb) => cb.checked);
  const allCb = document.getElementById('catCheckAll');
  if (allCb) allCb.checked = !anyChecked;
  syncCategoryCheckRowStyles();
  applyDiscoverFilterCard();
}

function toggleOpenOnlyFilter() {
  state.openOnly = !state.openOnly;
  document.getElementById('openOnlyPill')?.classList.toggle('active', state.openOnly);
  applyDiscoverFiltersWithLoading(true);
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

function onFormatFilterToggle() {
  const online = Boolean(document.getElementById('formatOnlineCheck')?.checked);
  const offline = Boolean(document.getElementById('formatOfflineCheck')?.checked);
  document.getElementById('formatOnlineRow')?.classList.toggle('checked', online);
  document.getElementById('formatOfflineRow')?.classList.toggle('checked', offline);
  applyDiscoverFilterCard();
}

function matchesFormatFilter(ev) {
  const onlineCb = document.getElementById('formatOnlineCheck');
  const offlineCb = document.getElementById('formatOfflineCheck');
  const wantOnline = onlineCb ? Boolean(onlineCb.checked) : Boolean(state.formatOnline);
  const wantOffline = offlineCb ? Boolean(offlineCb.checked) : Boolean(state.formatOffline);
  if (!wantOnline && !wantOffline) return true;
  if (wantOnline && wantOffline) return true;
  const mode = resolveEventModeInfo(ev).mode;
  if (wantOnline) return mode === 'online' || mode === 'hybrid';
  return mode === 'offline' || mode === 'hybrid';
}

function onShowCompletedToggle(checked) {
  document.getElementById('showCompletedRow')?.classList.toggle('checked', Boolean(checked));
}

function onOpenOnlyCheckToggle(checked) {
  document.getElementById('openOnlyRow')?.classList.toggle('checked', Boolean(checked));
  applyDiscoverFilterCard();
}

async function applyDiscoverFilterCard() {
  const prevSem = state.discoverSemester || 'all';
  const nextSem = getDiscoverSemesterValue();
  const prevIncludeEnded = Boolean(state.includeEnded);
  const nextIncludeEnded = false;

  state.discoverSemester = nextSem;
  state.includeEnded = nextIncludeEnded;
  state.openOnly = Boolean(document.getElementById('openOnlyCheck')?.checked);
  document.getElementById('openOnlyPill')?.classList.toggle('active', state.openOnly);
  state.formatOnline = Boolean(document.getElementById('formatOnlineCheck')?.checked);
  state.formatOffline = Boolean(document.getElementById('formatOfflineCheck')?.checked);
  state.followingIncludeMissed = Boolean(document.getElementById('followingIncludeMissedCheck')?.checked);
  syncCategoryCheckRowStyles();
  _syncMobileDiscoverPillsUi();

  const serverParamsChanged = prevSem !== nextSem || prevIncludeEnded !== nextIncludeEnded;
  if (serverParamsChanged) {
    state.discoverLoadedAt = 0;
  }

  if (state.discoverSubTab === 'following') {
    renderFollowingTab();
    return;
  }
  if (state.discoverSubTab === 'hidden') {
    renderHiddenTab();
    return;
  }

  if (serverParamsChanged) {
    await loadDiscoverEvents(true);
  } else {
    await applyDiscoverFiltersWithLoading(true);
  }
}

function resetDiscoverFilters() {
  const termSel = document.getElementById('discoverTermSelect');
  const yearSel = document.getElementById('discoverYearSelect');
  const semSel = document.getElementById('discoverSemesterSelect');
  const hadSemester = state.discoverSemester && state.discoverSemester !== 'all';
  if (termSel) termSel.value = 'all';
  if (yearSel) yearSel.value = 'all';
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

  state.formatOnline = false;
  state.formatOffline = false;
  const onlineCb = document.getElementById('formatOnlineCheck');
  if (onlineCb) onlineCb.checked = false;
  document.getElementById('formatOnlineRow')?.classList.remove('checked');
  const offlineCb = document.getElementById('formatOfflineCheck');
  if (offlineCb) offlineCb.checked = false;
  document.getElementById('formatOfflineRow')?.classList.remove('checked');

  const wasIncludeEnded = state.includeEnded;
  state.includeEnded = false;
  const openOnlyCb = document.getElementById('openOnlyCheck');
  if (openOnlyCb) openOnlyCb.checked = false;
  document.getElementById('openOnlyRow')?.classList.remove('checked');
  document.getElementById('openOnlyPill')?.classList.remove('active');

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
  state.selectedFanpageIds = new Set();
  state.followedFanpagesOnly = false;
  const fpOnlyCb = document.getElementById('followedFanpagesOnlyCheck');
  if (fpOnlyCb) fpOnlyCb.checked = false;
  document.getElementById('followedFanpagesOnlyRow')?.classList.remove('checked');
  renderDiscoverFanpageFilter();
  syncCategoryCheckRowStyles();
  _syncMobileDiscoverPillsUi();
  if ((hadSemester || wasIncludeEnded) && state.discoverSubTab !== 'following') {
    state.discoverLoadedAt = 0;
    loadDiscoverEvents(true);
  } else {
    if (hadSemester || wasIncludeEnded) state.discoverLoadedAt = 0;
    applyDiscoverFiltersWithLoading(true);
  }
}

async function applyDiscoverFiltersWithLoading(resetPage = false, label = 'Đang lọc hoạt động...') {
  const feedEl = document.getElementById('discoverFeedList');
  if (!feedEl) {
    applyDiscoverFiltersAndRender(resetPage);
    return;
  }
  const seq = ++state.discoverFilterSeq;
  setContainerLoading(feedEl, true, label);
  try {
    await _waitNextPaint();
    await new Promise((r) => setTimeout(r, 150));
    if (seq !== state.discoverFilterSeq) return;
    applyDiscoverFiltersAndRender(resetPage);
  } finally {
    if (seq === state.discoverFilterSeq) {
      setContainerLoading(feedEl, false);
    }
  }
}

function onDiscoverFilterChange() {
  syncCategoryCheckRowStyles();
  applyDiscoverFiltersWithLoading(true);
}

function onDiscoverSearchInput() {
  if (state.discoverSearchTimer) {
    clearTimeout(state.discoverSearchTimer);
  }
  state.discoverSearchTimer = setTimeout(() => {
    state.discoverSearchTimer = null;
    applyDiscoverFiltersWithLoading(true, 'Đang tìm kiếm...');
  }, 200);
}

function applyDiscoverFiltersAndRender(resetPage = false) {
  if (resetPage) state.discoverPage = 1;

  const query = (document.getElementById('discoverSearchInput')?.value || '').trim().toLowerCase();
  const sortMode = document.getElementById('discoverSortSelect')?.value || 'newest';
  const catSet = getSelectedCategories();
  const noConflict = Boolean(document.getElementById('noConflictCheck')?.checked);

  const followedSet = new Set(
    (state.fanpages || []).filter((fp) => fp.is_followed).map((fp) => Number(fp.fanpage_id))
  );
  const subTab = ['all', 'interested', 'registered'].includes(state.discoverSubTab)
    ? state.discoverSubTab
    : 'all';

  // Build set of tracked event IDs (interested / registered / in_progress / done)
  // so `Tất cả hoạt động` only shows untracked/discoverable events.
  const dashSubs = Array.isArray(state.dashboard?.subscriptions) ? state.dashboard.subscriptions : [];
  const trackedStatusSet = new Set(['interested', 'registered', 'in_progress', 'done']);
  const trackedEventIds = new Set();
  dashSubs.forEach((s) => {
    const st = _normalizeSubStatus(s.status);
    if (trackedStatusSet.has(st)) {
      const eid = Number(s.event_id || s.event?.event_id);
      if (eid) trackedEventIds.add(eid);
    }
  });
  const isEventTracked = (e) => {
    if (e?.subscription) {
      const st = _normalizeSubStatus(e.subscription.status);
      if (trackedStatusSet.has(st)) return true;
    }
    return trackedEventIds.has(Number(e?.event_id));
  };

  // Update badge for `Tất cả hoạt động`
  const allBadge = document.getElementById('navAllEventsBadge');
  if (allBadge) {
    const activeTotal = (state.allEvents || []).filter((e) => !isEventTracked(e)).length;
    allBadge.textContent = String(activeTotal);
    allBadge.hidden = activeTotal === 0;
  }
  updateDiscoverSubscriptionBadges();
  _syncFanpageQuickBtnUi();

  // Build candidate source:
  // - `all`: untracked events only (hides interested / registered / in_progress / done)
  // - `interested`: strictly events whose current subscription status is `'interested'`
  // - `registered`: strictly events whose current subscription status is `'registered'` or `'in_progress'`
  let sourcePool =
    subTab === 'all'
      ? state.allEvents.filter((e) => !isEventTracked(e))
      : state.allEvents.slice();
  if (subTab === 'interested' || subTab === 'registered') {
    const allById = new Map(state.allEvents.map((e) => [Number(e.event_id), e]));
    const subItems = [];
    const seen = new Set();
    dashSubs.forEach((s) => {
      const st = _normalizeSubStatus(s.status);
      const wants =
        subTab === 'interested'
          ? st === 'interested'
          : st === 'registered' || st === 'in_progress';
      if (!wants) return;
      const eid = Number(s.event_id || s.event?.event_id);
      if (!eid || seen.has(eid)) return;
      seen.add(eid);
      const baseEv = allById.get(eid) || s.event || { event_id: eid };
      subItems.push({ ...baseEv, subscription: s });
    });
    sourcePool = subItems;
  }

  let items = sourcePool.filter((ev) => {
    const inlineSt = _normalizeSubStatus(ev?.subscription?.status);
    if (inlineSt === 'done') return false;
    if (state.openOnly && !isClientEventOpenForRegistration(ev)) return false;
    if (!matchesFormatFilter(ev)) return false;
    if (catSet && !catSet.has(Number(ev.category || 0))) return false;
    if (noConflict && ev.fit != null && Number(ev.fit) < 0.35) return false;
    const evFpIds = Array.isArray(ev.fanpage_ids) ? ev.fanpage_ids.map(Number) : [];
    if (state.selectedFanpageIds && state.selectedFanpageIds.size > 0) {
      if (!evFpIds.some((id) => state.selectedFanpageIds.has(id))) return false;
    }
    if (state.followedFanpagesOnly) {
      if (!evFpIds.some((id) => followedSet.has(id))) return false;
    }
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
  // Shared sidebar: keep `Đang theo dõi` & `Đã ẩn` in sync with the same filters
  renderFollowingTab();
  if (state.hiddenLoaded) renderHiddenTab();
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

function renderDiscoverEventCard(ev, { sub = null, displayPoints = null } = {}) {
  const eid = Number(ev.event_id);
  const catText = ev.category ? `Mục ${ev.category}` : 'ĐRL';
  const pts = Number(displayPoints ?? ev.min_credit ?? 0);
  const ptsBadge = pts > 0 ? `+${pts} ĐRL · ${catText}` : `Ghi nhận · ${catText}`;
  const isOnline = Boolean(ev.is_online);
  const isEnded = isClientEventEnded(ev);
  const isOpenForReg = isClientEventOpenForRegistration(ev);
  const isRegClosed = !isOpenForReg;
  const modeInfo = resolveEventModeInfo(ev);
  const isPending = state.pendingSubEventIds.has(eid);

  const startStr = formatEventDateTimeShort(ev.event_start_datetime, ev.event_end_datetime);
  const locStr = ev.location || (isOnline ? 'Trực tuyến (Online)' : 'Đang cập nhật');
  const descStr = (ev.description || '').trim();
  const showUpdateNotice = isEventUpdatedWithin72HoursOfFirstSeen(ev);

  const regDeadlineStr = ev.reg_end_datetime
    ? `Hạn đăng ký: ${formatDeadlineLabel(ev.reg_end_datetime, isOpenForReg)}`
    : isOpenForReg
      ? 'Hạn đăng ký: Mở tự do / Không giới hạn'
      : 'Hạn đăng ký: Đã đóng';

  const topics = Array.isArray(ev.topic) ? ev.topic.filter(Boolean) : [];
  const formats = Array.isArray(ev.format) ? ev.format.filter(Boolean) : [];
  const chipsHtml = [
    ...topics.map((t) => `<span class="event-chip topic">${escapeHtml(t)}</span>`),
    ...formats.map((f) => `<span class="event-chip format">${escapeHtml(f)}</span>`),
  ].join('');

  const subStatus = sub?.status ? _normalizeSubStatus(sub.status) : '';
  const isRegistered = ['registered', 'in_progress', 'done'].includes(subStatus);
  const isInterested = subStatus === 'interested';
  const isMissed = subStatus === 'missed';

  const regTrust = getExternalUrlTrust(ev.registration_url);
  const postTrust = getExternalUrlTrust(ev.post_url);
  const extLinks = [];
  if (regTrust) {
    if (isRegistered) {
      extLinks.push(
        `<span class="event-ext-link ended" aria-disabled="true" onclick="event.stopPropagation()">Đã đăng ký</span>`
      );
    } else if (isRegClosed) {
      extLinks.push(
        `<span class="event-ext-link ended" aria-disabled="true" onclick="event.stopPropagation()">Đăng ký ↗</span>`
      );
    } else if (regTrust.tier === 'trusted') {
      extLinks.push(
        `<a class="event-ext-link" href="${escapeHtml(regTrust.url)}" title="${escapeHtml(regTrust.trustedText)}" target="_blank" rel="noopener noreferrer" onclick="onClickRegisterLink(event, ${eid})">Đăng ký ↗</a>`
      );
    } else {
      extLinks.push(
        `<a class="event-ext-link external-warn" href="${escapeHtml(regTrust.url)}" title="${escapeHtml(regTrust.warningText)}" target="_blank" rel="noopener noreferrer" onclick="onClickRegisterLink(event, ${eid})">⚠ Đăng ký <span class="event-ext-link-host">(${escapeHtml(regTrust.displayHost)})</span> ↗</a>`
      );
    }
  }
  if (postTrust) {
    const postCls = postTrust.tier === 'trusted' ? 'event-ext-link' : 'event-ext-link external-warn';
    const postTitle = postTrust.tier === 'trusted' ? postTrust.trustedText : postTrust.warningText;
    extLinks.push(
      `<a class="${postCls}" href="${escapeHtml(postTrust.url)}" title="${escapeHtml(postTitle)}" target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()">Nguồn bài viết ↗</a>`
    );
  }
  if (!extLinks.length) {
    extLinks.push(`<span style="font-size:12px; color:var(--muted);">Nhấn để xem chi tiết hoạt động</span>`);
  }

  const actionLabel = ev.registration_url ? 'Quan tâm' : 'Đăng ký';
  let subBtnHtml;
  if (subStatus === 'done') {
    subBtnHtml = `<button type="button" class="event-sub-btn registered" disabled aria-disabled="true" onclick="event.stopPropagation()">Đã hoàn thành</button>`;
  } else if (isRegistered) {
    subBtnHtml = `<button type="button" class="event-sub-btn" ${isPending ? 'disabled' : ''} onclick="unfollowEventFromCard(event, ${eid})">Hủy đăng ký</button>`;
  } else if (isInterested) {
    subBtnHtml = `<button type="button" class="event-sub-btn" ${isPending ? 'disabled' : ''} onclick="unfollowEventFromCard(event, ${eid})">Bỏ quan tâm</button>`;
  } else if (isMissed) {
    subBtnHtml = `<button type="button" class="event-sub-btn ended" disabled aria-disabled="true" onclick="event.stopPropagation()">Đã bỏ lỡ</button>`;
  } else if (isRegClosed) {
    subBtnHtml = `<button type="button" class="event-sub-btn ended" disabled aria-disabled="true" onclick="event.stopPropagation()">${actionLabel}</button>`;
  } else {
    subBtnHtml = `<button type="button" class="event-sub-btn" ${isPending ? 'disabled' : ''} onclick="quickSubscribeEvent(event, ${eid})">${actionLabel}</button>`;
  }

  return `
    <article class="card event-card" data-event-id="${eid}" onclick="openEventDetailModal(${eid})">
      <!-- Top Bar: Organizer + DRL Pill -->
      <div class="event-card-top">
        <span class="event-org">${escapeHtml(ev.organizer || 'Nhà trường / Đoàn - Hội')}</span>
        <div class="event-top-badges">
          <span class="event-points-label">${escapeHtml(ptsBadge)}</span>
        </div>
      </div>

      <!-- High-Attention Primary Info: Title, Description, Uniform Stacked Logistics -->
      <h3 class="event-title">${escapeHtml(ev.title || 'Hoạt động')}</h3>
      ${descStr ? `<p class="event-desc">${escapeHtml(descStr)}</p>` : ''}
      ${showUpdateNotice ? `
        <div class="event-update-notice" role="status">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
            stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <circle cx="12" cy="12" r="10" />
            <path d="M12 16v-4" />
            <path d="M12 8h.01" />
          </svg>
          <span>Có cập nhật mới</span>
        </div>
      ` : ''}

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
        <div class="event-card-actions">
          <button type="button" class="event-dismiss-btn" onclick="openDismissConfirmModal(event, ${eid})">Ẩn</button>
          ${subBtnHtml}
        </div>
      </div>
    </article>
  `;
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
  _syncMobileDiscoverPillsUi();

  const feedEl = document.getElementById('discoverFeedList');
  if (!feedEl) return;

  if (!pageItems.length) {
    const curSub = state.discoverSubTab || 'all';
    const emptyMsg =
      curSub === 'interested'
        ? 'Chưa có hoạt động nào đang quan tâm khớp với bộ lọc hiện tại.'
        : curSub === 'registered'
        ? 'Chưa có hoạt động nào đã đăng ký hoặc đang tham gia khớp với bộ lọc hiện tại.'
        : 'Không tìm thấy hoạt động phù hợp với bộ lọc hiện tại.';
    feedEl.innerHTML = `<div class="card empty-box">${emptyMsg}</div>`;
    renderDiscoverPagination(0, 1);
    return;
  }

  feedEl.innerHTML = pageItems
    .map((ev) => renderDiscoverEventCard(ev, { sub: ev.subscription }))
    .join('');

  renderDiscoverPagination(total, totalPages);
}

function _wireStackedCardDeckPagination(numsWrap) {
  if (!numsWrap) return;
  const cards = Array.from(numsWrap.querySelectorAll('.page-num-btn'));
  if (!cards.length) return;
  const activeIdx = Math.max(0, cards.findIndex((b) => b.classList.contains('active')));

  function applyRestState() {
    numsWrap.classList.remove('is-hovering');
    cards.forEach((btn, idx) => {
      const diff = idx - activeIdx;
      const dist = Math.abs(diff);
      const sign = diff === 0 ? 0 : diff > 0 ? 1 : -1;
      const isAct = idx === activeIdx;
      const y = isAct ? -14 : Math.min(4, dist * 1.4);
      const x = isAct ? 0 : sign * Math.min(8, dist * 2.5);
      const scale = isAct ? 1.12 : Math.max(0.9, 0.98 - dist * 0.025);
      const rot = isAct ? 0 : sign * Math.min(8, 2.2 + dist * 1.5);
      const z = isAct ? 20 : Math.max(1, 14 - dist);
      btn.classList.remove('is-peaked');
      btn.style.setProperty('--card-x', `${x.toFixed(1)}px`);
      btn.style.setProperty('--card-y', `${y.toFixed(1)}px`);
      btn.style.setProperty('--card-scale', scale.toFixed(3));
      btn.style.setProperty('--card-rot', `${rot.toFixed(1)}deg`);
      btn.style.setProperty('--card-z', String(z));
      btn.style.setProperty('--label-opacity', isAct ? '1' : '0');
      btn.style.setProperty('--label-y', isAct ? '0px' : '5px');
    });
  }

  let cardCenters = [];
  let rafId = null;
  let lastPointerX = null;

  function measureCenters() {
    cardCenters = cards.map((btn) => {
      const rect = btn.getBoundingClientRect();
      return rect.left + rect.width * 0.5;
    });
  }

  function renderPointerWave(pointerX) {
    if (!cardCenters.length) measureCenters();
    let bestIdx = -1;
    let bestInfluence = -1;
    const sigma = 54;
    const denom = 2 * sigma * sigma;

    cards.forEach((btn, idx) => {
      const dx = cardCenters[idx] - pointerX;
      const influence = Math.exp(-(dx * dx) / denom);
      if (influence > bestInfluence) {
        bestInfluence = influence;
        bestIdx = idx;
      }
      const isAct = idx === activeIdx;
      const y = -22 * influence + (isAct ? -6 * (1 - influence) : 3 * (1 - influence));
      const spreadX = Math.tanh(dx / 46) * 14 * (1 - influence * 0.65);
      const scale = 0.93 + 0.22 * influence + (isAct ? 0.04 * (1 - influence) : 0);
      const rot = Math.max(-8, Math.min(8, (dx / 20) * (1 - influence * 0.75)));
      const z = Math.round(5 + influence * 35);

      btn.style.setProperty('--card-x', `${spreadX.toFixed(1)}px`);
      btn.style.setProperty('--card-y', `${y.toFixed(1)}px`);
      btn.style.setProperty('--card-scale', scale.toFixed(3));
      btn.style.setProperty('--card-rot', `${rot.toFixed(1)}deg`);
      btn.style.setProperty('--card-z', String(z));
    });

    cards.forEach((btn, idx) => {
      const isPeaked = idx === bestIdx && bestInfluence > 0.35;
      const showLabel = isPeaked || idx === activeIdx;
      btn.classList.toggle('is-peaked', isPeaked);
      btn.style.setProperty('--label-opacity', showLabel ? '1' : '0');
      btn.style.setProperty('--label-y', showLabel ? '0px' : '4px');
    });
  }

  applyRestState();

  numsWrap.addEventListener('pointerenter', (ev) => {
    measureCenters();
    numsWrap.classList.add('is-hovering');
    lastPointerX = ev.clientX;
    renderPointerWave(lastPointerX);
  });

  numsWrap.addEventListener('pointermove', (ev) => {
    lastPointerX = ev.clientX;
    if (rafId !== null) return;
    rafId = window.requestAnimationFrame(() => {
      rafId = null;
      if (lastPointerX !== null) renderPointerWave(lastPointerX);
    });
  });

  numsWrap.addEventListener('pointerleave', () => {
    lastPointerX = null;
    if (rafId !== null) {
      window.cancelAnimationFrame(rafId);
      rafId = null;
    }
    applyRestState();
  });

  cards.forEach((btn, idx) => {
    btn.addEventListener('focus', () => {
      measureCenters();
      numsWrap.classList.add('is-hovering');
      if (cardCenters[idx] !== undefined) renderPointerWave(cardCenters[idx]);
    });
  });

  numsWrap.addEventListener('focusout', (ev) => {
    if (!numsWrap.contains(ev.relatedTarget)) applyRestState();
  });
}

function renderDiscoverPagination(total, totalPages) {
  const bar = document.getElementById('discoverPagination');
  if (!bar) return;
  if (total <= DISCOVER_PAGE_SIZE) {
    bar.innerHTML = '';
    return;
  }

  const cur = state.discoverPage;
  const overlapPx = totalPages > 22 ? -28 : totalPages > 14 ? -24 : totalPages > 8 ? -20 : -14;
  const numsHtml = Array.from({ length: totalPages }, (_, i) => {
    const p = i + 1;
    const isActive = p === cur;
    return `<button type="button" class="page-num-btn${isActive ? ' active' : ''}" aria-label="Trang ${p}" aria-current="${isActive ? 'page' : 'false'}" onclick="goToDiscoverPage(${p})"><span class="page-num-label">${p}</span></button>`;
  }).join('');

  bar.innerHTML = `
    <button type="button" class="page-nav-link" ${cur <= 1 ? 'disabled' : ''} onclick="goToDiscoverPage(${cur - 1})">
      ← Trước
    </button>
    <div class="page-numbers" style="--deck-overlap:${overlapPx}px;" role="navigation" aria-label="Phân trang hoạt động">${numsHtml}</div>
    <div style="display:flex; align-items:center; gap:10px;">
      <span class="page-deck-counter">Trang ${cur}/${totalPages}</span>
      <button type="button" class="page-nav-link" ${cur >= totalPages ? 'disabled' : ''} onclick="goToDiscoverPage(${cur + 1})">
        Sau →
      </button>
    </div>
  `;

  _wireStackedCardDeckPagination(bar.querySelector('.page-numbers'));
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
  return rawStatus == null ? '' : String(rawStatus).trim().toLowerCase();
}

function updateFollowingNavBadge() {
  const subs = Array.isArray(state.dashboard?.subscriptions) ? state.dashboard.subscriptions : [];
  const followingCount = subs.filter((s) => ACTIVE_FOLLOWING_STATUSES.has(_normalizeSubStatus(s.status))).length;
  const badge = document.getElementById('navFollowingBadge');
  if (badge) {
    badge.textContent = String(followingCount);
    badge.hidden = followingCount <= 0;
  }
}

function clearFanpageSelection() {
  state.selectedFanpageIds = new Set();
  state.followedFanpagesOnly = false;
  const fpOnlyCb = document.getElementById('followedFanpagesOnlyCheck');
  if (fpOnlyCb) fpOnlyCb.checked = false;
  document.getElementById('followedFanpagesOnlyRow')?.classList.remove('checked');
  const searchEl = document.getElementById('discoverFanpageSearch');
  if (searchEl) searchEl.value = '';
  _syncFanpageQuickBtnUi();
  renderDiscoverFanpageFilter();
  applyDiscoverFiltersWithLoading(true);
}

function _fanpagesSignature(fps) {
  if (!Array.isArray(fps)) return '';
  return fps
    .map((f) => `${Number(f.fanpage_id)}:${f.name || ''}:${f.is_followed ? 1 : 0}:${Number(f.ongoing_event_count || 0)}`)
    .sort()
    .join('|');
}

function _applyFanpagesCache(fps, persist = true) {
  const list = Array.isArray(fps) ? fps : [];
  const sig = _fanpagesSignature(list);
  const changed = sig !== state.fanpagesSignature || state.fanpages.length !== list.length;
  state.fanpages = list;
  state.fanpagesLoadedAt = Date.now();
  state.fanpagesSignature = sig;
  if (persist) cacheWrite(CACHE_FANPAGES_KEY, list);
  if (changed) renderDiscoverFanpageFilter();
}

function renderDiscoverFanpageFilter() {
  const listEl = document.getElementById('discoverFanpageList');
  if (!listEl) return;
  const prevScrollTop = listEl.scrollTop;
  const rawFps = Array.isArray(state.fanpages) ? state.fanpages.slice() : [];
  if (!rawFps.length) {
    listEl.innerHTML = `<span style="font-size:12.5px; color:var(--muted);">Chưa có fanpage nào.</span>`;
    return;
  }

  // Prioritize followed fanpages on top, then by ongoing event count descending, then name
  rawFps.sort((a, b) => {
    const fa = a.is_followed ? 0 : 1;
    const fb = b.is_followed ? 0 : 1;
    if (fa !== fb) return fa - fb;
    const ca = Number(a.ongoing_event_count || 0);
    const cb = Number(b.ongoing_event_count || 0);
    if (cb !== ca) return cb - ca;
    return String(a.name || '').localeCompare(String(b.name || ''), 'vi');
  });

  const fpQuery = (document.getElementById('discoverFanpageSearch')?.value || '').trim().toLowerCase();
  const fps = fpQuery
    ? rawFps.filter((fp) => `${fp.name || ''} ${fp.slug || ''}`.toLowerCase().includes(fpQuery))
    : rawFps;

  if (!fps.length) {
    listEl.innerHTML = `<span style="font-size:12.5px; color:var(--muted); padding:6px;">Không tìm thấy fanpage phù hợp.</span>`;
    return;
  }

  const followedFps = fps.filter((fp) => fp.is_followed);
  const otherFps = fps.filter((fp) => !fp.is_followed);

  const renderItem = (fp) => {
    const fid = Number(fp.fanpage_id);
    const checked = state.selectedFanpageIds.has(fid);
    const followed = Boolean(fp.is_followed);
    const ongoing = Number(fp.ongoing_event_count || 0);
    const ongoingText = ongoing > 0 ? `${ongoing} sự kiện đang diễn ra` : '0 sự kiện đang mở';
    return `
      <div class="discover-fp-item ${checked ? 'is-selected' : ''}">
        <label class="discover-fp-label">
          <input type="checkbox" class="fp-filter-cb" value="${fid}" ${checked ? 'checked' : ''} onchange="onFanpageFilterChange()" />
          <span class="discover-fp-name-wrap">
            <span class="discover-fp-name" title="${escapeHtml(fp.name)}">${escapeHtml(fp.name)}</span>
            <span class="discover-fp-ongoing ${ongoing > 0 ? 'has-events' : ''}">${escapeHtml(ongoingText)}</span>
          </span>
        </label>
        <button type="button" class="discover-fp-star ${followed ? 'is-followed' : ''}"
          title="${followed ? 'Bỏ theo dõi fanpage' : 'Theo dõi fanpage'}"
          onclick="toggleFollowFanpage(${fid}, event)">${followed ? '★' : '☆'}</button>
      </div>
    `;
  };

  const parts = [];
  if (followedFps.length) {
    parts.push(`<div class="discover-fp-section-label">Đang theo dõi (${followedFps.length})</div>`);
    parts.push(followedFps.map(renderItem).join(''));
    if (otherFps.length) {
      parts.push(`<div class="discover-fp-section-label">Fanpage khác (${otherFps.length})</div>`);
    }
  }
  if (otherFps.length) {
    parts.push(otherFps.map(renderItem).join(''));
  }
  listEl.innerHTML = parts.join('');
  listEl.scrollTop = prevScrollTop;
}

function onFanpageFilterChange() {
  const cbs = Array.from(document.querySelectorAll('.fp-filter-cb'));
  state.selectedFanpageIds = new Set(cbs.filter((cb) => cb.checked).map((cb) => Number(cb.value)));
  cbs.forEach((cb) => {
    cb.closest('.discover-fp-item')?.classList.toggle('is-selected', cb.checked);
  });
  _syncFanpageQuickBtnUi();
  applyDiscoverFiltersWithLoading(true);
}

function onFollowedFanpagesOnlyToggle(checked) {
  state.followedFanpagesOnly = Boolean(checked);
  document.getElementById('followedFanpagesOnlyRow')?.classList.toggle('checked', state.followedFanpagesOnly);
  _syncFanpageQuickBtnUi();
  applyDiscoverFiltersWithLoading(true);
}

async function toggleFollowFanpage(fanpageId, domEvent) {
  if (domEvent) domEvent.stopPropagation();
  const fid = Number(fanpageId);
  const fp = (state.fanpages || []).find((f) => Number(f.fanpage_id) === fid);
  if (!fp) return;
  const nextFollow = !fp.is_followed;
  try {
    await apiJson(`/api/client/fanpages/${fid}/follow`, {
      method: nextFollow ? 'POST' : 'DELETE',
    });
    fp.is_followed = nextFollow;
    state.fanpagesSignature = _fanpagesSignature(state.fanpages);
    state.fanpagesLoadedAt = Date.now();
    cacheWrite(CACHE_FANPAGES_KEY, state.fanpages);
    renderDiscoverFanpageFilter();
    if (state.followedFanpagesOnly) applyDiscoverFiltersAndRender(true);
    showToast(nextFollow ? `Đã theo dõi fanpage "${fp.name}".` : `Đã bỏ theo dõi fanpage "${fp.name}".`);
  } catch (err) {
    showToast(err.message || 'Không thể cập nhật theo dõi fanpage.', 'error');
  }
}

function onFollowingIncludeMissedToggle(checked) {
  state.followingIncludeMissed = Boolean(checked);
  document.getElementById('followingIncludeMissedRow')?.classList.toggle('checked', state.followingIncludeMissed);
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
}

function resetFollowingFilters() {
  // Filters are shared with `Tất cả hoạt động`; a single reset clears everything.
  resetDiscoverFilters();
}

async function unfollowEventFromCard(domEvent, eventId) {
  if (domEvent) domEvent.stopPropagation();
  const eid = Number(eventId);
  const { subEntry } = findEventAndSubscription(eid);
  const st = _normalizeSubStatus(subEntry?.status);
  if (st === 'done') return;
  const msg =
    st === 'registered' || st === 'in_progress'
      ? 'Đã hủy đăng ký hoạt động.'
      : 'Đã bỏ quan tâm hoạt động.';
  await removeSubscription(eid, msg);
}

function renderFollowingTab() {
  const feedEl = document.getElementById('followingFeedList');
  const rangeEl = document.getElementById('followingRangeLabel');
  if (!feedEl) return;
  _syncDiscoverRightTabButtons();

  if (!state.dashboard) {
    feedEl.innerHTML = buildRaccoonLoaderHtml({ compact: true });
    return;
  }

  const allSubs = (state.dashboard.subscriptions || []).filter(
    (s) => ACTIVE_FOLLOWING_STATUSES.has(_normalizeSubStatus(s.status))
  );

  const items = allSubs.sort((a, b) => {
      const evA = a.event || {};
      const evB = b.event || {};
      const sa = parseIsoDate(evA.event_start_datetime || evA.reg_end_datetime)?.getTime() ?? Number.MAX_SAFE_INTEGER;
      const sb = parseIsoDate(evB.event_start_datetime || evB.reg_end_datetime)?.getTime() ?? Number.MAX_SAFE_INTEGER;
      return sa - sb || Number(b.event_id || 0) - Number(a.event_id || 0);
  });

  if (rangeEl) rangeEl.textContent = `Hiển thị ${items.length} hoạt động đang theo dõi`;

  if (!items.length) {
    feedEl.innerHTML = '<div class="empty-box" style="padding:20px 14px; font-size:13px; color:var(--muted); text-align:center;">Chưa có hoạt động nào đang theo dõi.</div>';
    return;
  }

  feedEl.innerHTML = items
    .map((s) => {
      const ev = s.event || { event_id: s.event_id };
      const eid = Number(ev.event_id || s.event_id);
      const title = ev.title || `Hoạt động #${eid}`;
      const timeLabel = formatEventDateTimeShort(ev.event_start_datetime, ev.event_end_datetime) || 'Đang cập nhật thời gian';
      const locLabel = (ev.location || '').trim() || (ev.is_online ? 'Online' : 'Đang cập nhật địa điểm');
      return `
        <button type="button" class="discover-mini-card" onclick="openEventDetailModal(${eid})">
          <div class="discover-mini-title">${escapeHtml(title)}</div>
          <div class="discover-mini-meta">
            <span class="discover-mini-meta-row">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="4" rx="2"/><line x1="16" x2="16" y1="2" y2="6"/><line x1="8" x2="8" y1="2" y2="6"/><line x1="3" x2="21" y1="10" y2="10"/></svg>
              <span>${escapeHtml(timeLabel)}</span>
            </span>
            <span class="discover-mini-meta-row">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="3"/></svg>
              <span>${escapeHtml(locLabel)}</span>
            </span>
          </div>
        </button>
      `;
    })
    .join('');
}

/* --------------------------------------------------------------------------
   Sub-view 2C: ĐÃ ẨN & BỎ ẨN (UNHIDE)
   -------------------------------------------------------------------------- */

const DISMISS_REASON_LABELS = {
  too_far: 'Quá xa / Khó đi',
  inconvenient_time: 'Trùng giờ / Bận',
  too_busy: 'Trùng lịch',
  low_points: 'Ít điểm ĐRL',
  not_interested: 'Không hợp gu',
  deadline_too_close: 'Sát hạn',
};

function updateDiscoverSubscriptionBadges() {
  const dashSubs = Array.isArray(state.dashboard?.subscriptions) ? state.dashboard.subscriptions : [];
  const interestedIds = new Set();
  const registeredIds = new Set();
  dashSubs.forEach((s) => {
    const st = _normalizeSubStatus(s.status);
    const eid = Number(s.event_id || s.event?.event_id);
    if (!eid) return;
    if (st === 'interested') interestedIds.add(eid);
    else if (st === 'registered' || st === 'in_progress') registeredIds.add(eid);
  });

  const intBadge = document.getElementById('navInterestedBadge');
  if (intBadge) {
    intBadge.textContent = String(interestedIds.size);
    intBadge.hidden = interestedIds.size === 0;
  }
  const regBadge = document.getElementById('navRegisteredBadge');
  if (regBadge) {
    regBadge.textContent = String(registeredIds.size);
    regBadge.hidden = registeredIds.size === 0;
  }
}

function updateHiddenNavBadge() {
  const badge = document.getElementById('navHiddenBadge');
  if (!badge) return;
  const count = state.hiddenLoaded
    ? state.hiddenEvents.length
    : Array.isArray(state.dashboard?.hidden_event_ids)
    ? state.dashboard.hidden_event_ids.length
    : 0;
  badge.textContent = String(count);
  badge.hidden = count === 0;
}

async function ensureHiddenEventsLoaded(force = false) {
  if (state.hiddenLoading) return state.hiddenLoading;
  if (state.hiddenLoaded && !force) {
    renderHiddenTab();
    return null;
  }
  const feedEl = document.getElementById('hiddenFeedList');
  if (feedEl) {
    setContainerLoading(feedEl, true, 'Đang tải hoạt động đã ẩn...');
  }
  state.hiddenLoading = (async () => {
    try {
      const res = await apiJson('/api/client/hidden', { method: 'GET' });
      state.hiddenEvents = Array.isArray(res?.events) ? res.events : [];
      state.hiddenLoaded = true;
      updateHiddenNavBadge();
      renderHiddenTab();
    } catch (err) {
      if (feedEl) {
        feedEl.innerHTML = `<div class="card empty-box" style="color:var(--danger);">Không thể tải hoạt động đã ẩn: ${escapeHtml(err.message || 'Lỗi')}</div>`;
      }
    } finally {
      state.hiddenLoading = null;
      setContainerLoading(feedEl, false);
    }
  })();
  return state.hiddenLoading;
}

function renderHiddenTab() {
  const feedEl = document.getElementById('hiddenFeedList');
  const rangeEl = document.getElementById('hiddenRangeLabel');
  if (!feedEl) return;

  if (!state.hiddenLoaded) {
    if (!state.hiddenLoading) ensureHiddenEventsLoaded();
    return;
  }

  const allHidden = Array.isArray(state.hiddenEvents) ? state.hiddenEvents : [];
  const semVal = (state.discoverSemester || getDiscoverSemesterValue() || 'all').trim();
  const sortMode = (document.getElementById('discoverSortSelect')?.value || 'newest').trim();
  const query = (document.getElementById('discoverSearchInput')?.value || '').trim().toLowerCase();
  const catSet = getSelectedCategories();

  let items = allHidden.filter((ev) => {
    if (semVal && semVal !== 'all') {
      const evSem = String(ev.semester || '').toLowerCase();
      if (!evSem.includes(semVal.toLowerCase())) return false;
    }
    if (catSet && !catSet.has(Number(ev.category || 0))) return false;
    if (!matchesFormatFilter(ev)) return false;
    if (query) {
      const hay = `${ev.title || ''} ${ev.organizer || ''} ${ev.tag_label || ''} ${ev.location || ''} ${ev.description || ''}`.toLowerCase();
      if (!hay.includes(query)) return false;
    }
    return true;
  });

  items = items.slice().sort((a, b) => {
    if (sortMode === 'credit') {
      const pa = Number(a.min_credit ?? 0);
      const pb = Number(b.min_credit ?? 0);
      return pb - pa || Number(b.event_id || 0) - Number(a.event_id || 0);
    }
    if (sortMode === 'event_start') {
      const sa = parseIsoDate(a.event_start_datetime || a.reg_end_datetime)?.getTime() ?? Number.MAX_SAFE_INTEGER;
      const sb = parseIsoDate(b.event_start_datetime || b.reg_end_datetime)?.getTime() ?? Number.MAX_SAFE_INTEGER;
      return sa - sb || Number(b.event_id || 0) - Number(a.event_id || 0);
    }
    if (sortMode === 'deadline') {
      const da = parseIsoDate(a.reg_end_datetime || a.event_start_datetime)?.getTime() ?? Number.MAX_SAFE_INTEGER;
      const db = parseIsoDate(b.reg_end_datetime || b.event_start_datetime)?.getTime() ?? Number.MAX_SAFE_INTEGER;
      return da - db || Number(b.event_id || 0) - Number(a.event_id || 0);
    }
    return 0; // Keep newest-hidden order by default
  });

  if (rangeEl) {
    rangeEl.textContent = items.length === 0
      ? 'Hiển thị 0 hoạt động đã ẩn'
      : `Hiển thị ${items.length} hoạt động đã ẩn`;
  }

  if (!allHidden.length) {
    feedEl.innerHTML = `
      <div class="card empty-box">
        <div>Chưa có hoạt động nào bị ẩn. Khi bạn bấm <strong>Ẩn</strong> ở trang Đề xuất hoặc Khám phá, hoạt động sẽ xuất hiện tại đây để bạn có thể bỏ ẩn bất cứ lúc nào.</div>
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
    feedEl.innerHTML = '<div class="card empty-box">Không tìm thấy hoạt động đã ẩn phù hợp với bộ lọc hiện tại.</div>';
    return;
  }

  feedEl.innerHTML = items.map((ev) => _renderHiddenEventCard(ev)).join('');
}

function _renderHiddenEventCard(ev) {
  const eid = Number(ev.event_id);
  const pts = Number(ev.min_credit ?? 0);
  const ptsBadge = pts > 0 ? `+${pts}đ` : 'Hoạt động';
  const catLabel = ev.tag_label || (ev.category ? `Mục ${ev.category}` : 'Chưa phân loại');
  const modeInfo = resolveEventModeInfo(ev);
  const timeText = ev.reg_end_datetime
    ? `Hạn ĐK: ${formatEventDateTimeShort(ev.reg_end_datetime)}`
    : ev.event_start_datetime
    ? formatEventDateTimeShort(ev.event_start_datetime, ev.event_end_datetime)
    : 'Thời gian linh hoạt';
  const locText = modeInfo.mode === 'online' ? 'Online' : (ev.location || modeInfo.label);
  const reasonLabel = ev.dismiss_reason ? (DISMISS_REASON_LABELS[ev.dismiss_reason] || ev.dismiss_reason) : '';

  return `
    <article class="card event-card" onclick="openEventDetailModal(${eid})">
      <div class="event-card-top">
        <div>
          <h3 class="event-title">${escapeHtml(ev.title || 'Hoạt động')}</h3>
          <div class="event-org">${escapeHtml(ev.organizer || 'Đơn vị tổ chức')}</div>
        </div>
        <div class="event-badges">
          <span class="event-points-label">${escapeHtml(ptsBadge)}</span>
          <span class="badge-tag">${escapeHtml(catLabel)}</span>
        </div>
      </div>
      <div class="event-meta-row">
        <span class="event-meta-item">${escapeHtml(timeText)}</span>
        <span class="event-meta-item">${escapeHtml(locText)}</span>
        ${reasonLabel ? `<span class="hidden-reason-pill">Lý do ẩn: ${escapeHtml(reasonLabel)}</span>` : ''}
      </div>
      <div class="event-card-actions">
        <button type="button" class="event-unhide-btn" onclick="unhideEvent(event, ${eid})">
          Bỏ ẩn
        </button>
      </div>
    </article>
  `;
}

async function unhideEvent(domEvent, eventId) {
  if (domEvent) domEvent.stopPropagation();
  const eid = Number(eventId);
  try {
    await apiJson('/api/client/behavior/revert', {
      method: 'POST',
      body: JSON.stringify({
        event_id: `db_${eid}`,
        action: 'dismiss',
      }),
    });
    state.hiddenEvents = (state.hiddenEvents || []).filter((e) => Number(e.event_id) !== eid);
    if (state.dashboard && Array.isArray(state.dashboard.hidden_event_ids)) {
      state.dashboard.hidden_event_ids = state.dashboard.hidden_event_ids.filter((id) => Number(id) !== eid);
    }
    updateHiddenNavBadge();
    renderHiddenTab();
    invalidateDiscoverCache();
    recState.dirty = true;
    showToast('Đã bỏ ẩn hoạt động và cập nhật lại trọng số gợi ý.');
  } catch (err) {
    showToast(err.message || 'Không thể bỏ ẩn hoạt động.');
  }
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
  const stackEl = document.getElementById('historyAccordionStack');
  const seq = ++state.progressSeq;
  setContainerLoading(stackEl, true, 'Đang tải lịch sử...');
  const startedAt = Date.now();
  try {
    await _waitNextPaint();
    if (seq !== state.progressSeq) return;
    const qParam = semVal !== 'all' ? `?semester=${encodeURIComponent(semVal)}` : '';
    const res = await apiJson(`/api/client/subscriptions${qParam}`, { method: 'GET' });
    if (seq !== state.progressSeq) return;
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
    if (seq !== state.progressSeq) return;
    showToast(err.message || 'Không thể lọc hoạt động theo học kỳ.');
  } finally {
    if (seq === state.progressSeq) {
      const elapsed = Date.now() - startedAt;
      if (elapsed < 180) {
        await new Promise((r) => setTimeout(r, 180 - elapsed));
      }
      setContainerLoading(stackEl, false);
    }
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
              const endMs = ev.event_end_datetime ? Date.parse(ev.event_end_datetime) : NaN;
              const isDoneBeforeEnd = isDone && !Number.isNaN(endMs) && Date.now() < endMs;
              const ptsSuffix = isDone
                ? (isDoneBeforeEnd ? ' (dự tính)' : '')
                : ' (tạm tính)';

              return `
                <tr class="history-event-row" data-event-id="${eid}" data-points="${pts}"${isDoneBeforeEnd ? ` data-done-before-end="1" data-end-time="${escapeHtml(ev.event_end_datetime || '')}"` : ''}>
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
                  <td style="font-weight:700; color:${isDone && !isDoneBeforeEnd ? 'var(--brand)' : 'var(--text-secondary)'}; font-variant-numeric:tabular-nums;">
                    <div class="hist-pts-cell">
                      <span>${pts}${ptsSuffix}</span>
                    </div>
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
  const subEntries = (state.dashboard?.subscriptions || []).filter((s) => Number(s.event_id) === eid);
  const subEntry = subEntries[0] || null;
  const discoverEv = state.allEvents.find((e) => Number(e.event_id) === eid) || null;
  const upcomingEv =
    (state.dashboard?.upcoming_3days?.events || []).find((e) => Number(e.event_id) === eid) ||
    (state.dashboard?.upcoming_3days?.days || [])
      .flatMap((d) => (Array.isArray(d.events) ? d.events : []))
      .find((e) => Number(e.event_id) === eid) ||
    null;
  const recEv = recState.eventIndex.get(eid) || null;
  const hiddenEv = (state.hiddenEvents || []).find((e) => Number(e.event_id) === eid) || null;
  const ev = discoverEv || (recEv?._isFullClientEvent ? recEv : null) || hiddenEv || upcomingEv || subEntry?.event || recEv || null;
  return { ev, subEntry, subEntries };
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
  const rawImgUrl = String(urls[idx] || '').trim();
  img.loading = 'lazy';
  img.decoding = 'async';
  img.src = /^https?:\/\//i.test(rawImgUrl)
    ? `/api/media/proxy?url=${encodeURIComponent(rawImgUrl)}`
    : rawImgUrl;

  const multi = urls.length > 1;
  if (prevBtn) prevBtn.hidden = !multi;
  if (nextBtn) nextBtn.hidden = !multi;
  if (counter) {
    counter.hidden = !multi;
    counter.textContent = `${idx + 1} / ${urls.length}`;
  }
}

function isEventUpdatedWithin72HoursOfFirstSeen(ev) {
  const createdAt = Date.parse(ev?.created_at || '');
  const updatedAt = Date.parse(ev?.updated_at || '');
  const elapsedMs = updatedAt - createdAt;
  return Number.isFinite(createdAt) &&
    Number.isFinite(updatedAt) &&
    elapsedMs > 0 &&
    elapsedMs <= 72 * 60 * 60 * 1000;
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
  updateHiddenNavBadge();
  updateDiscoverSubscriptionBadges();
  renderFollowingTab();
  if (state.hiddenLoaded) {
    renderHiddenTab();
  }
  renderHistoryTab();
  recState.dirty = true;
  if (state.activeTab === 'recommend' && recState.payload) {
    renderRecommendMmr();
  } else if (state.activeTab === 'timetable') {
    _syncActiveCalendarAfterSubChange();
  }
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
    if (state.activeTab === 'recommend' && recState.payload) {
      renderRecommendMmr();
    } else if (state.activeTab === 'timetable') {
      _syncActiveCalendarAfterSubChange();
    }
    if (detailEl && !detailEl.hidden && state.activeDetailEventId === eid) {
      openEventDetailModal(eid);
    }
  };
}

let _pendingRegConflictResolver = null;

function resolveRegisterConflictModal(confirmed) {
  const modal = document.getElementById('registerConflictModal');
  if (modal) modal.hidden = true;
  if (_pendingRegConflictResolver) {
    const resolve = _pendingRegConflictResolver;
    _pendingRegConflictResolver = null;
    resolve(Boolean(confirmed));
  }
}

async function confirmEventRegistrationConflict(ev) {
  const eid = Number(ev?.event_id);
  if (!eid) return true;
  let data = null;
  try {
    data = await apiJson(`/api/client/events/${eid}/conflict-check`, { method: 'GET' });
  } catch (_) {
    return true;
  }
  const conflicts = Array.isArray(data?.conflicts) ? data.conflicts : [];
  if (!data?.has_conflict || !conflicts.length) {
    return true;
  }

  const modal = document.getElementById('registerConflictModal');
  const nameEl = document.getElementById('regConflictEventName');
  const listEl = document.getElementById('regConflictList');
  if (!modal || !listEl) return true;

  if (nameEl) nameEl.textContent = ev?.title || `Sự kiện #${eid}`;
  listEl.innerHTML = conflicts
    .map((c) => {
      const title = escapeHtml(c.title || '(Không có tiêu đề)');
      const timeLabel = c.time_label ? `<strong>${escapeHtml(c.time_label)}</strong>` : '';
      const srcLabel = c.source_label ? `<span style="color:var(--muted);">(${escapeHtml(c.source_label)})</span>` : '';
      return `<li>${title}${timeLabel ? ` · ${timeLabel}` : ''} ${srcLabel}</li>`;
    })
    .join('');

  if (_pendingRegConflictResolver) {
    _pendingRegConflictResolver(false);
    _pendingRegConflictResolver = null;
  }
  modal.hidden = false;
  setTimeout(() => document.getElementById('regConflictContinueBtn')?.focus(), 40);
  return new Promise((resolve) => {
    _pendingRegConflictResolver = resolve;
  });
}

async function onClickRegisterLink(domEvent, eventId) {
  if (domEvent) {
    domEvent.stopPropagation();
    domEvent.preventDefault();
  }
  const eid = Number(eventId);
  const { ev, subEntry } = findEventAndSubscription(eid);
  if (!ev) return;

  const regTrust = getExternalUrlTrust(ev.registration_url);
  if (regTrust && !confirmExternalUrlNavigation(regTrust)) {
    return;
  }

  const openRegUrl = () => {
    if (regTrust?.url) {
      window.open(regTrust.url, '_blank', 'noopener,noreferrer');
    }
  };

  if (state.pendingSubEventIds.has(eid)) return;
  if (subEntry && subEntry.status !== 'interested') {
    openRegUrl();
    return;
  }

  state.pendingSubEventIds.add(eid);
  const proceed = await confirmEventRegistrationConflict(ev);
  if (!proceed) {
    state.pendingSubEventIds.delete(eid);
    return;
  }
  openRegUrl();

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
    if (state.allEvents.length) renderDiscoverFeed();
  }
}

function _buildSubscriptionPayload(ev, { status = null, role = 'participant', roles = null } = {}) {
  const sc = _extractScoreComponentsForBehavior(ev);
  const body = {
    event_id: Number(ev.event_id),
    role: role || 'participant',
    gain: sc?.gain ?? ev.gain,
    fit: sc?.fit ?? ev.fit,
    interested: sc?.interest ?? ev.interested,
    urgency: sc?.urgency ?? ev.urgency,
  };
  if (Array.isArray(roles) && roles.length) body.roles = roles;
  if (status) body.status = status;
  return body;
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

  state.pendingSubEventIds.add(eid);
  if (!ev.registration_url) {
    const proceed = await confirmEventRegistrationConflict(ev);
    if (!proceed) {
      state.pendingSubEventIds.delete(eid);
      return;
    }
  }

  const optimisticStatus = ev.registration_url ? 'interested' : 'registered';
  const rollback = applyOptimisticSubscription(eid, {
    status: optimisticStatus,
    role: 'participant',
  });
  showToast(
    ev.registration_url
      ? 'Đã đánh dấu quan tâm hoạt động! Nhấn "Đăng ký ↗" để điền biểu mẫu.'
      : 'Đã đăng ký tham gia hoạt động!'
  );

  try {
    const res = await apiJson('/api/client/subscriptions', {
      method: 'POST',
      body: JSON.stringify(_buildSubscriptionPayload(ev, { role: 'participant' })),
    });
    applyDashboardPayload(res.dashboard);
  } catch (err) {
    rollback();
    showToast(err.message);
  } finally {
    state.pendingSubEventIds.delete(eid);
    if (state.allEvents.length) renderDiscoverFeed();
  }
}

function formatMilestoneDateTime(iso) {
  const d = parseIsoDate(iso);
  if (!d) return '';
  const hm = formatTimeVN(iso);
  const datePart = formatDateVN(iso);
  return hm !== '00:00' ? `${datePart} · ${hm}` : datePart;
}

function formatSubeventTimeRange(sub) {
  const startIso = sub?.event_start_datetime;
  const endIso = sub?.event_end_datetime;
  const startDt = parseIsoDate(startIso);
  const endDt = parseIsoDate(endIso);
  if (startDt && endDt) {
    const startDate = formatDateVN(startIso);
    const endDate = formatDateVN(endIso);
    if (startDate === endDate) {
      return `${startDate} · ${formatTimeVN(startIso)} – ${formatTimeVN(endIso)}`;
    }
    return `${formatMilestoneDateTime(startIso)} – ${formatMilestoneDateTime(endIso)}`;
  }
  if (startDt) return `Bắt đầu: ${formatMilestoneDateTime(startIso)}`;
  if (endDt) return `Kết thúc: ${formatMilestoneDateTime(endIso)}`;
  return 'Thời gian linh hoạt';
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
      value: isClientEventOpenForRegistration(ev) ? 'Mở tự do / Không giới hạn' : 'Đã đóng đăng ký',
      forceStatus: isClientEventOpenForRegistration(ev) ? 'neutral' : 'passed',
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

  const subevents = Array.isArray(ev?.subevents) ? ev.subevents.slice() : [];
  subevents.sort((a, b) => {
    const ta = parseIsoDate(a?.event_start_datetime || a?.event_end_datetime)?.getTime() ?? Number.MAX_SAFE_INTEGER;
    const tb = parseIsoDate(b?.event_start_datetime || b?.event_end_datetime)?.getTime() ?? Number.MAX_SAFE_INTEGER;
    return ta - tb || Number(a?.event_id || 0) - Number(b?.event_id || 0);
  });
  subevents.forEach((sub, idx) => {
    const sStart = parseIsoDate(sub?.event_start_datetime);
    const sEnd = parseIsoDate(sub?.event_end_datetime);
    const sTitle = String(sub?.title || '').trim() || `Hoạt động thành phần #${idx + 1}`;
    const isOngoing = Boolean(sStart && sEnd && sStart.getTime() <= nowMs && nowMs <= sEnd.getTime());
    const refTs = sEnd ? sEnd.getTime() : sStart ? sStart.getTime() : null;
    milestones.push({
      key: `sub_${sub?.event_id || idx}`,
      order: 3.5,
      label: sTitle,
      ts: refTs,
      value: formatSubeventTimeRange(sub),
      isOngoing,
      isSubevent: true,
    });
  });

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
    .map((m, idx) => {
      let cls = 'upcoming';
      let tagHtml = '';
      if (m.isOngoing) {
        cls = 'next';
        tagHtml = '<span class="detail-tl-tag next">Đang diễn ra</span>';
      } else if (m.ts !== null) {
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

      const subCls = m.isSubevent ? ' is-subevent' : '';
      const nextM = idx < milestones.length - 1 ? milestones[idx + 1] : null;
      let lineHtml = '';
      if (nextM) {
        const x1 = m.isSubevent ? 23 : 9;
        const x2 = nextM.isSubevent ? 23 : 9;
        const shape =
          x1 === x2
            ? `<line x1="${x1}" y1="0" x2="${x2}" y2="100" vector-effect="non-scaling-stroke" />`
            : `<path d="M ${x1} 0 C ${x1} 45, ${x2} 55, ${x2} 100" vector-effect="non-scaling-stroke" />`;
        lineHtml = `<svg class="detail-tl-line" viewBox="0 0 32 100" preserveAspectRatio="none" aria-hidden="true">${shape}</svg>`;
      }

      return `
        <li class="detail-tl-item ${cls}${subCls}">
          <span class="detail-tl-track" aria-hidden="true">${lineHtml}<span class="detail-tl-dot"></span></span>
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

  if (typeof closeDashPetBubble === 'function') {
    closeDashPetBubble();
  }

  const numEid = Number(ev.event_id);
  if (Number.isFinite(numEid) && !state.trackedClickEventIds.has(numEid)) {
    state.trackedClickEventIds.add(numEid);
    trackClientBehavior(numEid, 'click', ev);
  }

  state.activeDetailEventId = Number(ev.event_id);
  state.activeDetailImages = extractValidImageUrls(ev);
  state.activeDetailImageIdx = 0;
  renderDetailImageStage();

  const isEnded = isClientEventEnded(ev);
  const isRegClosed = isClientRegistrationClosed(ev);
  const modeInfo = resolveEventModeInfo(ev);

  document.getElementById('detailModalTitle').textContent = ev.title || 'Hoạt động';
  document.getElementById('detailModalOrg').textContent = ev.organizer || 'Nhà trường';
  _syncDetailFollowFanpageBtn(ev);
  const updatedBanner = document.getElementById('detailUpdatedBanner');
  if (updatedBanner) {
    updatedBanner.hidden = !isEventUpdatedWithin72HoursOfFirstSeen(ev);
  }

  const catText = ev.category ? `Mục ${ev.category}` : 'ĐRL';
  const pts = subEntry ? Number(subEntry.display_points || ev.min_credit || 0) : Number(ev.min_credit || 0);
  document.getElementById('detailModalBadge').textContent = `+${pts} ĐRL · ${catText}`;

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

  const ownDesc = String(ev.description || '').trim();
  const parentDesc =
    !ownDesc && ev.parent_event_id != null
      ? String(findEventAndSubscription(ev.parent_event_id)?.ev?.description || '').trim()
      : '';
  document.getElementById('detailAboutText').textContent =
    ownDesc || parentDesc || 'Thông tin chi tiết về hoạt động được cập nhật tại đường dẫn chính thức của Ban tổ chức.';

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

  const explainSec = document.getElementById('detailExplainSection');
  const explainBody = document.getElementById('detailExplainBody');
  const explainSlotEl = document.getElementById('detailExplainSlotTag');
  if (explainSec && explainBody) {
    const recCached = Number.isFinite(numEid) ? recState.eventIndex.get(numEid) : null;
    const explainObj = ev.explanation || recCached?.explanation || null;
    const slotType = ev.selection_trace?.slot_type || recCached?.selection_trace?.slot_type || '';
    const isMandSlot = Boolean(ev.is_mandatory || slotType === 'mandatory' || explainObj?.primary?.code === 'SEL_MANDATORY');
    const isExploreSlot = slotType === 'exploration' || String(explainObj?.primary?.code || '').startsWith('SEL_EXPLORATION');
    if (explainObj && (explainObj.primary?.text || explainObj.summary_text)) {
      explainBody.innerHTML = _buildExplainDetailContentHtml(explainObj);
      if (explainSlotEl) {
        if (isMandSlot) {
          explainSlotEl.textContent = 'Bắt buộc';
          explainSlotEl.className = 'rec-slot-pill is-mandatory';
          explainSlotEl.hidden = false;
        } else if (isExploreSlot) {
          explainSlotEl.textContent = 'Khám phá mới';
          explainSlotEl.className = 'rec-slot-pill is-exploration';
          explainSlotEl.hidden = false;
        } else {
          explainSlotEl.hidden = true;
        }
      }
      explainSec.hidden = false;
    } else {
      explainBody.innerHTML = '';
      if (explainSlotEl) explainSlotEl.hidden = true;
      explainSec.hidden = true;
    }
  }

  // Role checkboxes & lifecycle quick actions
  const subEntriesAll = (state.dashboard?.subscriptions || []).filter(
    (s) => Number(s.event_id) === Number(ev.event_id)
  );
  const subNorm = subEntry ? _normalizeSubStatus(subEntry.status || 'interested') : '';
  const showProgressPanel =
    subNorm === 'registered' || subNorm === 'in_progress' || subNorm === 'done';
  const _normRoleToken = (r) =>
    r === 'organizer' || r === 'host'
      ? 'host'
      : r === 'volunteer' || r === 'collaborator'
        ? 'collaborator'
        : 'participant';
  const savedRolesList = subEntriesAll.length
    ? Array.from(new Set(subEntriesAll.map((s) => _normRoleToken(s.role))))
    : Array.isArray(ev?.subscription?.roles) && ev.subscription.roles.length
      ? Array.from(new Set(ev.subscription.roles.map(_normRoleToken)))
      : subEntry
        ? [_normRoleToken(subEntry.role)]
        : [];
  state.detailSavedRoles = new Set(savedRolesList);
  state.detailSelectedRoles = new Set(savedRolesList.length ? savedRolesList : ['participant']);

  const startRaw = ev.event_start_datetime || null;
  const startMs = startRaw ? Date.parse(startRaw) : NaN;
  const hasStarted = Number.isNaN(startMs) ? true : Date.now() >= startMs;
  const isRegisteredOrInProgress = subNorm === 'registered' || subNorm === 'in_progress';
  const canComplete = isRegisteredOrInProgress && hasStarted;
  const cannotCompleteReason = !isRegisteredOrInProgress
    ? 'Cần đăng ký tham gia sự kiện trước khi đánh dấu hoàn thành'
    : `Chỉ có thể hoàn thành sau khi sự kiện bắt đầu (${formatDateVN(new Date(startMs).toISOString())})`;

  const roleRow = document.getElementById('detailRoleRow');
  if (roleRow) {
    roleRow.hidden = true;
    roleRow.style.display = 'none';
  }

  const modalLayout = document.getElementById('detailModalLayout');
  if (modalLayout) {
    modalLayout.classList.toggle('has-progress-panel', showProgressPanel);
  }

  const progressPanel = document.getElementById('detailProgressPanel');
  if (progressPanel) {
    progressPanel.hidden = !showProgressPanel;
    if (showProgressPanel) {
      const statusTextEl = document.getElementById('detailProgressStatusText');
      if (statusTextEl) {
        statusTextEl.textContent =
          subNorm === 'done'
            ? 'Đã hoàn thành'
            : subNorm === 'in_progress'
              ? 'Đang tham gia'
              : 'Đã đăng ký';
      }
      const cancelBtn = document.getElementById('detailProgressCancelBtn');
      if (cancelBtn) {
        cancelBtn.hidden = subNorm === 'done';
        cancelBtn.textContent = 'Hủy tham gia';
      }
      const completeBtn = document.getElementById('detailProgressCompleteBtn');
      if (completeBtn) {
        if (subNorm === 'done') {
          completeBtn.hidden = true;
        } else {
          completeBtn.hidden = false;
          completeBtn.disabled = !canComplete;
          completeBtn.title = canComplete ? '' : cannotCompleteReason;
        }
      }
    }
  }

  _syncDetailRoleControls(!subEntry && isRegClosed, Boolean(subEntry));

  const lcBox = document.getElementById('detailLifecycleControls');
  if (lcBox) {
    if (!subEntry) {
      lcBox.innerHTML = `<span class="badge-neutral">Chưa lưu vào lịch sử</span>`;
    } else if (!showProgressPanel) {
      const st = subEntry.status;
      const btns = [];
      if (st === 'interested') {
        btns.push(
          `<button type="button" class="btn btn-outline btn-sm" onclick="updateSubscriptionLifecycle(${ev.event_id}, 'registered')">Xác nhận đã ĐK</button>`
        );
      }
      if (st !== 'done') {
        if (canComplete) {
          btns.push(
            `<button type="button" class="btn btn-primary btn-sm" onclick="updateSubscriptionLifecycle(${ev.event_id}, 'done')">Đánh dấu Hoàn thành</button>`
          );
        } else {
          btns.push(
            `<button type="button" class="btn btn-primary btn-sm" disabled title="${escapeHtml(cannotCompleteReason)}" style="opacity:0.55; cursor:not-allowed;">Đánh dấu Hoàn thành</button>`
          );
        }
      } else {
        btns.push(`<span class="badge-mint">✓ Đã cộng điểm ĐRL</span>`);
      }
      btns.push(
        `<button type="button" class="btn btn-outline btn-sm" onclick="closeModal('detailModal'); openEvidenceModal(${ev.event_id})">Minh chứng (${subEntry.evidence_count || 0})</button>`
      );
      const normSt = _normalizeSubStatus(st);
      if (normSt !== 'interested' && normSt !== 'registered' && normSt !== 'in_progress') {
        btns.push(
          `<button type="button" class="icon-btn danger" title="Xóa khỏi lịch sử" onclick="removeSubscription(${ev.event_id})">✕</button>`
        );
      }
      lcBox.innerHTML = btns.join('');
    } else {
      lcBox.innerHTML = '';
    }
  }

  // Related Links: show Facebook post ('Đường dẫn bài viết') if source is Facebook,
  // and registration link ('Đường dẫn đăng ký') if registration_url is present.
  const safeDetailPostUrl = safeExternalUrl(ev.post_url);
  const safeDetailRegUrl = safeExternalUrl(ev.registration_url);
  const srcType = String(ev.source_type || '').trim().toLowerCase();
  let isFbHost = false;
  if (safeDetailPostUrl) {
    try {
      const host = new URL(safeDetailPostUrl).hostname.replace(/\.$/, '').toLowerCase();
      isFbHost = /(?:^|\.)(?:facebook\.com|fb\.com|fb\.watch)$/i.test(host);
    } catch (_) {}
  }
  const isFromFacebook = srcType === 'facebook' || srcType === 'fb' || isFbHost;

  const relatedLinks = [];
  if (safeDetailPostUrl && isFromFacebook) {
    relatedLinks.push({
      label: 'Đường dẫn bài viết',
      url: safeDetailPostUrl,
      disabled: false,
    });
  }
  if (safeDetailRegUrl) {
    const regEndDt = parseIsoDate(ev.reg_end_datetime);
    const isPastRegEnd = Boolean((regEndDt && regEndDt.getTime() < Date.now()) || isRegClosed);
    relatedLinks.push({
      label: isPastRegEnd ? 'Đường dẫn đăng ký (Đã quá hạn)' : 'Đường dẫn đăng ký',
      url: safeDetailRegUrl,
      disabled: isPastRegEnd,
    });
  }

  const linkSec = document.getElementById('detailRelatedLinkSection');
  const linkListEl = document.getElementById('detailRelatedLinksList');
  if (relatedLinks.length && linkSec && linkListEl) {
    linkSec.hidden = false;
    linkListEl.innerHTML = '';
    for (const item of relatedLinks) {
      const linkTrust = getExternalUrlTrust(item.url);
      const isWarnLink = Boolean(linkTrust && linkTrust.tier !== 'trusted' && !item.disabled);

      const itemWrap = document.createElement('div');
      itemWrap.className = 'related-link-item';

      const anchor = document.createElement('a');
      anchor.className = 'related-link-bar';
      anchor.href = item.disabled ? '#' : item.url;
      anchor.target = '_blank';
      anchor.rel = 'noopener noreferrer';
      anchor.classList.toggle('ended', item.disabled);
      anchor.classList.toggle('external-warn', isWarnLink);
      anchor.setAttribute('aria-disabled', item.disabled ? 'true' : 'false');
      if (isWarnLink) {
        anchor.onclick = (e) => {
          if (!confirmExternalUrlNavigation(linkTrust)) {
            e.preventDefault();
          }
        };
      }

      const meta = document.createElement('span');
      meta.className = 'related-link-meta';

      const labelEl = document.createElement('span');
      labelEl.className = 'related-link-label';
      labelEl.textContent = item.label;

      const urlEl = document.createElement('span');
      urlEl.className = 'related-link-url';
      urlEl.textContent = item.url.replace(/^https?:\/\//i, '').slice(0, 68);

      meta.appendChild(labelEl);
      meta.appendChild(urlEl);

      const arrow = document.createElement('span');
      arrow.setAttribute('aria-hidden', 'true');
      arrow.textContent = '↗';

      anchor.appendChild(meta);
      anchor.appendChild(arrow);
      itemWrap.appendChild(anchor);

      if (linkTrust && !item.disabled) {
        const noticeEl = document.createElement('div');
        noticeEl.className = `related-link-trust-notice ${linkTrust.tier === 'trusted' ? 'trusted' : 'warn'}`;
        noticeEl.textContent =
          linkTrust.tier === 'trusted' ? `✓ ${linkTrust.trustedText}` : `⚠ ${linkTrust.warningText}`;
        itemWrap.appendChild(noticeEl);
      }

      linkListEl.appendChild(itemWrap);
    }
  } else if (linkSec) {
    linkSec.hidden = true;
    if (linkListEl) linkListEl.innerHTML = '';
  }

  // Footer status & Primary CTA (grey out & lock registration when ended or past registration deadline)
  const footerNote = document.getElementById('detailFooterStatus');
  const closeFooterBtn = document.getElementById('detailCloseBtn');
  const cancelSubBtn = document.getElementById('detailCancelSubBtn');
  const primaryBtn = document.getElementById('detailPrimaryBtn');
  if (footerNote) {
    footerNote.textContent = subEntry
      ? `Trạng thái của bạn: ${statusLabelVN(subEntry.status)}`
      : isEnded
        ? 'Hoạt động đã kết thúc'
        : isRegClosed
          ? 'Đã quá hạn đăng ký'
          : 'Đang mở đăng ký';
  }
  if (closeFooterBtn) {
    closeFooterBtn.hidden = !showProgressPanel;
  }
  if (cancelSubBtn) {
    if (showProgressPanel) {
      cancelSubBtn.hidden = true;
      cancelSubBtn.disabled = false;
      cancelSubBtn.classList.remove('is-disabled');
      cancelSubBtn.setAttribute('aria-disabled', 'false');
    } else if (subEntry && subNorm === 'interested') {
      cancelSubBtn.hidden = false;
      cancelSubBtn.textContent = 'Bỏ quan tâm';
      cancelSubBtn.disabled = false;
      cancelSubBtn.classList.remove('is-disabled');
      cancelSubBtn.setAttribute('aria-disabled', 'false');
    } else if (!subEntry) {
      const interestDisabled = isRegClosed || state.pendingSubEventIds.has(numEid);
      cancelSubBtn.hidden = false;
      cancelSubBtn.textContent = 'Quan tâm';
      cancelSubBtn.disabled = interestDisabled;
      cancelSubBtn.classList.toggle('is-disabled', interestDisabled);
      cancelSubBtn.setAttribute('aria-disabled', interestDisabled ? 'true' : 'false');
    } else {
      cancelSubBtn.hidden = true;
      cancelSubBtn.disabled = false;
      cancelSubBtn.classList.remove('is-disabled');
      cancelSubBtn.setAttribute('aria-disabled', 'false');
    }
  }
  if (primaryBtn) {
    primaryBtn.hidden = (showProgressPanel && subNorm !== 'done') || subNorm === 'missed';
    if (!subEntry) {
      primaryBtn.textContent = ev.registration_url ? 'Đăng ký tham gia ↗' : 'Đăng ký tham gia';
      primaryBtn.disabled = isRegClosed;
      primaryBtn.classList.toggle('is-disabled', isRegClosed);
      primaryBtn.setAttribute('aria-disabled', isRegClosed ? 'true' : 'false');
    } else if (subNorm === 'interested') {
      primaryBtn.textContent = ev.registration_url ? 'Mở form đăng ký ↗' : 'Đăng ký tham gia';
      primaryBtn.disabled = isRegClosed;
      primaryBtn.classList.toggle('is-disabled', isRegClosed);
      primaryBtn.setAttribute('aria-disabled', isRegClosed ? 'true' : 'false');
    } else if (subNorm === 'missed') {
      primaryBtn.disabled = true;
      primaryBtn.classList.add('is-disabled');
      primaryBtn.setAttribute('aria-disabled', 'true');
    } else {
      primaryBtn.textContent = 'Quản lý minh chứng';
      primaryBtn.disabled = false;
      primaryBtn.classList.remove('is-disabled');
      primaryBtn.setAttribute('aria-disabled', 'false');
    }
  }

  document.getElementById('detailModal').hidden = false;
}

function _areRoleSetsEqual(a, b) {
  if (!a || !b || a.size !== b.size) return false;
  for (const v of a) {
    if (!b.has(v)) return false;
  }
  return true;
}

function _syncDetailRoleControls(disabled = false, isSubscribed = null) {
  const selected = state.detailSelectedRoles instanceof Set ? state.detailSelectedRoles : new Set(['participant']);
  const saved = state.detailSavedRoles instanceof Set ? state.detailSavedRoles : new Set();
  const subscribed = isSubscribed !== null ? isSubscribed : saved.size > 0;
  const dirty = subscribed && !_areRoleSetsEqual(selected, saved);

  document.querySelectorAll('#detailRoleCheckboxes input.detail-role-checkbox').forEach((cb) => {
    cb.checked = selected.has(cb.value);
    cb.disabled = Boolean(disabled);
  });

  document.querySelectorAll('#detailProgressPanel .detail-role-circle-btn').forEach((btn) => {
    const roleVal = btn.getAttribute('data-role') || '';
    const isSel = selected.has(roleVal);
    btn.classList.toggle('is-selected', isSel);
    btn.setAttribute('aria-checked', isSel ? 'true' : 'false');
  });

  const inlineSaveBtn = document.getElementById('detailSaveRolesBtn');
  if (inlineSaveBtn) {
    inlineSaveBtn.hidden = !subscribed;
    inlineSaveBtn.disabled = !dirty;
  }
  const panelSaveBtn = document.getElementById('detailProgressSaveRolesBtn');
  if (panelSaveBtn) {
    panelSaveBtn.disabled = !dirty;
  }
}

function onDetailRoleCheckboxToggle(roleValue, checked) {
  if (!(state.detailSelectedRoles instanceof Set)) {
    state.detailSelectedRoles = new Set();
  }
  if (checked) {
    state.detailSelectedRoles.add(roleValue);
  } else {
    state.detailSelectedRoles.delete(roleValue);
  }
  _syncDetailRoleControls(false);
}

function onDetailSelectRole(roleValue) {
  if (!(state.detailSelectedRoles instanceof Set)) {
    state.detailSelectedRoles = new Set();
  }
  if (state.detailSelectedRoles.has(roleValue)) {
    state.detailSelectedRoles.delete(roleValue);
  } else {
    state.detailSelectedRoles.add(roleValue);
  }
  _syncDetailRoleControls(false);
}

async function onDetailSaveRoles() {
  const eid = Number(state.activeDetailEventId);
  if (!eid || state.pendingSubEventIds.has(eid)) return;
  const roles = Array.from(state.detailSelectedRoles instanceof Set ? state.detailSelectedRoles : []);
  state.pendingSubEventIds.add(eid);
  try {
    const res = await apiJson(`/api/client/subscriptions/${eid}`, {
      method: 'PATCH',
      body: JSON.stringify({ roles }),
    });
    applyDashboardPayload(res.dashboard);
    if (!roles.length || res.removed) {
      closeModal('detailModal');
      showToast('Đã bỏ chọn tất cả vai trò và xóa khỏi hoạt động.');
    } else {
      if (!document.getElementById('detailModal').hidden && state.activeDetailEventId === eid) {
        openEventDetailModal(eid);
      }
      showToast('Đã lưu vai trò tham gia!');
    }
  } catch (err) {
    showToast(err.message || 'Không thể lưu vai trò.');
  } finally {
    state.pendingSubEventIds.delete(eid);
    if (state.allEvents.length) renderDiscoverFeed();
  }
}

async function onDetailMarkComplete() {
  const eid = Number(state.activeDetailEventId);
  if (!eid) return;
  await updateSubscriptionLifecycle(eid, 'done');
}

function _getDetailUnfollowedFanpage(ev) {
  const evFpIds = Array.isArray(ev?.fanpage_ids)
    ? ev.fanpage_ids.map(Number).filter((id) => Number.isFinite(id) && id > 0)
    : [];
  if (!evFpIds.length || !Array.isArray(state.fanpages) || !state.fanpages.length) return null;
  const matchingFps = evFpIds
    .map((fid) => state.fanpages.find((f) => Number(f.fanpage_id) === fid))
    .filter(Boolean);
  if (!matchingFps.length) return null;
  return matchingFps.find((fp) => !fp.is_followed) || null;
}

function _syncDetailFollowFanpageBtn(ev) {
  const btn = document.getElementById('detailFollowFanpageBtn');
  if (!btn) return;
  const unfollowedFp = _getDetailUnfollowedFanpage(ev);
  if (!unfollowedFp) {
    btn.hidden = true;
    btn.removeAttribute('data-fanpage-id');
    return;
  }
  btn.hidden = false;
  btn.disabled = false;
  btn.dataset.fanpageId = String(unfollowedFp.fanpage_id);
  btn.title = `Theo dõi fanpage ${unfollowedFp.name || ''}`.trim();
}

async function onDetailFollowFanpage(domEvent) {
  if (domEvent) domEvent.stopPropagation();
  const btn = document.getElementById('detailFollowFanpageBtn');
  const fid = Number(btn?.dataset?.fanpageId || 0);
  if (!fid) return;
  if (btn) btn.disabled = true;
  try {
    await toggleFollowFanpage(fid, domEvent);
    const ev = (state.allEvents || []).find((e) => Number(e.event_id) === Number(state.activeDetailEventId))
      || (state.dashboard?.subscriptions || []).map((s) => s.event).find((e) => Number(e?.event_id) === Number(state.activeDetailEventId));
    if (ev) {
      _syncDetailFollowFanpageBtn(ev);
    } else if (btn) {
      btn.hidden = true;
    }
  } finally {
    if (btn && !btn.hidden) btn.disabled = false;
  }
}

async function _subscribeInterestedFromDetail(ev) {
  const eid = Number(ev?.event_id);
  if (!eid || state.pendingSubEventIds.has(eid)) return;
  if (isClientRegistrationClosed(ev)) return;

  const selectedRoles = Array.from(
    state.detailSelectedRoles instanceof Set && state.detailSelectedRoles.size
      ? state.detailSelectedRoles
      : new Set(['participant'])
  );
  const role = selectedRoles[0] || document.getElementById('detailRoleSelect')?.value || 'participant';
  state.pendingSubEventIds.add(eid);
  const rollback = applyOptimisticSubscription(eid, { status: 'interested', role });
  showToast('Đã đánh dấu quan tâm hoạt động!');

  try {
    const res = await apiJson('/api/client/subscriptions', {
      method: 'POST',
      body: JSON.stringify(_buildSubscriptionPayload(ev, { status: 'interested', role, roles: selectedRoles })),
    });
    applyDashboardPayload(res.dashboard);
  } catch (err) {
    rollback();
    showToast(err.message);
  } finally {
    state.pendingSubEventIds.delete(eid);
    if (!document.getElementById('detailModal').hidden && state.activeDetailEventId === eid) {
      openEventDetailModal(eid);
    }
    if (state.allEvents.length) renderDiscoverFeed();
  }
}

async function onDetailCancelSubscription() {
  const eid = Number(state.activeDetailEventId);
  if (!eid || state.pendingSubEventIds.has(eid)) return;
  const { ev, subEntry } = findEventAndSubscription(eid);
  if (!subEntry) {
    if (ev) await _subscribeInterestedFromDetail(ev);
    return;
  }
  const st = _normalizeSubStatus(subEntry.status || 'interested');
  if (st === 'done') return;
  const msg =
    st === 'registered' || st === 'in_progress'
      ? 'Đã hủy tham gia hoạt động.'
      : 'Đã bỏ quan tâm hoạt động.';
  await removeSubscription(eid, msg);
}

async function onDetailPrimaryAction() {
  const eid = Number(state.activeDetailEventId);
  if (!eid || state.pendingSubEventIds.has(eid)) return;
  const { ev, subEntry } = findEventAndSubscription(eid);
  if (!ev) return;

  const regTrust = getExternalUrlTrust(ev.registration_url);
  const safeRegUrl = regTrust ? regTrust.url : '';
  const isRegClosed = isClientRegistrationClosed(ev);
  if (subEntry) {
    const subNorm = _normalizeSubStatus(subEntry.status || 'interested');
    if (subNorm === 'interested') {
      if (isRegClosed) return;
      if (ev.registration_url && regTrust && !confirmExternalUrlNavigation(regTrust)) return;
      state.pendingSubEventIds.add(eid);
      const proceed = await confirmEventRegistrationConflict(ev);
      state.pendingSubEventIds.delete(eid);
      if (!proceed) return;
      if (safeRegUrl) window.open(safeRegUrl, '_blank', 'noopener,noreferrer');
      await updateSubscriptionLifecycle(eid, 'registered');
      return;
    }
    if (subNorm === 'missed') {
      return;
    }
    closeModal('detailModal');
    openEvidenceModal(eid);
    return;
  }

  if (isRegClosed) return;

  const selectedRoles = Array.from(
    state.detailSelectedRoles instanceof Set && state.detailSelectedRoles.size
      ? state.detailSelectedRoles
      : new Set(['participant'])
  );
  const role = selectedRoles[0] || 'participant';
  if (regTrust && !confirmExternalUrlNavigation(regTrust)) return;
  state.pendingSubEventIds.add(eid);
  const proceed = await confirmEventRegistrationConflict(ev);
  if (!proceed) {
    state.pendingSubEventIds.delete(eid);
    return;
  }
  if (safeRegUrl) {
    window.open(safeRegUrl, '_blank', 'noopener,noreferrer');
  }
  const rollback = applyOptimisticSubscription(eid, { status: 'registered', role });
  showToast(
    ev.registration_url
      ? 'Đã ghi nhận đăng ký tham gia và mở biểu mẫu đăng ký!'
      : 'Đã đăng ký tham gia hoạt động!'
  );

  try {
    const res = await apiJson('/api/client/subscriptions', {
      method: 'POST',
      body: JSON.stringify(_buildSubscriptionPayload(ev, { status: 'registered', role, roles: selectedRoles })),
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
    if (state.allEvents.length) renderDiscoverFeed();
  }
}

async function updateSubscriptionLifecycle(eventId, status, explicitRole = null) {
  const eid = Number(eventId);
  if (state.pendingSubEventIds.has(eid)) return;
  const { subEntry } = findEventAndSubscription(eid);
  const role = explicitRole || subEntry?.role || 'participant';
  const body = {};
  if (status) body.status = status;
  if (explicitRole) body.role = role;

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
    if (state.allEvents.length) renderDiscoverFeed();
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
    invalidateDiscoverCache();
    recState.dirty = true;
    if (wasDone && state.activeTab === 'discover') {
      await loadDiscoverEvents(true);
    } else if (state.activeTab === 'recommend') {
      await loadRecommendMmr({ force: true });
    } else if (state.allEvents.length) {
      applyDiscoverFiltersAndRender(false);
    }
    showToast(customToastMsg || (wasDone ? 'Đã xóa hoạt động khỏi lịch sử cá nhân.' : 'Đã bỏ theo dõi hoạt động và cập nhật lại trọng số.'));
  } catch (err) {
    rollback();
    showToast(err.message);
  } finally {
    state.pendingSubEventIds.delete(eid);
    if (state.allEvents.length) renderDiscoverFeed();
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
            ${f.url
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
  const listBox = document.getElementById('evidenceFileList');
  const files = Array.from(fileList);
  setContainerLoading(listBox, true, 'Đang tải tệp minh chứng...', { compact: true });

  try {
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
  } finally {
    setContainerLoading(listBox, false);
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
  const dialogEl = document.getElementById('settingsModalDialog');
  if (dialogEl) {
    dialogEl.classList.toggle('is-profile-wide', !isEmail && !isFanpage);
  }

  document.getElementById('settingsModalEyebrow').textContent = isEmail || isFanpage
    ? 'ĐÓNG GÓP DỮ LIỆU HOẠT ĐỘNG'
    : 'THIẾT LẬP CÁ NHÂN';
  document.getElementById('settingsModalTitle').textContent = isEmail
    ? 'Chuyển tiếp Email hoạt động'
    : isFanpage
      ? 'Đóng góp Fanpage Facebook'
      : 'Hồ sơ & Sở thích cá nhân';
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
    hydrateProfileSettingsForm(state.dashboard.user);
    loadSettingsLearningSummary();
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
  const modalBody = document.querySelector('#settingsModal .modal-body');
  if (btn) btn.disabled = true;
  const loadLabel = state.settingsMode === 'email'
    ? 'Đang trích xuất & phân loại...'
    : state.settingsMode === 'fanpage'
      ? 'Đang gửi Fanpage...'
      : 'Đang lưu thiết lập...';
  setContainerLoading(modalBody, true, loadLabel, { compact: true });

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
      const hadPendingWeightEdit = Boolean(profileEditState.weightsDirty);
      const profilePayload = collectProfileSettingsPayload();
      const dash = await apiJson('/api/client/profile', {
        method: 'PATCH',
        body: JSON.stringify(profilePayload),
      });
      if (hadPendingWeightEdit) {
        profileEditState.weightsDirty = false;
        profileEditState.weightsEditing = false;
        profileEditState.baseWeightsPct = { ...profileEditState.weightsPct };
      }
      applyDashboardPayload(dash);
      invalidateDiscoverCache();
      closeModal('settingsModal');
      if (state.activeTab === 'discover') {
        await loadDiscoverEvents();
      }
      showToast(
        profileEditState.lastSaveAutoNormalized
          ? 'Đã tự cân bằng trọng số về 100% và lưu hồ sơ.'
          : 'Đã cập nhật hồ sơ & sở thích cá nhân.'
      );
      profileEditState.lastSaveAutoNormalized = false;
    }
  } catch (err) {
    if (msg) msg.textContent = err.message;
    showToast(err.message);
  } finally {
    if (btn) btn.disabled = false;
    setContainerLoading(modalBody, false);
  }
}

function setEmailSyncButtonsDisabled(provider, disabled) {
  document.querySelectorAll(`[data-sync-btn="${provider}"]`).forEach((btn) => {
    btn.disabled = disabled;
    btn.classList.toggle('is-spinning', Boolean(disabled));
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
    } catch (_) { }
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
      .catch(() => { });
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
    } catch (_) { }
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
  } catch (_) { }
  window.location.href = '/login';
}

/* --------------------------------------------------------------------------
   Bootstrap
   -------------------------------------------------------------------------- */

async function bootstrapClientApp() {
  const initialTab = _resolveClientTabFromPath();
  _applyActiveTabUi(initialTab);
  _renderSemesterTimelineBanner();
  initDashboardPhysicsRaccoon();
  wireEvidenceDropzone();

  // 1) Paint instantly from the tab-session cache (if any) ...
  const cachedDash = cacheRead(CACHE_DASH_KEY);
  const cachedDiscover = cacheRead(CACHE_DISCOVER_KEY);
  const cachedFanpages = cacheRead(CACHE_FANPAGES_KEY);
  if (cachedDash && cachedDash.data) applyDashboardPayload(cachedDash.data, true);
  if (cachedFanpages && Array.isArray(cachedFanpages.data) && cachedFanpages.data.length) {
    state.fanpages = cachedFanpages.data;
    state.fanpagesLoadedAt = cachedFanpages.at || 0;
    state.fanpagesSignature = _fanpagesSignature(cachedFanpages.data);
    renderDiscoverFanpageFilter();
  }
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
    const hasParentEventField = Boolean(
      cachedDash?.data?.upcoming_3days?.days?.every((d) =>
        (d.events || []).every((e) => Object.prototype.hasOwnProperty.call(e, 'parent_event_id'))
      )
    );
    const dashFresh =
      cachedDash &&
      Boolean(cachedDash.data?.upcoming_3days) &&
      hasParentEventField &&
      Boolean(cachedDash.data?.pet_state) &&
      Date.now() - (cachedDash.at || 0) < DASH_FRESH_MS;
    const dashTask = !dashFresh
      ? (() => {
          if (!cachedDash) {
            setContainerLoading('tab-overview', true, 'Đang tải tổng quan...');
            if (initialTab === 'history') {
              setContainerLoading('historyAccordionStack', true, 'Đang tải lịch sử...');
            }
          }
          return apiJson('/api/client/dashboard', { method: 'GET' })
            .then((dash) => {
              applyDashboardPayload(dash);
            })
            .finally(() => {
              setContainerLoading('tab-overview', false);
              if (initialTab === 'history') {
                setContainerLoading('historyAccordionStack', false);
              }
            });
        })()
      : Promise.resolve();

    let tabTask = Promise.resolve();
    const isDiscoverInitial =
      initialTab === 'discover' ||
      initialTab === 'following' ||
      initialTab === 'interested' ||
      initialTab === 'registered';
    if (isDiscoverInitial) {
      tabTask = ensureDiscoverLoaded().then(() => applyDiscoverFiltersAndRender(true));
    } else if (initialTab === 'hidden') {
      tabTask = ensureHiddenEventsLoaded();
    } else if (initialTab === 'recommend') {
      tabTask = ensureRecommendMmrLoaded();
    } else if (initialTab === 'timetable' || initialTab === 'plan') {
      tabTask = ensurePlannerLoaded();
    } else if (initialTab === 'summary') {
      tabTask = ensureSummaryLoaded();
    }

    await Promise.all([dashTask, tabTask]);
    refreshGoogleCalendarConnectionStatus();
    maybeOpenFirstLoginOnboarding();
    maybeStartFirstTimeTour();

    // Warm Feeds & Recommendation caches in the background so switching tabs is instant
    if (!isDiscoverInitial) {
      ensureDiscoverLoaded().catch(() => {});
    }
    if (initialTab !== 'recommend') {
      ensureRecommendMmrLoaded().catch(() => {});
    }
  } catch (err) {
    showToast(err.message || 'Không thể tải dữ liệu bảng điều khiển.');
  }
}

window.addEventListener('DOMContentLoaded', bootstrapClientApp);

/* --------------------------------------------------------------------------
   Tab 4: ĐỀ XUẤT (`Gợi ý cho bạn` MMR + `Kế hoạch tuần` Planner)
   -------------------------------------------------------------------------- */

function _parseRecNumericId(rawId) {
  const num = Number(String(rawId || '').replace(/^db_/, ''));
  return Number.isFinite(num) && num > 0 ? num : null;
}

function _normalizeMmrItemToEvent(item) {
  const eid = _parseRecNumericId(item?.event_id);
  if (!eid) return null;
  const ce = item?.credit_estimate || {};
  const comps = item?.components || {};
  const onlineMode = String(item?.online_mode || '').toLowerCase();
  const catMatch = String(item?.parent_group_id || '').match(/\d+/);
  const category = catMatch ? Number(catMatch[0]) : null;
  const effPts = Number(ce.marginal_effective_points ?? ce.expected_points ?? 0);
  const closeRaw = item.reg_end_datetime || item.end_datetime || item.start_datetime;
  const closeDate = closeRaw ? parseIsoDate(closeRaw) : null;
  const isOpen = closeDate ? closeDate.getTime() >= Date.now() : true;
  return {
    event_id: eid,
    title: item.title || 'Hoạt động',
    description: item.description || '',
    organizer: item.organizer || 'Nhà trường / Đoàn - Hội',
    event_start_datetime: item.start_datetime || null,
    event_end_datetime: item.end_datetime || null,
    reg_end_datetime: item.reg_end_datetime || null,
    online_mode: onlineMode || null,
    is_online: onlineMode === 'online',
    format: onlineMode ? [onlineMode] : [],
    location: item.location || '',
    fee: item.fee_raw || (Number(item.fee_vnd || 0) > 0 ? `${Number(item.fee_vnd).toLocaleString('vi-VN')}đ` : ''),
    fee_vnd: Number(item.fee_vnd || 0),
    registration_url: item.registration_url || null,
    post_url: item.source_url || null,
    category,
    min_credit: effPts,
    is_open: isOpen,
    gain: comps.gain ?? null,
    fit: comps.fit ?? null,
    interested: comps.interest ?? null,
    urgency: comps.urgency ?? null,
    explanation: item?.explanation || null,
    selection_trace: item?.selection_trace || null,
    matched_profile_tags: Array.isArray(item?.matched_profile_tags)
      ? item.matched_profile_tags
      : (item?.score_trace?.evidence?.interest?.matched_chips || []),
  };
}

function _buildSchedulePayloadExtra() {
  const icsText = localStorage.getItem(LOCAL_ICS_KEY) || '';
  return icsText.trim() ? { schedule: { ics_text: icsText } } : {};
}

function _normalizePlannerItemToEvent(item) {
  const eid = _parseRecNumericId(item?.event_id);
  if (!eid) return null;
  const catMatch = String(item?.parent_group_id || '').match(/\d+/);
  const category = catMatch ? Number(catMatch[0]) : null;
  const effPts = Number(item?.marginal_effective_points ?? item?.expected_points ?? 0);
  const onlineMode = item?.online_mode || null;
  return {
    event_id: eid,
    title: item?.title || 'Hoạt động',
    description: item?.description || '',
    organizer: item?.organizer || 'Nhà trường / Đoàn - Hội',
    event_start_datetime: item?.start_datetime || null,
    event_end_datetime: item?.end_datetime || null,
    reg_end_datetime: item?.reg_end_datetime || null,
    online_mode: onlineMode,
    is_online: onlineMode === 'online',
    format: onlineMode ? [onlineMode] : [],
    location: item?.location || '',
    fee: item?.fee_unknown ? 'Đang cập nhật' : Number(item?.fee_vnd || 0) > 0 ? `${Number(item.fee_vnd).toLocaleString('vi-VN')}đ` : 'Miễn phí',
    fee_vnd: Number(item?.fee_vnd || 0),
    category,
    min_credit: effPts,
    is_open: true,
    gain: item?.gain ?? null,
    fit: item?.fit ?? null,
    interested: item?.interest ?? item?.interested ?? null,
    urgency: item?.urgency ?? null,
    _isFullClientEvent: false,
  };
}

async function openRecommendEventDetail(eventId) {
  const eid = _parseRecNumericId(eventId);
  if (!eid) return;
  const existing = findEventAndSubscription(eid);
  const hasFull = Boolean(
    existing.ev &&
      (existing.ev._isFullClientEvent ||
        state.allEvents.some((e) => Number(e.event_id) === eid) ||
        (state.hiddenEvents || []).some((e) => Number(e.event_id) === eid))
  );
  if (!hasFull) {
    if (existing.ev) {
      openEventDetailModal(eid);
    }
    const detailPane = document.querySelector('#detailModal .modal-detail-pane');
    const recListEl = document.getElementById('recMmrList');
    if (existing.ev && detailPane) {
      setContainerLoading(detailPane, true, 'Đang tải chi tiết...');
    } else if (recListEl) {
      setContainerLoading(recListEl, true, 'Đang tải chi tiết...');
    }
    try {
      const res = await apiJson(`/api/client/events/${eid}`, { method: 'GET' });
      if (res?.event) {
        const prev = existing.ev || recState.eventIndex.get(eid) || null;
        recState.eventIndex.set(eid, {
          ...res.event,
          gain: res.event.gain ?? prev?.gain ?? null,
          fit: res.event.fit ?? prev?.fit ?? null,
          interested: res.event.interested ?? prev?.interested ?? null,
          urgency: res.event.urgency ?? prev?.urgency ?? null,
          explanation: res.event.explanation ?? prev?.explanation ?? null,
          selection_trace: res.event.selection_trace ?? prev?.selection_trace ?? null,
          matched_profile_tags: res.event.matched_profile_tags ?? prev?.matched_profile_tags ?? [],
          _isFullClientEvent: true,
        });
      }
    } catch (_) {
      if (!existing.ev) {
        try {
          await ensureDiscoverLoaded();
        } catch (__) {}
      }
    } finally {
      setContainerLoading(detailPane, false);
      if (!existing.ev) setContainerLoading(recListEl, false);
    }
  }
  openEventDetailModal(eid);
}

/* --- Sub-tab 4A: Gợi ý cho bạn (MMR) --- */

async function ensureRecommendMmrLoaded(force = false) {
  const age = Date.now() - recState.loadedAt;
  if (!force && !recState.dirty && recState.loadedAt > 0 && age < DISCOVER_FRESH_MS) {
    renderRecommendMmr();
    return;
  }
  await loadRecommendMmr({ force: true });
}

function _setRecommendMmrLoadingUi(isLoading) {
  const btn = document.getElementById('recMmrApplyBtn');
  if (btn) {
    btn.classList.toggle('is-loading', isLoading);
    btn.disabled = Boolean(isLoading);
    btn.setAttribute('aria-busy', isLoading ? 'true' : 'false');
    btn.title = isLoading ? 'Đang tải lại gợi ý...' : 'Cập nhật / tải lại gợi ý';
  }
  const listEl = document.getElementById('recMmrList');
  if (listEl) {
    setContainerLoading(listEl, isLoading, 'Đang tải gợi ý phù hợp...');
  }
}

async function loadRecommendMmr({ force = false, topN = null } = {}) {
  if (recState.loading && !force) return recState.loading;
  const reqSeq = ++recState.requestSeq;
  const container = document.getElementById('recMmrList');
  if (container && !recState.payload) {
    container.innerHTML = '';
  }
  _setRecommendMmrLoadingUi(true);

  const mmrCfg = { enabled: true };
  const targetN = topN !== null ? topN : recState.requestedTopN;
  if (targetN !== null && Number.isFinite(Number(targetN)) && Number(targetN) >= 1) {
    mmrCfg.top_n = Math.floor(Number(targetN));
  }

  const payload = {
    mmr: mmrCfg,
    ..._buildSchedulePayloadExtra(),
  };

  const promise = (async () => {
    try {
      const res = await apiJson('/api/client/recommend', {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      if (reqSeq !== recState.requestSeq) return;
      recState.payload = res;
      recState.loadedAt = Date.now();
      recState.dirty = false;
      recState.eligibleCount = Number(res?.pipeline_summary?.eligible_after_p5 ?? 0);
      const selected = Array.isArray(res?.selected_events) ? res.selected_events : [];
      recState.appliedTopN = selected.length;
      selected.forEach((item) => {
        const norm = _normalizeMmrItemToEvent(item);
        if (norm) recState.eventIndex.set(norm.event_id, norm);
      });
      renderRecommendMmr();
    } catch (err) {
      if (reqSeq !== recState.requestSeq) return;
      if (container) {
        container.innerHTML = `<div class="card empty-box" style="color:var(--danger);">Không thể tải gợi ý: ${escapeHtml(err.message || 'Lỗi không xác định')}</div>`;
      }
    } finally {
      if (reqSeq === recState.requestSeq) {
        recState.loading = null;
        _setRecommendMmrLoadingUi(false);
      }
    }
  })();

  recState.loading = promise;
  return promise;
}

function applyRecommendTopN() {
  const input = document.getElementById('recMmrTopNInput');
  if (!input) return;
  const parsed = parseInt(input.value, 10);
  if (Number(recState.eligibleCount || 0) === 0 && (!Number.isFinite(parsed) || parsed <= 0)) {
    recState.requestedTopN = null;
    loadRecommendMmr({ force: true, topN: null });
    return;
  }
  const maxEligible = Math.max(1, Number(recState.eligibleCount || 0));
  let clamped = Number.isFinite(parsed) && parsed >= 1 ? parsed : 1;
  if (recState.eligibleCount > 0 && clamped > maxEligible) clamped = maxEligible;
  input.value = String(clamped);
  recState.requestedTopN = clamped;
  loadRecommendMmr({ force: true, topN: clamped });
}

function toggleRecommendBanner() {
  recState.bannerOpen = !recState.bannerOpen;
  renderRecommendBanner();
}

function renderRecommendBanner() {
  const btn = document.getElementById('recBannerToggleBtn');
  const drawer = document.getElementById('recBannerDrawer');
  if (btn) btn.setAttribute('aria-expanded', recState.bannerOpen ? 'true' : 'false');
  if (!drawer) return;
  if (!recState.bannerOpen) {
    drawer.hidden = true;
    return;
  }
  const banner = recState.payload?.explanation?.banner || null;
  const bannerText = banner?.text ||
    'Danh sách được chọn theo hồ sơ sở thích đã lưu và tương tác gần đây của bạn.';
  const calStatus = recState.payload?.demo_module4_state?.calendar_status;
  const calText = calStatus === 'connected' || calStatus === 'google_connected'
    ? 'Đã đồng bộ Google Calendar'
    : 'Chưa nối Google Calendar';
  const resetBtnHtml = banner?.show_reset_button
    ? `<button type="button" class="link-btn" onclick="resetRecommendBannerWeights()">Về lại ưu tiên ban đầu</button>`
    : '';
  drawer.innerHTML = `
    <span>${escapeHtml(bannerText)}</span>
    <span class="rec-banner-meta">
      <span>${escapeHtml(calText)}</span>
      ${resetBtnHtml}
      <button type="button" class="link-btn" onclick="openSettingsModal('profile')">Hồ sơ</button>
    </span>
  `;
  drawer.hidden = false;
}

async function resetRecommendBannerWeights() {
  try {
    await apiJson('/api/client/profile/reset', { method: 'POST', body: '{}' });
    invalidateDiscoverCache();
    showToast('Đã đặt lại mức ưu tiên về thiết lập ban đầu.');
    await loadRecommendMmr({ force: true });
  } catch (err) {
    showToast(err.message || 'Không thể đặt lại ưu tiên.');
  }
}

function toggleRecommendDismissBar(domEvent, eventId) {
  if (domEvent) domEvent.stopPropagation();
  const eid = Number(eventId);
  recState.openDismissId = recState.openDismissId === eid ? null : eid;
  renderRecommendMmr();
}

async function dismissRecommendEvent(domEvent, eventId, reason) {
  if (domEvent) domEvent.stopPropagation();
  const eid = Number(eventId);
  const ev = recState.eventIndex.get(eid) || findEventAndSubscription(eid).ev;
  try {
    await apiJson('/api/client/behavior', {
      method: 'POST',
      body: JSON.stringify({
        event_id: `db_${eid}`,
        action: 'dismiss',
        dismiss_reason: reason || null,
        score_components: _extractScoreComponentsForBehavior(ev),
        event_title: ev?.title || null,
        dedup: true,
      }),
    });
    recState.openDismissId = null;
    state.hiddenLoaded = false;
    if (state.dashboard) {
      const prev = Array.isArray(state.dashboard.hidden_event_ids) ? state.dashboard.hidden_event_ids : [];
      if (!prev.some((id) => Number(id) === eid)) {
        state.dashboard.hidden_event_ids = [...prev, eid];
      }
    }
    updateHiddenNavBadge();
    invalidateDiscoverCache();
    showToast('Đã ẩn hoạt động và cập nhật gợi ý.');
    await loadRecommendMmr({ force: true });
  } catch (err) {
    showToast(err.message || 'Không thể ghi nhận phản hồi.');
  }
}

function _formatExplainShortTag(code, facts = {}) {
  const rawCode = String(code || '');
  const f = facts || {};
  if (rawCode === 'SEL_MANDATORY') {
    return `Bắt buộc (-${f.penalty_pts ?? 0}đ nếu vắng)`;
  }
  if (rawCode === 'SEL_EXPLORATION.UNSEEN_GROUP') {
    return `Khám phá · Nhóm ${f.group_id || 'mới'}`;
  }
  if (rawCode === 'SEL_EXPLORATION.NOVEL_TOPIC') {
    return 'Khám phá · Chủ đề mới';
  }

  // Strip MATCH_PRIORITY. or STRENGTH. prefix for uniform handling
  const norm = rawCode.replace(/^(?:MATCH_PRIORITY|STRENGTH)\./, '');
  const map = {
    'GAIN.FILL_SHORTFALL': `Bù thiếu ${f.group_id || 'ĐRL'} (+${f.points ?? 0}đ)`,
    'GAIN.POINTS': `+${f.points ?? 0} ĐRL (${f.group_id || 'ĐRL'})`,
    'INTEREST.MATCH_CHIP': `Hợp gu: ${f.chip_label || 'chủ đề'}`,
    'INTEREST.MATCH_SIMILAR_EVENT': `Gần HĐ đã ${f.similar_action || 'lưu'}`,
    'INTEREST.MATCH_LEARNED': 'Hợp thói quen gần đây',
    'INTEREST.MATCH_TEXT': 'Khớp mô tả sở thích',
    'INTEREST.MATCH_PROFILE': 'Hợp hồ sơ sở thích',
    'FIT.ONLINE': 'Trực tuyến',
    'FIT.NEARBY': `Gần (~${f.travel ?? 0}p)`,
    'FIT.FREE_TIME': 'Đúng giờ rảnh',
    'FIT.CONVENIENT': 'Không trùng lịch',
    'URGENCY.VERY_SOON': `Sắp hết hạn (${f.days ?? 0} ngày)`,
    'URGENCY.UPCOMING': `Còn ${f.days ?? 0} ngày ĐK`,
    'TRADEOFF.GAIN.LOW_POINTS': `Đổi lại: +${f.points ?? 0}đ`,
    'TRADEOFF.INTEREST.OFF_TOPIC': 'Đổi lại: khác gu ưu tiên',
    'TRADEOFF.FIT.EXAM_WEEK': 'Đổi lại: trúng tuần thi',
    'TRADEOFF.FIT.LONG_TRAVEL': `Đổi lại: đi xa (~${f.travel ?? 0}p)`,
    'TRADEOFF.FIT.TIGHT_SLACK': `Đổi lại: sát giờ (${f.slack ?? 0}p)`,
    'TRADEOFF.FIT.OUTSIDE_PREF': 'Đổi lại: ngoài giờ rảnh',
    'TRADEOFF.FIT.GENERAL': 'Đổi lại: lịch chưa tối ưu',
    'TRADEOFF.URGENCY.FAR_DEADLINE': 'Đổi lại: hạn còn xa',
    WARN_MANDATORY_PENALTY: `Trừ ${f.penalty_pts ?? 0}đ nếu vắng`,
    WARN_DEADLINE_SOON: `Sát hạn (${f.days ?? 0} ngày)`,
    WARN_GROUP_CAP_REACHED: `Nhóm ${f.group_id || 'ĐRL'} chạm trần`,
    WARN_GROUP_CAP_NEAR: `Nhóm ${f.group_id || 'ĐRL'} sắp trần`,
    WARN_EXAM_WEEK: 'Trong tuần thi',
    WARN_POINTS_ESTIMATED: 'Điểm ước tính',
    WARN_TIGHT_SLACK: `Sát giờ học (${f.slack ?? 0}p)`,
    WARN_LONG_TRAVEL: `Đi xa (~${f.travel ?? 0}p)`,
    WARN_MISSING_DEADLINE: 'Chưa rõ hạn ĐK',
  };
  return map[norm] || '';
}

function _buildExplainDetailContentHtml(exp) {
  if (!exp) {
    return '<div class="rec-explain-primary">Phù hợp với hồ sơ ĐRL và lịch trình hiện tại của bạn.</div>';
  }
  const primaryCode = String(exp.primary?.code || '');
  const primaryText = exp.primary?.text || exp.summary_text || '';
  const secondary = Array.isArray(exp.secondary) ? exp.secondary.filter((s) => s?.text) : [];
  const tradeoffText = exp.tradeoff?.text || '';
  const warnings = Array.isArray(exp.warnings) ? exp.warnings.filter((w) => w?.text) : [];

  const primaryCls = primaryCode === 'SEL_MANDATORY'
    ? 'rec-explain-primary is-mandatory'
    : primaryCode.startsWith('SEL_EXPLORATION')
      ? 'rec-explain-primary is-exploration'
      : 'rec-explain-primary';

  const secondaryHtml = secondary.length
    ? `
      <div class="rec-explain-sec-row">
        <span class="rec-explain-sec-label">Cộng thêm:</span>
        ${secondary.map((s) => `<span class="rec-explain-sec-chip">${escapeHtml(s.text)}</span>`).join('')}
      </div>
    `
    : '';

  const tradeoffHtml = tradeoffText
    ? `<div class="rec-explain-tradeoff">${escapeHtml(tradeoffText)}</div>`
    : '';

  const warningsHtml = warnings.length
    ? `
      <div class="rec-explain-warn-row">
        ${warnings.map((w) => `<span class="rec-explain-warn-chip is-${escapeHtml(w.severity || 'low')}">${escapeHtml(w.text)}</span>`).join('')}
      </div>
    `
    : '';

  return `
    ${primaryText ? `<div class="${primaryCls}">${escapeHtml(primaryText)}</div>` : ''}
    ${secondaryHtml}
    ${tradeoffHtml}
    ${warningsHtml}
  `;
}

function _buildMmrReasonStripHtml(item) {
  const exp = item?.explanation || null;
  if (!exp || !exp.primary) {
    return `
      <div class="rec-reason-wrap" tabindex="0">
        <div class="rec-reason-tags">
          <span class="rec-reason-tag is-primary">✦ Phù hợp hồ sơ</span>
        </div>
        <div class="rec-reason-popover" role="tooltip" onclick="event.stopPropagation()">
          <div class="rec-explain-primary">Phù hợp với hồ sơ ĐRL và lịch trình hiện tại của bạn.</div>
        </div>
      </div>
    `;
  }

  const pCode = String(exp.primary.code || '');
  const pLabel = _formatExplainShortTag(pCode, exp.primary.facts) || 'Lý do chính';
  let primaryCls = 'rec-reason-tag is-primary';
  if (pCode === 'SEL_MANDATORY') primaryCls += ' is-mandatory';
  else if (pCode.startsWith('SEL_EXPLORATION')) primaryCls += ' is-exploration';

  const tags = [`<span class="${primaryCls}">✦ ${escapeHtml(pLabel)}</span>`];
  const seen = new Set([pLabel]);

  const secondary = Array.isArray(exp.secondary) ? exp.secondary : [];
  for (const s of secondary.slice(0, 2)) {
    const sLabel = _formatExplainShortTag(s?.code, s?.facts);
    if (sLabel && !seen.has(sLabel)) {
      seen.add(sLabel);
      tags.push(`<span class="rec-reason-tag is-secondary">${escapeHtml(sLabel)}</span>`);
    }
  }

  const warnings = Array.isArray(exp.warnings) ? exp.warnings : [];
  if (warnings.length > 0) {
    const topWarn = warnings[0];
    const sev = String(topWarn?.severity || 'low');
    const wLabel = _formatExplainShortTag(topWarn?.code, topWarn?.facts) || 'Lưu ý';
    const extraCount = warnings.length > 1 ? ` (+${warnings.length - 1})` : '';
    tags.push(`<span class="rec-reason-tag is-warn-${escapeHtml(sev)}">⚠ ${escapeHtml(wLabel)}${extraCount}</span>`);
  } else if (exp.tradeoff?.code) {
    const tdLabel = _formatExplainShortTag(exp.tradeoff.code, exp.tradeoff.facts);
    if (tdLabel) {
      tags.push(`<span class="rec-reason-tag is-tradeoff">${escapeHtml(tdLabel)}</span>`);
    }
  }

  return `
    <div class="rec-reason-wrap" tabindex="0">
      <div class="rec-reason-tags">
        ${tags.join('')}
        <span class="rec-reason-hint" aria-hidden="true" title="Di chuột để xem giải thích, hoặc bấm thẻ để xem chi tiết">ⓘ</span>
      </div>
      <div class="rec-reason-popover" role="tooltip" onclick="event.stopPropagation()">
        ${_buildExplainDetailContentHtml(exp)}
        <div class="rec-reason-popover-foot">Nhấn vào thẻ để xem chi tiết đầy đủ</div>
      </div>
    </div>
  `;
}

function _renderMmrCard(item) {
  const eid = _parseRecNumericId(item?.event_id);
  if (!eid) return '';
  const ev = _normalizeMmrItemToEvent(item);
  const subEntry = (state.dashboard?.subscriptions || []).find((s) => Number(s.event_id) === eid) || null;
  const subStatus = subEntry?.status ? _normalizeSubStatus(subEntry.status) : '';
  const isRegistered = ['registered', 'in_progress', 'done'].includes(subStatus);
  const isInterested = subStatus === 'interested';
  const isPending = state.pendingSubEventIds.has(eid);

  const ce = item.credit_estimate || {};
  const pts = Number(ce.marginal_effective_points ?? ce.expected_points ?? 0);
  const catText = ev.category ? `Mục ${ev.category}` : 'ĐRL';
  const ptsBadge = pts > 0 ? `+${pts} ĐRL · ${catText}` : `Ghi nhận · ${catText}`;

  const slotType = item.selection_trace?.slot_type || '';
  let slotPill = '';
  if (item.is_mandatory || slotType === 'mandatory') {
    slotPill = '<span class="rec-slot-pill is-mandatory">Bắt buộc</span>';
  } else if (slotType === 'exploration') {
    slotPill = '<span class="rec-slot-pill is-exploration">Khám phá mới</span>';
  }

  const timeStr = formatEventDateTimeShort(ev.event_start_datetime, ev.event_end_datetime);
  const locStr = ev.location || (ev.is_online ? 'Trực tuyến (Online)' : 'Đang cập nhật');
  const feeStr = ev.fee_vnd > 0 ? `${ev.fee_vnd.toLocaleString('vi-VN')}đ` : '';
  const deadlineStr = ev.reg_end_datetime ? `Hạn ĐK: ${formatDeadlineLabel(ev.reg_end_datetime, ev.is_open)}` : '';
  const metaParts = [timeStr, locStr, feeStr, deadlineStr].filter(Boolean);

  const regTrust = getExternalUrlTrust(ev.registration_url);
  let regHtml = '';
  if (regTrust && !isRegistered) {
    regHtml = regTrust.tier === 'trusted'
      ? `<a class="event-ext-link" href="${escapeHtml(regTrust.url)}" title="${escapeHtml(regTrust.trustedText)}" target="_blank" rel="noopener noreferrer" onclick="onClickRegisterLink(event, ${eid})">Đăng ký ↗</a>`
      : `<a class="event-ext-link external-warn" href="${escapeHtml(regTrust.url)}" title="${escapeHtml(regTrust.warningText)}" target="_blank" rel="noopener noreferrer" onclick="onClickRegisterLink(event, ${eid})">⚠ Đăng ký ↗</a>`;
  }

  const actionLabel = ev.registration_url ? 'Quan tâm' : 'Đăng ký';
  let subBtnHtml;
  if (isRegistered) {
    subBtnHtml = '<button type="button" class="event-sub-btn registered" disabled aria-disabled="true" onclick="event.stopPropagation()">Đã đăng ký</button>';
  } else if (isInterested) {
    subBtnHtml = `<button type="button" class="event-sub-btn" ${isPending ? 'disabled' : ''} onclick="unfollowEventFromCard(event, ${eid})">Bỏ quan tâm</button>`;
  } else {
    subBtnHtml = `<button type="button" class="event-sub-btn" ${isPending ? 'disabled' : ''} onclick="quickSubscribeEvent(event, ${eid})">${actionLabel}</button>`;
  }

  const dismissOpen = recState.openDismissId === eid;
  const matchedTags = Array.isArray(item?.matched_profile_tags)
    ? item.matched_profile_tags
    : (item?.score_trace?.evidence?.interest?.matched_chips || []);
  const matchedTagsHtml = matchedTags.length
    ? `
      <div class="rec-profile-match-tags" title="Tag trong hồ sơ của bạn phù hợp với hoạt động này">
        ${matchedTags.slice(0, 3).map((t) => `<span class="rec-profile-match-pill ${t.kind === 'format' ? 'is-format' : 'is-topic'}">✓ ${escapeHtml(t.label)}</span>`).join('')}
        ${matchedTags.length > 3 ? `<span class="rec-profile-match-pill is-more">+${matchedTags.length - 3}</span>` : ''}
      </div>
    `
    : '';

  return `
    <article class="rec-card" onclick="openRecommendEventDetail(${eid})">
      <div class="rec-card-top">
        <div class="rec-card-org-wrap">
          <span class="rec-card-org">${escapeHtml(ev.organizer)}</span>
          ${slotPill}
        </div>
        <div class="rec-card-top-right">
          <span class="event-points-label">${escapeHtml(ptsBadge)}</span>
          ${matchedTagsHtml}
        </div>
      </div>

      <h3 class="rec-card-title">${escapeHtml(ev.title)}</h3>
      <div class="rec-card-meta">${metaParts.map((p) => escapeHtml(p)).join(' · ')}</div>

      ${_buildMmrReasonStripHtml(item)}

      <div class="rec-card-footer">
        <div class="rec-card-footer-left">
          ${regHtml || '<span class="rec-card-detail-hint">Nhấn thẻ để xem chi tiết</span>'}
        </div>
        <div class="rec-card-footer-right">
          <button type="button" class="rec-dismiss-btn" onclick="toggleRecommendDismissBar(event, ${eid})">Ẩn</button>
          ${subBtnHtml}
        </div>
      </div>

      <div class="rec-dismiss-bar" ${dismissOpen ? '' : 'hidden'} onclick="event.stopPropagation()">
        <span class="rec-dismiss-prompt">Lý do ẩn:</span>
        <button type="button" class="rec-dismiss-chip" onclick="dismissRecommendEvent(event, ${eid}, 'inconvenient_time')">Trùng lịch</button>
        <button type="button" class="rec-dismiss-chip" onclick="dismissRecommendEvent(event, ${eid}, 'not_interested')">Không hứng thú</button>
        <button type="button" class="rec-dismiss-chip" onclick="dismissRecommendEvent(event, ${eid}, 'too_far')">Quá xa</button>
        <button type="button" class="rec-dismiss-chip" onclick="dismissRecommendEvent(event, ${eid}, 'low_points')">Ít điểm</button>
      </div>
    </article>
  `;
}

function renderRecommendMmr() {
  const container = document.getElementById('recMmrList');
  const countInput = document.getElementById('recMmrTopNInput');
  const totalEl = document.getElementById('recMmrEligibleTotal');
  if (!container) return;

  const eligible = Number(recState.eligibleCount || 0);
  const selected = Array.isArray(recState.payload?.selected_events) ? recState.payload.selected_events : [];

  if (countInput) {
    countInput.max = String(Math.max(1, eligible));
    countInput.disabled = eligible === 0;
    countInput.value = eligible === 0 ? '0' : String(selected.length || recState.requestedTopN || 5);
  }
  if (totalEl) {
    totalEl.textContent = `/ ${eligible} hoạt động hợp lệ`;
  }

  renderRecommendBanner();

  if (!recState.payload) return;

  if (!selected.length) {
    const topReasons = recState.payload?.why_not_summary?.top_reasons || [];
    const reasonsHtml = topReasons.length
      ? `<ul class="rec-whynot-list">${topReasons
          .map((r) => `<li><strong>${escapeHtml(r.label || r.code)}</strong> (${Number(r.count || 0)}): ${escapeHtml(r.suggestion || '')}</li>`)
          .join('')}</ul>`
      : '';
    container.innerHTML = `
      <div class="card empty-box">
        <div>Hiện chưa có hoạt động nào phù hợp để đề xuất.</div>
        ${reasonsHtml}
        <button type="button" class="btn btn-outline btn-sm" style="margin-top:14px;" onclick="switchTab('discover')">
          Xem tất cả tại Khám phá
        </button>
      </div>
    `;
    return;
  }

  container.innerHTML = selected.map(_renderMmrCard).join('');
}

/* --- Sub-tab 4B: Kế hoạch tuần (Planner) --- */

function _getMondayYmd(ymd) {
  const dt = _parseYmd(ymd || _toYmdLocal(new Date()));
  const diff = dt.getDay() === 0 ? -6 : 1 - dt.getDay();
  dt.setDate(dt.getDate() + diff);
  return _toYmdLocal(dt);
}

function _getMonthGridInfo(ymd) {
  const dt = _parseYmd(ymd || _toYmdLocal(new Date()));
  const year = dt.getFullYear();
  const monthIndex = dt.getMonth();
  const firstOfMonth = new Date(year, monthIndex, 1);
  const lastOfMonth = new Date(year, monthIndex + 1, 0);
  const startDiff = firstOfMonth.getDay() === 0 ? -6 : 1 - firstOfMonth.getDay();
  const gridStartDt = new Date(year, monthIndex, 1 + startDiff);
  const endDiff = lastOfMonth.getDay() === 0 ? 0 : 7 - lastOfMonth.getDay();
  const gridEndDt = new Date(year, monthIndex + 1, endDiff);
  const days = [];
  const cur = new Date(gridStartDt);
  while (cur <= gridEndDt) {
    days.push(_toYmdLocal(cur));
    cur.setDate(cur.getDate() + 1);
  }
  return {
    year,
    monthIndex,
    gridStart: _toYmdLocal(gridStartDt),
    gridEnd: _toYmdLocal(gridEndDt),
    days,
  };
}

function _formatCalendarHeaderTitle(viewMode, anchorYmd) {
  const dt = _parseYmd(anchorYmd || _toYmdLocal(new Date()));
  const d = dt.getDate();
  const m = dt.getMonth() + 1;
  const y = dt.getFullYear();
  if (viewMode === 'day') {
    return `${d} tháng ${m}, ${y}`;
  }
  if (viewMode === 'month') {
    return `Tháng ${m}, ${y}`;
  }
  const mon = _parseYmd(_getMondayYmd(anchorYmd));
  const sun = new Date(mon);
  sun.setDate(mon.getDate() + 6);
  const m1 = mon.getMonth() + 1;
  const y1 = mon.getFullYear();
  const m2 = sun.getMonth() + 1;
  const y2 = sun.getFullYear();
  if (y1 === y2 && m1 === m2) return `Tháng ${m1}, ${y1}`;
  if (y1 === y2) return `Tháng ${m1} – Tháng ${m2}, ${y1}`;
  return `Tháng ${m1}, ${y1} – Tháng ${m2}, ${y2}`;
}

function _updateCalendarToolbarTitle() {
  const anchor = recState.calAnchorDate || _toYmdLocal(new Date());
  const viewMode = recState.calViewMode || 'week';
  const titleEl = document.getElementById('calRangeTitle');
  if (titleEl) titleEl.textContent = _formatCalendarHeaderTitle(viewMode, anchor);
  const jumpEl = document.getElementById('calJumpDateInput');
  if (jumpEl) jumpEl.value = anchor;
  const selEl = document.getElementById('calViewModeSelect');
  if (selEl && selEl.value !== viewMode) selEl.value = viewMode;
}

function ensurePlanInit() {
  if (!recState.calAnchorDate) {
    recState.calAnchorDate = _toYmdLocal(new Date());
  }
  const input = document.getElementById('planWeekStart');
  if (input && !input.value) {
    input.value = _getMondayYmd(recState.calAnchorDate);
  }
  _updateCalendarToolbarTitle();
}

async function ensurePlannerLoaded(force = false) {
  ensurePlanInit();
  const currentWeek = _getMondayYmd(recState.calAnchorDate);
  const planWeek = recState.plannerPayload?.planner_result?.week_start || '';
  if (!force && !recState.dirty && recState.plannerPayload && planWeek && currentWeek === planWeek && recState.calViewMode !== 'month') {
    renderWeeklyPlan(recState.plannerPayload);
    return;
  }
  await previewPlannerWeek();
}

function _waitNextPaint() {
  return new Promise((resolve) => {
    if (typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(() => setTimeout(resolve, 0));
    } else {
      setTimeout(resolve, 0);
    }
  });
}

async function _renderWeeklyPlanWithFeedback(payload, label = 'Đang chuyển chế độ lịch...') {
  const container = document.getElementById('planContent');
  if (!container || !payload) return;
  const viewSelect = document.getElementById('calViewModeSelect');
  if (viewSelect) viewSelect.disabled = true;
  setContainerLoading(container, true, label);
  try {
    await _waitNextPaint();
    await new Promise((r) => setTimeout(r, 140));
    renderWeeklyPlan(payload);
  } finally {
    if (viewSelect) viewSelect.disabled = false;
    setContainerLoading(container, false);
  }
}

function setCalendarViewMode(mode) {
  const next = mode === 'day' || mode === 'month' ? mode : 'week';
  recState.calViewMode = next;
  _updateCalendarToolbarTitle();
  const planWeek = recState.plannerPayload?.planner_result?.week_start || '';
  const anchorMonday = _getMondayYmd(recState.calAnchorDate || _toYmdLocal(new Date()));
  if (recState.plannerPayload && next !== 'month' && planWeek === anchorMonday) {
    _renderWeeklyPlanWithFeedback(recState.plannerPayload, 'Đang chuyển chế độ lịch...');
    return;
  }
  previewPlannerWeek({ minLoadingMs: 180, loadingLabel: 'Đang chuyển chế độ lịch...' });
}

function stepCalendarRange(dir) {
  ensurePlanInit();
  const step = dir < 0 ? -1 : 1;
  const view = recState.calViewMode || 'week';
  if (view === 'day') {
    recState.calAnchorDate = _addDaysYmd(recState.calAnchorDate, step);
  } else if (view === 'month') {
    const dt = _parseYmd(recState.calAnchorDate);
    const targetMonth = new Date(dt.getFullYear(), dt.getMonth() + step, 1);
    recState.calAnchorDate = _toYmdLocal(targetMonth);
  } else {
    recState.calAnchorDate = _addDaysYmd(recState.calAnchorDate, step * 7);
  }
  _updateCalendarToolbarTitle();
  previewPlannerWeek({ minLoadingMs: 160 });
}

function jumpCalendarToday() {
  recState.calAnchorDate = _toYmdLocal(new Date());
  _updateCalendarToolbarTitle();
  previewPlannerWeek({ minLoadingMs: 160 });
}

function onCalendarJumpDate(ymd) {
  if (!ymd) return;
  recState.calAnchorDate = ymd;
  _updateCalendarToolbarTitle();
  previewPlannerWeek({ minLoadingMs: 160 });
}

function jumpToDayView(ymd) {
  if (!ymd) return;
  recState.calAnchorDate = ymd;
  recState.calViewMode = 'day';
  _updateCalendarToolbarTitle();
  const planWeek = recState.plannerPayload?.planner_result?.week_start || '';
  if (recState.plannerPayload && planWeek && _getMondayYmd(ymd) === planWeek) {
    _renderWeeklyPlanWithFeedback(recState.plannerPayload, 'Đang chuyển sang xem ngày...');
    return;
  }
  previewPlannerWeek({ minLoadingMs: 180, loadingLabel: 'Đang chuyển sang xem ngày...' });
}

function clearPlannerSuggestions() {
  recState.plannerPayload = null;
  recState.plannerLastError = null;
  previewPlannerWeek();
}

const _ttRefreshSpinState = { startedAt: 0, timer: null };
const TT_MIN_SPIN_MS = 550;

function _setTimetableRefreshSpinning(isSpinning) {
  const btn = document.getElementById('ttRefreshBtn');
  if (!btn) return;
  if (_ttRefreshSpinState.timer) {
    window.clearTimeout(_ttRefreshSpinState.timer);
    _ttRefreshSpinState.timer = null;
  }
  if (isSpinning) {
    _ttRefreshSpinState.startedAt = performance.now();
    btn.disabled = true;
    btn.classList.add('is-spinning');
    btn.setAttribute('aria-busy', 'true');
    return;
  }
  const elapsed = performance.now() - (_ttRefreshSpinState.startedAt || 0);
  const remaining = Math.max(0, TT_MIN_SPIN_MS - elapsed);
  const stopNow = () => {
    btn.disabled = false;
    btn.classList.remove('is-spinning');
    btn.setAttribute('aria-busy', 'false');
    _ttRefreshSpinState.timer = null;
  };
  if (remaining > 16) {
    _ttRefreshSpinState.timer = window.setTimeout(stopNow, remaining);
  } else {
    stopNow();
  }
}

async function refreshUnifiedCalendarWeek() {
  _setTimetableRefreshSpinning(true);
  try {
    const planWeek = recState.plannerPayload?.planner_result?.week_start || '';
    const curMonday = _getMondayYmd(recState.calAnchorDate || _toYmdLocal(new Date()));
    const dashSync = apiJson('/api/client/dashboard', { method: 'GET' })
      .then((dash) => applyDashboardPayload(dash))
      .catch(() => null);
    if (recState.plannerPayload && planWeek && curMonday === planWeek && recState.calViewMode !== 'month') {
      await Promise.all([dashSync, loadWeeklyPlan()]);
    } else {
      await Promise.all([dashSync, previewPlannerWeek({ minLoadingMs: 280 })]);
    }
    showToast('Đã làm mới lịch.');
  } finally {
    _setTimetableRefreshSpinning(false);
  }
}

function openPlannerConfigModal() {
  ensurePlanInit();
  const modal = document.getElementById('plannerConfigModal');
  if (!modal) return;
  const weekInput = document.getElementById('planWeekStart');
  if (weekInput) {
    weekInput.value = _getMondayYmd(recState.calAnchorDate || _toYmdLocal(new Date()));
  }
  updatePlannerModalWeekHint();
  const errEl = document.getElementById('plannerModalError');
  if (errEl) {
    errEl.hidden = true;
    errEl.textContent = '';
  }
  modal.hidden = false;
}

function updatePlannerModalWeekHint() {
  const input = document.getElementById('planWeekStart');
  const hint = document.getElementById('planWeekRangeHint');
  if (!input || !hint) return;
  const mon = _getMondayYmd(input.value || _toYmdLocal(new Date()));
  const sun = _addDaysYmd(mon, 6);
  const year = sun.slice(0, 4);
  hint.textContent = `Khung tuần: T2 ${_formatDdMm(mon)} – CN ${_formatDdMm(sun)}/${year}`;
}

function cancelPlannerConfigModal() {
  recState.plannerRequestSeq += 1;
  const activeRequestId = recState.plannerRequestId || null;
  recState.plannerRequestId = null;
  if (recState.plannerAbortController) {
    try {
      recState.plannerAbortController.abort();
    } catch (_) {
      // ignore abort errors
    }
    recState.plannerAbortController = null;
  }
  if (activeRequestId || recState.plannerLoading) {
    fetch('/api/client/plan/cancel', {
      method: 'POST',
      credentials: 'same-origin',
      keepalive: true,
      headers: {
        'Content-Type': 'application/json',
        'ngrok-skip-browser-warning': 'true',
      },
      body: JSON.stringify(activeRequestId ? { request_id: activeRequestId } : {}),
    }).catch(() => {});
  }
  recState.plannerLoading = false;
  const btn = document.getElementById('planRunBtn');
  if (btn) {
    btn.disabled = false;
    btn.textContent = 'Xác nhận';
  }
  const modalErr = document.getElementById('plannerModalError');
  if (modalErr) {
    modalErr.hidden = true;
    modalErr.textContent = '';
  }
  closeModal('plannerConfigModal');
}

function submitPlannerConfigModal(ev) {
  if (ev) ev.preventDefault();
  loadWeeklyPlan({ fromModal: true });
}

function _syncActiveCalendarAfterSubChange() {
  if (recState.plannerPayload) {
    renderWeeklyPlan(recState.plannerPayload);
    return;
  }
  if (recState.plannerPreview) {
    const subs = _collectSubscribedEventsForWeek(recState.plannerPreview.weekDays || []);
    recState.plannerPreview = {
      ...recState.plannerPreview,
      timedPlanEvents: subs.timed,
      flexEvents: subs.flex,
    };
    renderPlannerPreview(recState.plannerPreview);
  }
}

function _normalizeCalendarPreviewEvents(calEvents) {
  return (Array.isArray(calEvents) ? calEvents : []).map((ev, idx) => ({
    event_id: String(ev.id || `gcal_${idx}`),
    title: ev.summary || 'Lịch cá nhân',
    start_datetime: ev.start || '',
    end_datetime: ev.end || ev.start || '',
    is_all_day: Boolean(ev.all_day),
    busy_status: ev.transparency === 'transparent' ? 'free' : 'busy',
    blocks_schedule: !ev.all_day && ev.transparency !== 'transparent',
    source: 'google_calendar',
    location: ev.location || null,
    is_exam: false,
  }));
}

function _collectSubscribedEventsForWeek(weekDays) {
  if (!weekDays.length) return { timed: [], flex: [] };
  const weekStartYmd = weekDays[0];
  const weekEndYmd = weekDays[weekDays.length - 1];
  const daySet = new Set(weekDays);
  const subs = Array.isArray(state.dashboard?.subscriptions) ? state.dashboard.subscriptions : [];
  const timed = [];
  const flex = [];

  subs.forEach((s) => {
    const st = _normalizeSubStatus(s?.status);
    if (st !== 'registered' && st !== 'in_progress') return;
    const ev = s?.event;
    if (!ev) return;
    const eidStr = `db_${Number(s.event_id)}`;
    const pts = Number(s.display_points ?? ev.min_credit ?? 0);
    const isOnline = Boolean(ev.is_online);
    const baseItem = {
      event_id: eidStr,
      title: ev.title || 'Hoạt động đã đăng ký',
      tier: 'pinned',
      parent_group_id: ev.category ? `C${ev.category}` : '',
      marginal_effective_points: pts,
      expected_points: pts,
      start_datetime: ev.event_start_datetime || null,
      end_datetime: ev.event_end_datetime || null,
      duration_min: 120,
      fee_vnd: Number(ev.fee_vnd || 0),
      fee_unknown: ev.fee_vnd === null || ev.fee_vnd === undefined,
      online_mode: isOnline ? 'online' : 'offline',
      is_interested: false,
      conflicts_with_personal_calendar: false,
    };

    if (!ev.event_start_datetime) {
      const regStart = _parseIsoParts(ev.reg_start_datetime);
      const regEnd = _parseIsoParts(ev.reg_end_datetime);
      if (regEnd && regEnd.date < weekStartYmd) return;
      if (regStart && regStart.date > weekEndYmd) return;
      flex.push({
        ...baseItem,
        display_track: isOnline ? 'online_flexible' : 'date_only_unscheduled',
      });
      return;
    }

    const ps = _parseIsoParts(ev.event_start_datetime);
    if (!ps) return;
    const pe = _parseIsoParts(ev.event_end_datetime);
    const endDate = pe ? pe.date : ps.date;
    if (endDate < weekStartYmd || ps.date > weekEndYmd) return;

    const isMidnightStart = ps.hasTime && ps.min === 0;
    const isDateOnly = !ps.hasTime || (isMidnightStart && !pe);
    const spanDays = Math.round((_parseYmd(endDate) - _parseYmd(ps.date)) / 86400000);
    const spanHours = ps.hasTime && pe?.hasTime && pe.date === ps.date
      ? (pe.min - ps.min) / 60
      : spanDays * 24;

    if (isOnline && (isDateOnly || endDate > ps.date || spanHours > 6)) {
      flex.push({ ...baseItem, display_track: 'online_flexible' });
    } else if (spanDays >= 3) {
      flex.push({ ...baseItem, display_track: 'long_campaign' });
    } else if (!isOnline && isDateOnly) {
      flex.push({ ...baseItem, display_track: 'date_only_unscheduled' });
    } else if (ps.hasTime && daySet.has(ps.date)) {
      timed.push({ ...baseItem, display_track: 'fixed_schedule' });
    }
  });

  return { timed, flex };
}

async function previewPlannerWeek({ minLoadingMs = 0, loadingLabel = 'Đang tải lịch...' } = {}) {
  ensurePlanInit();
  const container = document.getElementById('planContent');
  if (!container) return;

  const anchorYmd = recState.calAnchorDate || _toYmdLocal(new Date());
  const viewMode = recState.calViewMode || 'week';
  const mondayYmd = _getMondayYmd(anchorYmd);

  let visibleDays = [];
  if (viewMode === 'day') {
    visibleDays = [anchorYmd];
  } else if (viewMode === 'month') {
    visibleDays = _getMonthGridInfo(anchorYmd).days;
  } else {
    for (let i = 0; i < 7; i += 1) visibleDays.push(_addDaysYmd(mondayYmd, i));
  }

  ttState.selectedDay = anchorYmd;
  ttState.weekStart = visibleDays[0];
  ttState.weekEnd = visibleDays[visibleDays.length - 1];
  _updateCalendarToolbarTitle();

  const errBox = document.getElementById('ttErrorBanner');
  if (errBox) {
    errBox.hidden = true;
    errBox.textContent = '';
  }
  _setTimetableRefreshSpinning(true);
  const viewSelect = document.getElementById('calViewModeSelect');
  if (viewSelect) viewSelect.disabled = true;

  recState.plannerPayload = null;
  recState.plannerLastError = null;
  const seq = ++recState.plannerPreviewSeq;
  if (!container.querySelector('.gcal-calendar-card')) {
    container.innerHTML = '';
  }
  setContainerLoading(container, true, loadingLabel);
  const startedAt = Date.now();
  await _waitNextPaint();
  if (seq !== recState.plannerPreviewSeq) return;

  let calConnected = ttState.connected;
  let personalEvents = [];
  try {
    const data = await apiJson(
      `/api/client/calendar/events?day=${encodeURIComponent(anchorYmd)}&view=${encodeURIComponent(viewMode)}`,
      { method: 'GET' }
    );
    if (seq !== recState.plannerPreviewSeq) return;
    calConnected = Boolean(data?.connected);
    ttState.loadedOnce = true;
    ttState.calendars = Array.isArray(data?.calendars) ? data.calendars : [];
    ttState.events = Array.isArray(data?.events) ? data.events : [];
    _applyGoogleCalendarConnectionUi(calConnected);
    personalEvents = _normalizeCalendarPreviewEvents(ttState.events);
  } catch (err) {
    if (seq !== recState.plannerPreviewSeq) return;
    if (errBox && ttState.connected) {
      errBox.textContent = err.message || 'Không thể tải lịch từ Google Calendar.';
      errBox.hidden = false;
    }
  } finally {
    if (seq === recState.plannerPreviewSeq) {
      _setTimetableRefreshSpinning(false);
    }
  }

  if (minLoadingMs > 0 && seq === recState.plannerPreviewSeq) {
    const elapsed = Date.now() - startedAt;
    if (elapsed < minLoadingMs) {
      await new Promise((r) => setTimeout(r, minLoadingMs - elapsed));
    }
  }
  if (seq !== recState.plannerPreviewSeq) return;

  try {
    const subEvents = _collectSubscribedEventsForWeek(visibleDays);
    const preview = {
      isPreview: true,
      viewMode,
      anchorDate: anchorYmd,
      calendarStatus: calConnected ? 'synced' : 'local',
      weekStart: visibleDays[0],
      weekEnd: _addDaysYmd(visibleDays[visibleDays.length - 1], 1),
      weekDays: visibleDays,
      personalEvents,
      timedPlanEvents: subEvents.timed,
      flexEvents: subEvents.flex,
      coreEvents: [],
      optEvents: [],
    };
    recState.plannerPreview = preview;
    renderPlannerPreview(preview);
  } finally {
    if (seq === recState.plannerPreviewSeq) {
      if (viewSelect) viewSelect.disabled = false;
      setContainerLoading(container, false);
    }
  }
}

function renderPlannerPreview(preview) {
  const container = document.getElementById('planContent');
  if (!container || !preview) return;
  const viewHtml = _renderCalendarByViewMode(preview);
  const legendHtml = _renderPlanLegendHtml(preview);
  const calLayoutCls = legendHtml ? 'rec-cal-layout' : 'rec-cal-layout no-legend';
  const flexEvents = Array.isArray(preview.flexEvents) ? preview.flexEvents : [];

  container.innerHTML = `
    <div class="card rec-plan-section-card gcal-calendar-card">
      <div class="${calLayoutCls}">
        ${viewHtml}
        ${legendHtml}
      </div>
    </div>
    ${flexEvents.length ? `
      <div class="card rec-plan-section-card">
        <div class="rec-plan-section-head">
          <h3 class="rec-plan-section-title">Task linh hoạt &amp; chưa rõ giờ (${flexEvents.length})</h3>
        </div>
        <div class="rec-plan-list">
          ${flexEvents.map((ev) => _renderPlanEventRow(ev, { isFlex: true })).join('')}
        </div>
      </div>
    ` : ''}
  `;
}

async function loadWeeklyPlan({ fromModal = false } = {}) {
  ensurePlanInit();
  const btn = document.getElementById('planRunBtn');
  const container = document.getElementById('planContent');
  const modalErr = document.getElementById('plannerModalError');
  if (modalErr) {
    modalErr.hidden = true;
    modalErr.textContent = '';
  }
  if (!container) return;

  const pickedWeek = document.getElementById('planWeekStart')?.value || _getMondayYmd(recState.calAnchorDate);
  const weekStart = _getMondayYmd(pickedWeek);
  const weeklyTargetRaw = String(document.getElementById('planWeeklyTarget')?.value ?? '').trim();
  const mode = document.getElementById('planMode')?.value || 'balanced';
  const maxCore = Math.max(1, Number(document.getElementById('planMaxCore')?.value || 4));
  const budgetRaw = document.getElementById('planMaxBudget')?.value;

  const planner = {
    mode,
    max_events_k: maxCore,
  };
  if (weekStart) planner.week_start = weekStart;
  if (weeklyTargetRaw !== '') {
    const parsedTarget = Number(weeklyTargetRaw);
    if (!Number.isInteger(parsedTarget) || parsedTarget < 1 || parsedTarget > 100) {
      if (fromModal && modalErr) {
        modalErr.textContent = 'Mục tiêu điểm tuần phải là số nguyên dương từ 1 đến 100.';
        modalErr.hidden = false;
      }
      document.getElementById('planWeeklyTarget')?.focus();
      return;
    }
    planner.weekly_target = parsedTarget;
  }
  if (budgetRaw !== '' && budgetRaw !== null && budgetRaw !== undefined) {
    planner.max_budget_vnd = Number(budgetRaw);
  }

  if (recState.plannerAbortController) {
    try {
      recState.plannerAbortController.abort();
    } catch (_) {
      // ignore abort errors
    }
  }
  const abortController = new AbortController();
  recState.plannerAbortController = abortController;

  const reqSeq = ++recState.plannerRequestSeq;
  const requestId = `plan_${Date.now()}_${reqSeq}`;
  recState.plannerRequestId = requestId;
  recState.plannerLoading = true;
  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Đang tính...';
  }
  const modalBody = fromModal ? document.querySelector('#plannerConfigModal .modal-body') : null;
  setContainerLoading(container, true, 'Đang lập kế hoạch tuần...');
  if (modalBody) {
    setContainerLoading(modalBody, true, 'Đang lập kế hoạch tuần...', { compact: true });
  }

  try {
    const data = await apiJson('/api/client/plan', {
      method: 'POST',
      signal: abortController.signal,
      body: JSON.stringify({
        request_id: requestId,
        planner,
        ..._buildSchedulePayloadExtra(),
      }),
    });
    if (reqSeq !== recState.plannerRequestSeq) return;
    recState.plannerPayload = data;
    recState.plannerPreview = null;
    recState.plannerLastError = null;
    recState.plannerLoadedOnce = true;
    recState.dirty = false;
    recState.calAnchorDate = data?.planner_result?.week_start || weekStart;
    if (recState.calViewMode === 'month') {
      recState.calViewMode = 'week';
    }
    _updateCalendarToolbarTitle();
    if (fromModal) {
      closeModal('plannerConfigModal');
    }
    renderWeeklyPlan(data);
  } catch (err) {
    if (err?.name === 'AbortError' || reqSeq !== recState.plannerRequestSeq) return;
    recState.plannerLastError = err.message || 'Lỗi không xác định';
    if (fromModal && modalErr) {
      modalErr.textContent = recState.plannerLastError;
      modalErr.hidden = false;
    } else {
      container.innerHTML = `<div class="card empty-box" style="color:var(--danger);">Không thể lập kế hoạch: ${escapeHtml(recState.plannerLastError)}</div>`;
    }
  } finally {
    if (reqSeq === recState.plannerRequestSeq) {
      recState.plannerLoading = false;
      recState.plannerAbortController = null;
      recState.plannerRequestId = null;
      setContainerLoading(container, false);
      if (modalBody) setContainerLoading(modalBody, false);
      if (btn) {
        btn.disabled = false;
        btn.textContent = 'Xác nhận';
      }
    }
  }
}

/**
 * Adapter layer decoupling Planner UI from raw `/api/client/plan` payload schema (v2.0).
 * Update here when Planner backend fields evolve.
 */
function normalizePlannerResult(rawResponse) {
  const pr = rawResponse?.planner_result || rawResponse || {};
  const m6 = rawResponse?.module6_state || rawResponse?.demo_module6_state || {};
  const mc = pr.metrics_core || {};
  const mt = pr.metrics_total || {};
  const coreEvents = Array.isArray(pr.core_events) ? pr.core_events : [];
  const optEvents = Array.isArray(pr.optional_events) ? pr.optional_events : [];
  const flexEvents = Array.isArray(pr.flexible_events) ? pr.flexible_events : [];
  const timedPlanEvents = Array.isArray(pr.timed_plan_events) ? pr.timed_plan_events : [];
  const personalEvents = Array.isArray(pr.personal_events) ? pr.personal_events : [];
  const flexIds = new Set(flexEvents.map((e) => String(e?.event_id || '')));

  const weekStart = pr.week_start || '';
  const weekDays = [];
  if (weekStart) {
    for (let i = 0; i < 7; i += 1) {
      weekDays.push(_addDaysYmd(weekStart, i));
    }
  }

  // Reflect live registered/in_progress subscriptions as `pinned` and seed fallback detail lookup
  const activeConfirmedNumericIds = new Set(
    (Array.isArray(state.dashboard?.subscriptions) ? state.dashboard.subscriptions : [])
      .filter((s) => {
        const st = _normalizeSubStatus(s?.status);
        return st === 'registered' || st === 'in_progress';
      })
      .map((s) => Number(s.event_id))
      .filter((id) => Number.isFinite(id) && id > 0)
  );
  const _upgradePlannerTier = (ev) => {
    const eid = _parseRecNumericId(ev?.event_id);
    if (eid && !recState.eventIndex.has(eid)) {
      const norm = _normalizePlannerItemToEvent(ev);
      if (norm) recState.eventIndex.set(eid, norm);
    }
    if (eid && activeConfirmedNumericIds.has(eid) && ev?.tier !== 'mandatory') {
      return { ...ev, tier: 'pinned' };
    }
    return ev;
  };

  // Ensure registered/in_progress events in this week remain visible on the calendar
  // even when earlier in the week or outside the optimizer pool.
  const subFallback = _collectSubscribedEventsForWeek(weekDays);
  const existingIds = new Set(
    [...timedPlanEvents, ...flexEvents].map((e) => String(e?.event_id || ''))
  );
  const mergedTimedPlanEvents = [
    ...timedPlanEvents,
    ...subFallback.timed.filter((e) => !existingIds.has(String(e.event_id))),
  ].map(_upgradePlannerTier);
  const mergedFlexEvents = [
    ...flexEvents,
    ...subFallback.flex.filter((e) => !existingIds.has(String(e.event_id))),
  ].map(_upgradePlannerTier);
  const mergedFlexIds = new Set(mergedFlexEvents.map((e) => String(e?.event_id || '')));

  return {
    status: pr.status || 'empty_pool',
    isTargetFeasible: Boolean(pr.is_target_feasible || pr.status === 'optimal'),
    calendarStatus: rawResponse?.demo_module4_state?.calendar_status || 'local',
    weekStart,
    weekEnd: pr.week_end || '',
    weekDays,
    targetPoints: Number(pr.target_points ?? 0),
    corePoints: Number(mc.total_points_gained ?? pr.max_achievable_points ?? 0),
    totalPoints: Number(mt.total_points_gained ?? mc.total_points_gained ?? 0),
    projectedTotal: Number(mt.projected_total_score ?? mc.projected_total_score ?? 0),
    totalFeeVnd: Number(mt.total_fee_vnd ?? 0),
    totalDurationMin: Number(mt.total_duration_min ?? 0),
    totalTravelMin: Number(mt.total_travel_min ?? 0),
    timedCount: Number(mt.timed_event_count ?? mergedTimedPlanEvents.length),
    flexCount: Number(mt.flexible_event_count ?? mergedFlexEvents.length),
    groupCaps: m6.group_caps || { C1: 30, C2: 20, C3: 25, C4: 25, C5: 30 },
    gainedByGroup: mt.points_gained_by_group || {},
    projectedByGroup: mt.projected_by_group || {},
    timedPlanEvents: mergedTimedPlanEvents,
    personalEvents,
    coreEvents: coreEvents.map(_upgradePlannerTier),
    optEvents: optEvents.map(_upgradePlannerTier),
    flexEvents: mergedFlexEvents,
    scheduledEvents: [...coreEvents, ...optEvents].map(_upgradePlannerTier).filter((e) => !mergedFlexIds.has(String(e?.event_id || ''))),
    warnings: Array.isArray(pr.warnings) ? pr.warnings : [],
  };
}

const PLANNER_TIER_UI = {
  mandatory: { label: 'Bắt buộc', cls: 'tier-mandatory' },
  pinned: { label: 'Đã đăng ký', cls: 'tier-pinned' },
  core: { label: 'Đề xuất', cls: 'tier-core' },
  optional: { label: 'Tùy chọn', cls: 'tier-optional' },
};

const PLANNER_WARN_UI = {
  target_capped_by_remaining_total: 'Mục tiêu tuần vượt trần 100 điểm nên đã tự điều chỉnh.',
  partial_target_shortfall: 'Chưa đủ hoạt động hợp lệ trong tuần để đạt mục tiêu.',
  conflicts_with_personal_calendar: 'Có hoạt động đã xác nhận/bắt buộc trùng lịch cá nhân.',
  missing_exact_time: 'Một số hoạt động thiếu giờ cụ thể nên tách sang mục linh hoạt.',
  long_campaign_unblocked: 'Chiến dịch nhiều ngày không khóa lịch giờ.',
  online_no_fixed_time: 'Hoạt động online không cố định giờ.',
  fee_unknown: 'Một số hoạt động chưa rõ lệ phí.',
};

function _formatPlanGridHeader(ymd) {
  const dt = _parseYmd(ymd);
  const dows = ['CN', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7'];
  return {
    dow: dows[dt.getDay()] || ymd,
    dm: _formatDdMm(ymd),
  };
}

function _parseIsoParts(iso) {
  const m = String(iso || '').trim().match(/^(\d{4}-\d{2}-\d{2})(?:T(\d{2}):(\d{2}))?/);
  if (!m) return null;
  const date = m[1];
  const hasTime = m[2] !== undefined && m[3] !== undefined;
  const min = hasTime ? Number(m[2]) * 60 + Number(m[3]) : null;
  const hm = hasTime ? `${m[2]}:${m[3]}` : '';
  return { date, hasTime, min, hm };
}

function _layoutDayOverlapColumns(items) {
  const sorted = items.slice().sort((a, b) => a.startMin - b.startMin || a.endMin - b.endMin);
  const active = [];
  const groups = [];
  let curGroup = null;

  sorted.forEach((it) => {
    for (let i = active.length - 1; i >= 0; i -= 1) {
      if (active[i].endMin <= it.startMin) active.splice(i, 1);
    }
    if (!active.length) {
      curGroup = [];
      groups.push(curGroup);
    }
    const usedCols = new Set(active.map((a) => a.col));
    let col = 0;
    while (usedCols.has(col)) col += 1;
    it.col = col;
    active.push(it);
    curGroup.push(it);
  });

  groups.forEach((grp) => {
    const maxCols = Math.max(1, ...grp.map((x) => x.col + 1));
    grp.forEach((x) => {
      x.colCount = maxCols;
    });
  });
  return sorted;
}

const FLEX_DONE_STORAGE_KEY = 'drl_plan_done_flex_tasks_v1';

function _loadDoneFlexTasks() {
  try {
    const raw = localStorage.getItem(FLEX_DONE_STORAGE_KEY);
    const arr = raw ? JSON.parse(raw) : [];
    return new Set(Array.isArray(arr) ? arr.map((x) => String(x)) : []);
  } catch (_) {
    return new Set();
  }
}

function _saveDoneFlexTasks(doneSet) {
  try {
    localStorage.setItem(FLEX_DONE_STORAGE_KEY, JSON.stringify(Array.from(doneSet)));
  } catch (_) {}
}

function toggleFlexTaskDone(eventId) {
  const key = String(eventId || '').trim();
  if (!key) return;
  const doneSet = _loadDoneFlexTasks();
  if (doneSet.has(key)) {
    doneSet.delete(key);
  } else {
    doneSet.add(key);
  }
  _saveDoneFlexTasks(doneSet);
  if (recState.plannerPayload) {
    renderWeeklyPlan(recState.plannerPayload);
  } else if (recState.plannerPreview) {
    renderPlannerPreview(recState.plannerPreview);
  }
}

function _resolveFlexTaskDayIndices(ev, weekDays) {
  if (ev.display_track === 'online_flexible') {
    return weekDays.map((_, i) => i);
  }
  const s = _parseIsoParts(ev.start_datetime);
  const e = _parseIsoParts(ev.end_datetime);
  const startDate = s?.date || null;
  const endDate = e?.date || startDate;
  if (startDate && endDate) {
    const hits = [];
    weekDays.forEach((d, idx) => {
      if (d >= startDate && d <= endDate) hits.push(idx);
    });
    if (hits.length) return hits;
  }
  return weekDays.map((_, i) => i);
}

function _renderPlanLegendHtml(plan) {
  const showPersonal = recState.plannerShowPersonal;
  const doneFlexSet = _loadDoneFlexTasks();
  const personal = showPersonal ? (plan.personalEvents || []) : [];
  const hasPersonalBusy = personal.some((pe) => !pe.is_exam && (pe.is_all_day || pe.busy_status !== 'free'));
  const hasPersonalFree = personal.some((pe) => !pe.is_exam && !pe.is_all_day && pe.busy_status === 'free');
  const hasPersonalExam = personal.some((pe) => Boolean(pe.is_exam));

  const activeDrl = [
    ...(plan.timedPlanEvents || []),
    ...(plan.flexEvents || []).filter((ev) => !doneFlexSet.has(String(ev.event_id || ''))),
  ];
  const hasPinned = activeDrl.some((ev) => ev.tier === 'pinned');
  const hasMandatory = activeDrl.some((ev) => ev.tier === 'mandatory');
  const hasCore = activeDrl.some((ev) => !ev.tier || ev.tier === 'core');
  const hasOptional = activeDrl.some((ev) => ev.tier === 'optional');
  const hasDoneTask = (plan.flexEvents || []).some((ev) => doneFlexSet.has(String(ev.event_id || '')));
  const hasConflict = (plan.timedPlanEvents || []).some((ev) => Boolean(ev.conflicts_with_personal_calendar));

  const items = [];
  if (hasPersonalBusy) items.push('<div class="rec-cal-legend-item"><span class="rec-legend-swatch is-personal-busy"></span><span>Lịch cá nhân (Bận)</span></div>');
  if (hasPersonalFree) items.push('<div class="rec-cal-legend-item"><span class="rec-legend-swatch is-personal-free"></span><span>Lịch cá nhân (Rảnh)</span></div>');
  if (hasPersonalExam) items.push('<div class="rec-cal-legend-item"><span class="rec-legend-swatch is-personal-exam"></span><span>Lịch thi</span></div>');
  if (hasPinned) items.push('<div class="rec-cal-legend-item"><span class="rec-legend-swatch is-pinned"></span><span>Đã đăng ký trước</span></div>');
  if (hasMandatory) items.push('<div class="rec-cal-legend-item"><span class="rec-legend-swatch is-mandatory"></span><span>Bắt buộc (6.4)</span></div>');
  if (hasCore) items.push('<div class="rec-cal-legend-item"><span class="rec-legend-swatch is-core"></span><span>Đề xuất chính</span></div>');
  if (hasOptional) items.push('<div class="rec-cal-legend-item"><span class="rec-legend-swatch is-optional"></span><span>Tùy chọn thêm</span></div>');
  if (hasDoneTask) items.push('<div class="rec-cal-legend-item"><span class="rec-legend-swatch is-done">✓</span><span>Task linh hoạt đã xong</span></div>');
  if (hasConflict) items.push('<div class="rec-cal-legend-item"><span class="rec-legend-swatch is-conflict">⚠</span><span>Trùng lịch cá nhân</span></div>');

  if (!items.length && !plan.personalEvents.length) return '';

  return `
    <aside class="rec-cal-legend-panel" aria-label="Chú thích màu lịch">
      ${items.length ? `
        <div class="rec-cal-legend-title">Chú thích</div>
        <div class="rec-cal-legend-list">${items.join('')}</div>
      ` : ''}
      ${plan.personalEvents.length ? `
        ${items.length ? '<div class="rec-cal-legend-divider"></div>' : ''}
        <label class="rec-cal-toggle-label">
          <input type="checkbox" ${showPersonal ? 'checked' : ''} onchange="togglePlanPersonalLayer()" />
          <span>Hiện lịch cá nhân (${plan.personalEvents.length})</span>
        </label>
      ` : ''}
    </aside>
  `;
}

function _renderPlanCalendarStatusHtml(plan) {
  if (plan.calendarStatus === 'synced' || ttState.connected) {
    return '<span class="rec-cal-sync-pill">Google Calendar đã đồng bộ</span>';
  }
  return `
    <span class="rec-cal-sync-status">
      <span>Chưa kết nối Google Calendar</span>
      <a href="/auth/google?connect=true" class="link-btn">Kết nối ngay</a>
    </span>
  `;
}

function togglePlanPersonalLayer() {
  recState.plannerShowPersonal = !recState.plannerShowPersonal;
  if (recState.plannerPayload) {
    renderWeeklyPlan(recState.plannerPayload);
  } else if (recState.plannerPreview) {
    renderPlannerPreview(recState.plannerPreview);
  }
}

function _renderCalendarByViewMode(plan) {
  const viewMode = plan?.viewMode || recState.calViewMode || 'week';
  const showPersonal = recState.plannerShowPersonal;
  if (viewMode === 'month') {
    return _renderMonthlyGridHtml(plan, { showPersonal });
  }
  if (viewMode === 'day') {
    const anchor = recState.calAnchorDate || plan.anchorDate || (plan.weekDays && plan.weekDays[0]) || _toYmdLocal(new Date());
    const dayArr = plan.weekDays && plan.weekDays.includes(anchor) ? [anchor] : [anchor];
    return _renderWeeklyTimelineHtml(plan, { showPersonal, daysOverride: dayArr });
  }
  return _renderWeeklyTimelineHtml(plan, { showPersonal });
}

function _renderMonthlyGridHtml(plan, { showPersonal = true } = {}) {
  const anchor = recState.calAnchorDate || plan.anchorDate || (plan.weekDays && plan.weekDays[0]) || _toYmdLocal(new Date());
  const info = _getMonthGridInfo(anchor);
  const days = info.days;
  const dayIndex = new Map(days.map((d, idx) => [d, idx]));
  const buckets = days.map(() => []);
  const doneFlexSet = _loadDoneFlexTasks();
  const todayYmd = _toYmdLocal(new Date());

  const editableGcalIdxById = new Map();
  (ttState.events || []).forEach((gEv, gIdx) => {
    if (gEv && gEv.editable && gEv.id) {
      editableGcalIdxById.set(String(gEv.id), gIdx);
    }
  });

  if (showPersonal) {
    (plan.personalEvents || []).forEach((pe) => {
      const s = _parseIsoParts(pe.start_datetime);
      const e = _parseIsoParts(pe.end_datetime);
      if (!s) return;
      if (pe.is_all_day || !s.hasTime) {
        const endDate = e?.date || s.date;
        days.forEach((d, idx) => {
          if (d >= s.date && (e ? d < endDate || d === s.date : d === s.date)) {
            buckets[idx].push({
              kind: 'personal',
              pe,
              timePrefix: '',
              sortMin: -1,
            });
          }
        });
      } else {
        const idx = dayIndex.get(s.date);
        if (idx !== undefined) {
          buckets[idx].push({
            kind: 'personal',
            pe,
            timePrefix: s.hm,
            sortMin: s.min ?? 0,
          });
        }
      }
    });
  }

  (plan.flexEvents || []).forEach((ev) => {
    const eidStr = String(ev.event_id || '');
    const isDone = doneFlexSet.has(eidStr);
    const indices = _resolveFlexTaskDayIndices(ev, days);
    indices.forEach((idx) => {
      buckets[idx].push({
        kind: 'flex_task',
        ev,
        eidStr,
        isDone,
        sortMin: -1,
      });
    });
  });

  (plan.timedPlanEvents || []).forEach((ev) => {
    const s = _parseIsoParts(ev.start_datetime);
    if (!s) return;
    const idx = dayIndex.get(s.date);
    if (idx === undefined) return;
    buckets[idx].push({
      kind: 'drl',
      ev,
      timePrefix: s.hasTime ? s.hm : '',
      sortMin: s.hasTime ? (s.min ?? 0) : 0,
    });
  });

  const dowHeaders = ['THỨ 2', 'THỨ 3', 'THỨ 4', 'THỨ 5', 'THỨ 6', 'THỨ 7', 'CN'];
  const cellsHtml = days.map((dk, idx) => {
    const dt = _parseYmd(dk);
    const isOutside = dt.getMonth() !== info.monthIndex;
    const isToday = dk === todayYmd;
    const dayNum = dt.getDate();
    const dateLabel = dayNum === 1 ? `1 thg ${dt.getMonth() + 1}` : String(dayNum);
    const items = buckets[idx].slice().sort((a, b) => a.sortMin - b.sortMin);
    const maxVisible = 4;
    const visibleItems = items.slice(0, maxVisible);
    const overflowCount = items.length - visibleItems.length;

    const pillsHtml = visibleItems.map((it) => {
      if (it.kind === 'personal') {
        const pe = it.pe;
        const cls = pe.is_exam ? 'is-personal-exam' : pe.busy_status === 'free' ? 'is-personal-free' : 'is-personal-busy';
        const gcalIdx = editableGcalIdxById.get(String(pe.event_id || ''));
        const isEditable = gcalIdx !== undefined;
        const label = `${it.timePrefix ? `${it.timePrefix} ` : ''}${pe.title || 'Lịch cá nhân'}`;
        return `
          <div class="gcal-month-pill ${cls}${isEditable ? ' is-editable' : ''}" title="${escapeHtml(label)}"
            ${isEditable ? `role="button" tabindex="0" onclick="event.stopPropagation(); openCalendarEventModal(${gcalIdx})"` : ''}>
            <span class="gcal-month-dot"></span>
            <span class="gcal-month-pill-text">${escapeHtml(label)}</span>
          </div>
        `;
      }
      if (it.kind === 'flex_task') {
        const ev = it.ev;
        const tierKey = PLANNER_TIER_UI[ev.tier] ? ev.tier : 'core';
        const numId = _parseRecNumericId(it.eidStr);
        return `
          <div class="gcal-month-pill tier-${tierKey}${it.isDone ? ' is-task-done' : ''}" title="${escapeHtml(ev.title || '')}">
            <input type="checkbox" class="rec-cal-task-cb" ${it.isDone ? 'checked' : ''}
              aria-label="Đánh dấu hoàn thành ${escapeHtml(ev.title || '')}"
              onclick="event.stopPropagation()"
              onchange="toggleFlexTaskDone('${escapeHtml(it.eidStr)}')" />
            <button type="button" class="gcal-month-pill-btn" ${numId ? `onclick="event.stopPropagation(); openRecommendEventDetail(${numId})"` : ''}>
              ${escapeHtml(ev.title || '')}
            </button>
          </div>
        `;
      }
      const ev = it.ev;
      const tierKey = PLANNER_TIER_UI[ev.tier] ? ev.tier : 'core';
      const numId = _parseRecNumericId(ev.event_id);
      const label = `${it.timePrefix ? `${it.timePrefix} ` : ''}${ev.title || ''}`;
      return `
        <button type="button" class="gcal-month-pill tier-${tierKey}" ${numId ? `data-event-id="${numId}"` : ''} title="${escapeHtml(label)}"
          ${numId ? `onclick="event.stopPropagation(); openRecommendEventDetail(${numId})"` : ''}>
          <span class="gcal-month-dot"></span>
          <span class="gcal-month-pill-text">${escapeHtml(label)}</span>
        </button>
      `;
    }).join('');

    const moreHtml = overflowCount > 0
      ? `<button type="button" class="gcal-month-more-btn" onclick="event.stopPropagation(); jumpToDayView('${dk}')">+${overflowCount} khác</button>`
      : '';

    return `
      <div class="gcal-month-cell${isOutside ? ' is-outside' : ''}${isToday ? ' is-today' : ''}" onclick="jumpToDayView('${dk}')">
        <div class="gcal-month-cell-top">
          <button type="button" class="gcal-month-date-btn${isToday ? ' is-today' : ''}"
            onclick="event.stopPropagation(); jumpToDayView('${dk}')">${escapeHtml(dateLabel)}</button>
        </div>
        <div class="gcal-month-events">
          ${pillsHtml}
          ${moreHtml}
        </div>
      </div>
    `;
  }).join('');

  return `
    <div class="gcal-month-grid">
      <div class="gcal-month-head">
        ${dowHeaders.map((lbl) => `<div class="gcal-month-head-cell">${lbl}</div>`).join('')}
      </div>
      <div class="gcal-month-body">
        ${cellsHtml}
      </div>
    </div>
  `;
}

function _renderWeeklyTimelineHtml(plan, { showPersonal = true, daysOverride = null } = {}) {
  const weekDays = Array.isArray(daysOverride) && daysOverride.length ? daysOverride : plan.weekDays;
  if (!weekDays.length) return '';
  const isDayView = weekDays.length === 1;
  const dayIndex = new Map(weekDays.map((d, idx) => [d, idx]));
  const doneFlexSet = _loadDoneFlexTasks();
  const todayYmd = _toYmdLocal(new Date());
  const nowDt = new Date();
  const nowMin = nowDt.getHours() * 60 + nowDt.getMinutes();
  const editableGcalIdxById = new Map();
  (ttState.events || []).forEach((gEv, gIdx) => {
    if (gEv && gEv.editable && gEv.id) {
      editableGcalIdxById.set(String(gEv.id), gIdx);
    }
  });

  const allDayItemsByDay = weekDays.map(() => []);
  const timedByDay = weekDays.map(() => []);
  let minHour = 7;
  let maxHour = 22;

      if (showPersonal) {
    plan.personalEvents.forEach((pe) => {
      const s = _parseIsoParts(pe.start_datetime);
      const e = _parseIsoParts(pe.end_datetime);
      if (!s) return;
      if (pe.is_all_day || !s.hasTime) {
        const endDate = e?.date || s.date;
        weekDays.forEach((d, idx) => {
          if (d >= s.date && (e ? d < endDate || d === s.date : d === s.date)) {
            allDayItemsByDay[idx].push({
              kind: 'personal',
              eventId: pe.event_id,
              title: pe.title || 'Lịch cá nhân',
            });
          }
        });
        return;
      }
      const idx = dayIndex.get(s.date);
      if (idx === undefined) return;
      const startMin = Math.max(0, s.min);
      const rawEnd = e && e.date === s.date && e.hasTime ? e.min : startMin + 60;
      const endMin = Math.min(24 * 60, Math.max(startMin + 25, rawEnd));
      minHour = Math.min(minHour, Math.floor(startMin / 60));
      maxHour = Math.max(maxHour, Math.ceil(endMin / 60));
      timedByDay[idx].push({
        kind: 'personal',
        pe,
        startMin,
        endMin,
        timeLabel: `${s.hm}${e?.hm ? `–${e.hm}` : ''}`,
      });
    });
  }

  plan.flexEvents.forEach((ev) => {
    const eidStr = String(ev.event_id || '');
    const isDone = doneFlexSet.has(eidStr);
    const indices = _resolveFlexTaskDayIndices(ev, weekDays);
    indices.forEach((idx) => {
      allDayItemsByDay[idx].push({
        kind: 'flex_task',
        ev,
        eidStr,
        isDone,
        title: ev.title || 'Hoạt động',
      });
    });
  });

  plan.timedPlanEvents.forEach((ev) => {
    const s = _parseIsoParts(ev.start_datetime);
    const e = _parseIsoParts(ev.end_datetime);
    if (!s || !s.hasTime) return;
    const idx = dayIndex.get(s.date);
    if (idx === undefined) return;
    const startMin = Math.max(0, s.min);
    const rawEnd = e && e.date === s.date && e.hasTime ? e.min : startMin + (ev.duration_min || 90);
    const endMin = Math.min(24 * 60, Math.max(startMin + 30, rawEnd));
    minHour = Math.min(minHour, Math.floor(startMin / 60));
    maxHour = Math.max(maxHour, Math.ceil(endMin / 60));
    timedByDay[idx].push({
      kind: 'drl',
      ev,
      startMin,
      endMin,
      timeLabel: `${s.hm}${e?.hm ? `–${e.hm}` : ''}`,
    });
  });

  const hasAllDay = allDayItemsByDay.some((arr) => arr.length > 0);
  const pxPerHour = 58;
  const totalHours = Math.max(1, maxHour - minHour);
  const bodyHeight = totalHours * pxPerHour + 16;
  const startOriginMin = minHour * 60;

  const hourLabelsHtml = [];
  for (let h = minHour; h < maxHour; h += 1) {
    const topPx = (h - minHour) * pxPerHour + 6;
    hourLabelsHtml.push(
      `<div class="rec-cal-hour-label" style="top:${topPx}px;">${String(h).padStart(2, '0')}:00</div>`
    );
  }

  const dayColsHtml = timedByDay.map((items, colIdx) => {
    const colYmd = weekDays[colIdx];
    const laidOut = _layoutDayOverlapColumns(items);
    const blocksHtml = laidOut.map((item) => {
      const topPx = ((item.startMin - startOriginMin) / 60) * pxPerHour;
      const naturalHeight = Math.max(46, ((item.endMin - item.startMin) / 60) * pxPerHour - 2);
      const nextSameCol = laidOut.find(
        (other) => other !== item && other.col === item.col && other.startMin >= item.endMin
      );
      const maxAvailPx = nextSameCol
        ? Math.max(naturalHeight, ((nextSameCol.startMin - startOriginMin) / 60) * pxPerHour - topPx - 4)
        : Math.max(naturalHeight, bodyHeight - topPx - 4);
      const widthPct = 100 / item.colCount;
      const leftPct = item.col * widthPct;
      const style = `top:${topPx.toFixed(1)}px; min-height:${naturalHeight.toFixed(1)}px; max-height:${maxAvailPx.toFixed(1)}px; height:auto; left:calc(${leftPct.toFixed(2)}% + 2px); width:calc(${widthPct.toFixed(2)}% - 4px);`;

      if (item.kind === 'personal') {
        const pe = item.pe;
        const cls = pe.is_exam
          ? 'is-personal-exam'
          : pe.busy_status === 'free'
          ? 'is-personal-free'
          : 'is-personal-busy';
        const gcalIdx = editableGcalIdxById.get(String(pe.event_id || ''));
        const isEditable = gcalIdx !== undefined;
        const editCls = isEditable ? ' is-editable' : '';
        const editAttrs = isEditable
          ? ` role="button" tabindex="0" onclick="openCalendarEventModal(${gcalIdx})"`
          : '';
        const slotKind = pe.is_exam
          ? 'personal-exam'
          : pe.busy_status === 'free'
          ? 'personal-free'
          : 'personal-busy';
        const tip = `${pe.title || 'Lịch cá nhân'} (${item.timeLabel})${pe.location ? ` · ${pe.location}` : ''}`;
        return `
          <div class="rec-cal-block ${cls}${editCls}" style="${style}" title="${escapeHtml(tip)}"
            data-slot-kind="${slotKind}" data-slot-title="${escapeHtml(pe.title || 'Lịch cá nhân')}" data-slot-time="${escapeHtml(item.timeLabel)}"${editAttrs}>
            <div class="rec-cal-block-top"><span>${escapeHtml(item.timeLabel)}</span></div>
            <div class="rec-cal-block-title">${escapeHtml(pe.title || 'Bận')}</div>
          </div>
        `;
      }

      const ev = item.ev;
      const tierKey = PLANNER_TIER_UI[ev.tier] ? ev.tier : 'core';
      const pts = Number(ev.marginal_effective_points ?? ev.expected_points ?? 0);
      const numId = _parseRecNumericId(ev.event_id);
      const conflictCls = ev.conflicts_with_personal_calendar ? ' is-conflict' : '';
      const tip = `${ev.title || ''} (${item.timeLabel})${ev.conflicts_with_personal_calendar ? ` · Trùng lịch: ${ev.personal_conflict_detail || ''}` : ''}`;
      return `
        <button type="button" class="rec-cal-block tier-${tierKey}${conflictCls}" style="${style}"
          ${numId ? `data-event-id="${numId}"` : ''}
          title="${escapeHtml(tip)}" ${numId ? `onclick="openRecommendEventDetail(${numId})"` : ''}>
          <div class="rec-cal-block-top">
            <span>${escapeHtml(ev.parent_group_id || '')} +${pts}đ</span>
            <span>${ev.conflicts_with_personal_calendar ? '⚠' : ev.is_interested ? '★' : ''}</span>
          </div>
          <div class="rec-cal-block-title">${escapeHtml(ev.title || '')}</div>
        </button>
      `;
    }).join('');
    let nowLineHtml = '';
    if (colYmd === todayYmd && nowMin >= startOriginMin && nowMin <= maxHour * 60) {
      const nowTop = ((nowMin - startOriginMin) / 60) * pxPerHour;
      nowLineHtml = `<div class="gcal-now-line" style="top:${nowTop.toFixed(1)}px;"><span class="gcal-now-dot"></span></div>`;
    }
    return `<div class="rec-cal-day-col${colYmd === todayYmd ? ' is-today' : ''}" style="height:${bodyHeight}px;">${blocksHtml}${nowLineHtml}</div>`;
  }).join('');

  const gridColsStyle = isDayView ? 'grid-template-columns: 56px minmax(0, 1fr);' : '';
  return `
    <div class="rec-cal-wrap${isDayView ? ' is-day-view' : ''}">
      <div class="rec-cal-inner">
        <div class="rec-cal-head" style="${gridColsStyle}">
          <div class="rec-cal-head-cell is-axis">GMT+7</div>
          ${weekDays.map((dk) => {
            const dt = _parseYmd(dk);
            const dows = ['CN', 'THỨ 2', 'THỨ 3', 'THỨ 4', 'THỨ 5', 'THỨ 6', 'THỨ 7'];
            const dow = dows[dt.getDay()] || '';
            const dayNum = dt.getDate();
            const isToday = dk === todayYmd;
            return `
              <div class="rec-cal-head-cell${isToday ? ' is-today' : ''}">
                <div class="gcal-dow-label">${escapeHtml(dow)}</div>
                <button type="button" class="gcal-day-num-btn${isToday ? ' is-today' : ''}"
                  onclick="jumpToDayView('${dk}')" title="Xem theo ngày">${dayNum}</button>
              </div>
            `;
          }).join('')}
        </div>
        ${hasAllDay ? `
          <div class="rec-cal-allday" style="${gridColsStyle}">
            <div class="rec-cal-allday-axis">Task / Ngày</div>
            ${allDayItemsByDay.map((arr) => `
              <div class="rec-cal-allday-cell">
                ${arr.map((it) => {
                  if (it.kind === 'flex_task') {
                    const ev = it.ev;
                    const tierKey = PLANNER_TIER_UI[ev.tier] ? ev.tier : 'core';
                    const numId = _parseRecNumericId(it.eidStr);
                    const doneCls = it.isDone ? ' is-task-done' : '';
                    return `
                      <div class="rec-cal-task-chip tier-${tierKey}${doneCls}" title="${escapeHtml(it.title)}">
                        <input type="checkbox" class="rec-cal-task-cb" ${it.isDone ? 'checked' : ''}
                          aria-label="Đánh dấu hoàn thành ${escapeHtml(it.title)}"
                          onclick="event.stopPropagation()"
                          onchange="toggleFlexTaskDone('${escapeHtml(it.eidStr)}')" />
                        <button type="button" class="rec-cal-task-btn" ${numId ? `onclick="openRecommendEventDetail(${numId})"` : ''}>
                          <div class="rec-cal-task-title">${escapeHtml(it.title)}</div>
                        </button>
                      </div>
                    `;
                  }
                  const gcalIdx = editableGcalIdxById.get(String(it.eventId || ''));
                  const isEditable = gcalIdx !== undefined;
                  return `<div class="rec-cal-allday-chip${isEditable ? ' is-editable' : ''}" title="${escapeHtml(it.title)}"${isEditable ? ` role="button" tabindex="0" onclick="openCalendarEventModal(${gcalIdx})"` : ''}>${escapeHtml(it.title)}</div>`;
                }).join('')}
              </div>
            `).join('')}
          </div>
        ` : ''}
        <div class="rec-cal-body" style="${gridColsStyle}">
          <div class="rec-cal-hours" style="height:${bodyHeight}px;">${hourLabelsHtml.join('')}</div>
          ${dayColsHtml}
        </div>
      </div>
    </div>
    ${_renderMobileAgendaHtml(plan, weekDays, allDayItemsByDay, timedByDay, doneFlexSet)}
  `;
}

function _renderMobileAgendaHtml(plan, weekDays, allDayItemsByDay, timedByDay, doneFlexSet) {
  const flexHtml = plan.flexEvents.length
    ? `
      <div class="rec-cal-mobile-tasks">
        ${plan.flexEvents.map((ev) => {
          const eidStr = String(ev.event_id || '');
          const isDone = doneFlexSet.has(eidStr);
          const tierKey = PLANNER_TIER_UI[ev.tier] ? ev.tier : 'core';
          const numId = _parseRecNumericId(eidStr);
          return `
            <div class="rec-cal-task-chip tier-${tierKey}${isDone ? ' is-task-done' : ''}">
              <input type="checkbox" class="rec-cal-task-cb" ${isDone ? 'checked' : ''}
                aria-label="Đánh dấu hoàn thành ${escapeHtml(ev.title || '')}"
                onclick="event.stopPropagation()"
                onchange="toggleFlexTaskDone('${escapeHtml(eidStr)}')" />
              <button type="button" class="rec-cal-task-btn" ${numId ? `onclick="openRecommendEventDetail(${numId})"` : ''}>
                <div class="rec-cal-task-title">${escapeHtml(ev.title || '')}</div>
              </button>
            </div>
          `;
        }).join('')}
      </div>
    `
    : '';

  const daysHtml = weekDays.map((dk, idx) => {
    const h = _formatPlanGridHeader(dk);
    const personalAllDay = allDayItemsByDay[idx].filter((it) => it.kind === 'personal');
    const timed = timedByDay[idx].slice().sort((a, b) => a.startMin - b.startMin);
    if (!personalAllDay.length && !timed.length) return '';

    const itemsHtml = [
      ...personalAllDay.map((it) => `<div class="rec-cal-mobile-item is-personal-busy"><strong>Cả ngày:</strong> ${escapeHtml(it.title)}</div>`),
      ...timed.map((item) => {
        if (item.kind === 'personal') {
          const pe = item.pe;
          const cls = pe.is_exam ? 'is-personal-exam' : pe.busy_status === 'free' ? 'is-personal-free' : 'is-personal-busy';
          return `<div class="rec-cal-mobile-item ${cls}"><strong>${escapeHtml(item.timeLabel)}</strong> · ${escapeHtml(pe.title || 'Lịch cá nhân')}</div>`;
        }
        const ev = item.ev;
        const tierKey = PLANNER_TIER_UI[ev.tier] ? ev.tier : 'core';
        const pts = Number(ev.marginal_effective_points ?? ev.expected_points ?? 0);
        const numId = _parseRecNumericId(ev.event_id);
        const conflictCls = ev.conflicts_with_personal_calendar ? ' is-conflict' : '';
        return `
          <button type="button" class="rec-cal-mobile-item tier-${tierKey}${conflictCls}" ${numId ? `onclick="openRecommendEventDetail(${numId})"` : ''}>
            <div><strong>${escapeHtml(item.timeLabel)}</strong> · ${escapeHtml(ev.parent_group_id || '')} +${pts}đ ${ev.conflicts_with_personal_calendar ? '⚠' : ev.is_interested ? '★' : ''}</div>
            <div>${escapeHtml(ev.title || '')}</div>
          </button>
        `;
      }),
    ].join('');

    return `
      <div class="rec-cal-mobile-day">
        <div class="rec-cal-mobile-day-head">
          <span>${escapeHtml(h.dow)}</span>
          <span style="font-weight:500; color:var(--muted);">${escapeHtml(h.dm)}</span>
        </div>
        <div class="rec-cal-mobile-day-list">${itemsHtml}</div>
      </div>
    `;
  }).filter(Boolean).join('');

  return `
    <div class="rec-cal-mobile-agenda">
      ${flexHtml}
      ${daysHtml || '<div class="empty-box" style="padding:18px;">Chưa có lịch cố định trong tuần này.</div>'}
    </div>
  `;
}

function _renderPlanEventRow(ev, { isFlex = false } = {}) {
  const tierKey = PLANNER_TIER_UI[ev.tier] ? ev.tier : 'core';
  const tierMeta = PLANNER_TIER_UI[tierKey];
  const pts = Number(ev.marginal_effective_points ?? ev.expected_points ?? 0);
  const fee = Number(ev.fee_vnd || 0);
  const crit = ev.parent_group_id || '';
  const timeStr = ev.display_track === 'date_only_unscheduled'
    ? `${ev.start_datetime ? formatDateVN(ev.start_datetime) : 'Trong tuần'} · Chưa rõ giờ`
    : ev.start_datetime
    ? formatEventDateTimeShort(ev.start_datetime, ev.end_datetime)
    : 'Linh hoạt trong tuần';
  const feeStr = ev.fee_unknown ? 'Lệ phí chưa rõ' : fee > 0 ? `${fee.toLocaleString('vi-VN')}đ` : 'Miễn phí';
  const numId = _parseRecNumericId(ev.event_id);
  const eidStr = String(ev.event_id || '');
  const isDone = isFlex && eidStr ? _loadDoneFlexTasks().has(eidStr) : false;
  const metaParts = [crit, timeStr, feeStr].filter(Boolean);

  return `
    <div class="rec-plan-row${isDone ? ' is-task-done' : ''}"${numId ? ` onclick="openRecommendEventDetail(${numId})"` : ''}>
      <div style="display:flex; align-items:flex-start; gap:10px; min-width:0;">
        ${isFlex && eidStr ? `
          <input type="checkbox" class="rec-plan-task-check" style="margin-top:3px;" ${isDone ? 'checked' : ''}
            aria-label="Đánh dấu hoàn thành ${escapeHtml(ev.title || 'Hoạt động')}"
            onclick="event.stopPropagation()"
            onchange="toggleFlexTaskDone('${escapeHtml(eidStr)}')" />
        ` : ''}
        <div>
          <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin-bottom:4px;">
            <span class="rec-plan-tier-badge ${tierMeta.cls}">${escapeHtml(tierMeta.label)}</span>
            ${ev.is_interested ? '<span class="rec-plan-interested-badge">★ Quan tâm</span>' : ''}
            ${ev.online_mode === 'online' ? '<span class="rec-plan-tier-badge tier-pinned">Online</span>' : ''}
          </div>
          <div class="rec-plan-row-title" style="font-weight:600; color:var(--text);">${escapeHtml(ev.title || 'Hoạt động')}</div>
          <div style="font-size:12.5px; color:var(--text-secondary); margin-top:3px;">${metaParts.map((p) => escapeHtml(p)).join(' · ')}</div>
          ${ev.conflicts_with_personal_calendar ? `<div class="rec-plan-conflict-note">⚠ Trùng lịch cá nhân${ev.personal_conflict_detail ? `: ${escapeHtml(ev.personal_conflict_detail)}` : ''}</div>` : ''}
        </div>
      </div>
      <div class="rec-plan-row-pts">+${pts}đ</div>
    </div>
  `;
}

function renderWeeklyPlan(rawResponse) {
  const container = document.getElementById('planContent');
  if (!container) return;

  const plan = normalizePlannerResult(rawResponse);
  const timelineHtml = _renderCalendarByViewMode(plan);
  const legendHtml = _renderPlanLegendHtml(plan);
  const calStatusHtml = _renderPlanCalendarStatusHtml(plan);
  const calLayoutCls = legendHtml ? 'rec-cal-layout' : 'rec-cal-layout no-legend';
  const displayWeekEnd = plan.weekEnd ? _addDaysYmd(plan.weekEnd, -1) : '';
  const weekLabel = plan.weekStart && displayWeekEnd
    ? `Tuần ${_formatDdMm(plan.weekStart)} – ${_formatDdMm(displayWeekEnd)}`
    : 'Kế hoạch tuần';

  if (plan.status === 'empty_pool') {
    container.innerHTML = `
      <div class="card empty-box" style="padding:14px 18px; display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; text-align:left;">
        <span>Không có thêm hoạt động ĐRL mới phù hợp trong ${escapeHtml(weekLabel.toLowerCase())}. Thử chuyển sang tuần khác hoặc chỉnh lại thông số.</span>
        <div style="display:flex; align-items:center; gap:8px;">
          <button type="button" class="btn btn-outline btn-sm rec-plan-clear-btn" onclick="openPlannerConfigModal()">Chỉnh lại</button>
          <button type="button" class="btn btn-outline btn-sm rec-plan-clear-btn" onclick="clearPlannerSuggestions()">Xóa gợi ý</button>
        </div>
      </div>
      ${timelineHtml ? `
        <div class="card rec-plan-section-card">
          <div class="rec-plan-section-head">
            <h3 class="rec-plan-section-title">${escapeHtml(weekLabel)}</h3>
            ${calStatusHtml}
          </div>
          <div class="${calLayoutCls}">
            ${timelineHtml}
            ${legendHtml}
          </div>
        </div>
      ` : ''}
      ${plan.flexEvents.length ? `
        <div class="card rec-plan-section-card">
          <div class="rec-plan-section-head">
            <h3 class="rec-plan-section-title">Task linh hoạt &amp; chưa rõ giờ (${plan.flexEvents.length})</h3>
          </div>
          <div class="rec-plan-list">
            ${plan.flexEvents.map((ev) => _renderPlanEventRow(ev, { isFlex: true })).join('')}
          </div>
        </div>
      ` : ''}
    `;
    return;
  }

  const groupStripHtml = ['C1', 'C2', 'C3', 'C4', 'C5'].map((grp) => {
    const proj = Number(plan.projectedByGroup[grp] || 0);
    const cap = Number(plan.groupCaps[grp] || 25);
    const gained = Number(plan.gainedByGroup[grp] || 0);
    return `
      <div class="rec-plan-group-pill">
        <div class="rec-plan-group-head">
          <span>${grp}</span>
          <span>${proj.toFixed(0)}/${cap}</span>
        </div>
        <div class="rec-plan-group-gain">${gained > 0 ? `+${gained}đ tuần này` : '—'}</div>
      </div>
    `;
  }).join('');

  const totalMins = plan.totalDurationMin + plan.totalTravelMin;
  const timeLabel = totalMins >= 60
    ? `${(totalMins / 60).toFixed(1).replace(/\.0$/, '')} giờ`
    : `${totalMins} phút`;
  const feeLabel = plan.totalFeeVnd > 0 ? `${plan.totalFeeVnd.toLocaleString('vi-VN')}đ` : 'Miễn phí';

  const warnHtml = plan.warnings.length
    ? `<div class="rec-plan-warnings">${plan.warnings.map((w) => `<span class="rec-plan-warn-chip">${escapeHtml(PLANNER_WARN_UI[w] || w)}</span>`).join('')}</div>`
    : '';

  container.innerHTML = `
    <div class="card rec-plan-summary-card">
      <div class="rec-plan-summary-head">
        <h2 class="rec-plan-week-title">${escapeHtml(weekLabel)}</h2>
        <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
          <span class="rec-plan-status-pill ${plan.isTargetFeasible ? 'is-ok' : 'is-warn'}">
            ${plan.isTargetFeasible ? 'Đạt mục tiêu tuần' : 'Chưa đủ mục tiêu'}
          </span>
          <button type="button" class="btn btn-outline btn-sm rec-plan-clear-btn" onclick="openPlannerConfigModal()">Chỉnh lại</button>
          <button type="button" class="btn btn-outline btn-sm rec-plan-clear-btn" onclick="clearPlannerSuggestions()">Xóa gợi ý</button>
        </div>
      </div>

      <div class="rec-plan-kpis">
        <div class="rec-plan-kpi">
          <div class="rec-plan-kpi-label">Điểm chính (Core)</div>
          <div class="rec-plan-kpi-val">+${plan.corePoints}đ${plan.targetPoints > 0 ? ` <span class="rec-plan-kpi-sub">/ ${plan.targetPoints}đ</span>` : ''}</div>
        </div>
        <div class="rec-plan-kpi">
          <div class="rec-plan-kpi-label">Tổng dự kiến</div>
          <div class="rec-plan-kpi-val">+${plan.totalPoints}đ <span class="rec-plan-kpi-sub">(${plan.projectedTotal.toFixed(0)}/100)</span></div>
        </div>
        <div class="rec-plan-kpi">
          <div class="rec-plan-kpi-label">Hoạt động</div>
          <div class="rec-plan-kpi-val">${plan.timedCount} <span class="rec-plan-kpi-sub">theo giờ · ${plan.flexCount} linh hoạt</span></div>
        </div>
        <div class="rec-plan-kpi">
          <div class="rec-plan-kpi-label">Thời gian · Chi phí</div>
          <div class="rec-plan-kpi-val">${escapeHtml(timeLabel)} <span class="rec-plan-kpi-sub">· ${escapeHtml(feeLabel)}</span></div>
        </div>
      </div>

      <div class="rec-plan-groups">${groupStripHtml}</div>
      ${warnHtml}
    </div>

    ${timelineHtml ? `
      <div class="card rec-plan-section-card">
        <div class="rec-plan-section-head">
          <h3 class="rec-plan-section-title">Lịch tuần theo giờ thực</h3>
          ${calStatusHtml}
        </div>
        <div class="${calLayoutCls}">
          ${timelineHtml}
          ${legendHtml}
        </div>
      </div>
    ` : ''}

    ${plan.flexEvents.length ? `
      <div class="card rec-plan-section-card">
        <div class="rec-plan-section-head">
          <h3 class="rec-plan-section-title">Task linh hoạt &amp; chưa rõ giờ (${plan.flexEvents.length})</h3>
        </div>
        <div class="rec-plan-list">
          ${plan.flexEvents.map((ev) => _renderPlanEventRow(ev, { isFlex: true })).join('')}
        </div>
      </div>
    ` : ''}

    ${plan.scheduledEvents.length ? `
      <div class="card rec-plan-section-card">
        <div class="rec-plan-section-head">
          <h3 class="rec-plan-section-title">Hoạt động theo lịch (${plan.scheduledEvents.length})</h3>
        </div>
        <div class="rec-plan-list">
          ${plan.scheduledEvents.map((ev) => _renderPlanEventRow(ev, { isFlex: false })).join('')}
        </div>
      </div>
    ` : ''}
  `;
}

/* --------------------------------------------------------------------------
   Tab 5: THỜI KHÓA BIỂU GOOGLE CALENDAR + CONNECTED BADGE
   -------------------------------------------------------------------------- */

const ttState = {
  connected: false,
  selectedDay: null, // YYYY-MM-DD
  weekStart: null,   // YYYY-MM-DD (Monday)
  weekEnd: null,     // YYYY-MM-DD (Sunday)
  calendars: [],
  events: [],
  loading: false,
  loadedOnce: false,
  editingEvent: null,
  deleteConfirmArmed: false,
};

function _toYmdLocal(d) {
  const yyyy = d.getFullYear();
  const mm = String(d.getMonth() + 1).padStart(2, '0');
  const dd = String(d.getDate()).padStart(2, '0');
  return `${yyyy}-${mm}-${dd}`;
}

function _parseYmd(ymd) {
  const [y, m, d] = String(ymd || '').split('-').map((n) => parseInt(n, 10));
  if (!y || !m || !d) return new Date();
  return new Date(y, m - 1, d);
}

function _addDaysYmd(ymd, deltaDays) {
  const dt = _parseYmd(ymd);
  dt.setDate(dt.getDate() + deltaDays);
  return _toYmdLocal(dt);
}

function _formatDdMm(ymd) {
  const [, m, d] = String(ymd || '').split('-');
  return m && d ? `${d}/${m}` : ymd;
}

function _applyGoogleCalendarConnectionUi(connected) {
  ttState.connected = Boolean(connected);

  // Hide login link in dropdown when connected; show connected status row instead
  const connectLink = document.getElementById('dropdownConnectCalendarLink');
  const connectedRow = document.getElementById('dropdownCalendarConnectedRow');
  if (connectLink) connectLink.hidden = ttState.connected;
  if (connectedRow) connectedRow.hidden = !ttState.connected;

  // Calendar header controls
  const ttBadge = document.getElementById('ttConnectedBadge');
  const ttConnectInline = document.getElementById('ttConnectLink');
  const ttAddBtn = document.getElementById('ttAddEventBtn');
  if (ttBadge) ttBadge.hidden = !ttState.connected;
  if (ttConnectInline) ttConnectInline.hidden = ttState.connected;
  if (ttAddBtn) ttAddBtn.hidden = !ttState.connected;
}

async function refreshGoogleCalendarConnectionStatus() {
  try {
    const data = await apiJson('/api/client/google-status', { method: 'GET' });
    _applyGoogleCalendarConnectionUi(Boolean(data && (data.calendar_authorized || data.connected)));
  } catch (_) {
    _applyGoogleCalendarConnectionUi(false);
  }
}

function onNavCalendarPillClick() {
  if (ttState.connected) {
    switchTab('timetable');
  } else {
    window.location.href = '/auth/google?connect=true';
  }
}

async function disconnectGoogleCalendar() {
  try {
    await apiJson('/api/client/google/disconnect', { method: 'POST' });
    _applyGoogleCalendarConnectionUi(false);
    ttState.events = [];
    ttState.calendars = [];
    closePopovers();
    if (state.activeTab === 'timetable') {
      await previewPlannerWeek();
    }
    showToast('Đã ngắt kết nối Google Calendar.');
  } catch (err) {
    showToast(err.message || 'Không thể ngắt kết nối Google Calendar.');
  }
}

function ensureTimetableInit() {
  if (!ttState.selectedDay) {
    ttState.selectedDay = _toYmdLocal(new Date());
  }
  const picker = document.getElementById('ttWeekDateInput');
  if (picker && !picker.value) {
    picker.value = ttState.selectedDay;
  }
  if (!ttState.loadedOnce) {
    loadTimetableWeek(false);
  } else {
    renderTimetableWeek();
  }
}

function stepTimetableWeek(deltaDays) {
  const base = ttState.selectedDay || _toYmdLocal(new Date());
  ttState.selectedDay = _addDaysYmd(base, deltaDays);
  const picker = document.getElementById('ttWeekDateInput');
  if (picker) picker.value = ttState.selectedDay;
  loadTimetableWeek(true);
}

function jumpTimetableToday() {
  ttState.selectedDay = _toYmdLocal(new Date());
  const picker = document.getElementById('ttWeekDateInput');
  if (picker) picker.value = ttState.selectedDay;
  loadTimetableWeek(true);
}

function onTimetableDatePicked(val) {
  if (!val) return;
  ttState.selectedDay = val;
  loadTimetableWeek(true);
}

async function loadTimetableWeek(force = false) {
  if (ttState.loading && !force) return;
  ttState.loading = true;
  const errBox = document.getElementById('ttErrorBanner');
  const grid = document.getElementById('ttWeekGrid');
  const refreshBtn = document.getElementById('ttRefreshBtn');
  if (errBox) {
    errBox.hidden = true;
    errBox.textContent = '';
  }
  if (refreshBtn) refreshBtn.disabled = true;
  if (grid && !ttState.loadedOnce) {
    grid.innerHTML = buildRaccoonLoaderHtml({ extraStyle: 'grid-column:1/-1;' });
  }

  try {
    const dayParam = ttState.selectedDay || _toYmdLocal(new Date());
    const data = await apiJson(`/api/client/calendar/events?day=${encodeURIComponent(dayParam)}`, { method: 'GET' });
    ttState.loadedOnce = true;
    ttState.weekStart = data.week_start || dayParam;
    ttState.weekEnd = data.week_end || _addDaysYmd(ttState.weekStart, 6);
    ttState.calendars = Array.isArray(data.calendars) ? data.calendars : [];
    ttState.events = Array.isArray(data.events) ? data.events : [];
    _applyGoogleCalendarConnectionUi(Boolean(data.connected));
    renderTimetableWeek();
  } catch (err) {
    ttState.loadedOnce = true;
    if (errBox) {
      errBox.textContent = err.message || 'Không thể tải lịch từ Google Calendar.';
      errBox.hidden = false;
    }
    if (grid) grid.innerHTML = '';
  } finally {
    ttState.loading = false;
    if (refreshBtn) refreshBtn.disabled = false;
  }
}

function _formatEventTimeRange(ev) {
  if (ev.all_day) return 'Cả ngày';
  const s = new Date(ev.start);
  const e = new Date(ev.end);
  if (Number.isNaN(s.getTime()) || Number.isNaN(e.getTime())) {
    return `${String(ev.start || '').slice(11, 16)} – ${String(ev.end || '').slice(11, 16)}`;
  }
  const fmt = (dt) => `${String(dt.getHours()).padStart(2, '0')}:${String(dt.getMinutes()).padStart(2, '0')}`;
  return `${fmt(s)} – ${fmt(e)}`;
}

function renderTimetableWeek() {
  const grid = document.getElementById('ttWeekGrid');
  const discCard = document.getElementById('ttDisconnectedCard');
  const rangeLabel = document.getElementById('ttWeekRangeLabel');
  if (!grid) return;

  if (ttState.weekStart && ttState.weekEnd && rangeLabel) {
    rangeLabel.textContent = `Tuần ${_formatDdMm(ttState.weekStart)} – ${_formatDdMm(ttState.weekEnd)}`;
  }

  if (!ttState.connected) {
    if (discCard) discCard.hidden = false;
    grid.innerHTML = '';
    return;
  }
  if (discCard) discCard.hidden = true;

  const mondayYmd = ttState.weekStart || _toYmdLocal(new Date());
  const todayYmd = _toYmdLocal(new Date());
  const dayNames = ['Thứ 2', 'Thứ 3', 'Thứ 4', 'Thứ 5', 'Thứ 6', 'Thứ 7', 'Chủ nhật'];

  const buckets = Array.from({ length: 7 }, (_, i) => ({
    ymd: _addDaysYmd(mondayYmd, i),
    name: dayNames[i],
    items: [],
  }));

  ttState.events.forEach((ev, idx) => {
    const startYmd = String(ev.start || '').slice(0, 10);
    let endYmd = String(ev.end || '').slice(0, 10);
    if (ev.all_day && endYmd > startYmd) {
      endYmd = _addDaysYmd(endYmd, -1);
    }
    buckets.forEach((b) => {
      if (b.ymd >= startYmd && b.ymd <= (endYmd || startYmd)) {
        b.items.push({ ev, idx });
      }
    });
  });

  grid.innerHTML = buckets
    .map((b) => {
      const isToday = b.ymd === todayYmd;
      const cardsHtml = b.items.length
        ? b.items
          .map(({ ev, idx }) => {
            const isFree = ev.transparency === 'transparent';
            const readonlyCls = ev.editable ? '' : ' is-readonly';
            const clickAttr = ev.editable ? `onclick="openCalendarEventModal(${idx})"` : '';
            const locHtml = ev.location
              ? `<div class="tt-event-loc" title="${escapeHtml(ev.location)}">${escapeHtml(ev.location)}</div>`
              : '';
            return `
                <button type="button" class="tt-event-card${isFree ? ' is-free' : ''}${readonlyCls}"
                  ${clickAttr} aria-label="${escapeHtml(ev.summary)} (${escapeHtml(_formatEventTimeRange(ev))})">
                  <div class="tt-event-time">${escapeHtml(_formatEventTimeRange(ev))}</div>
                  <div class="tt-event-title">${escapeHtml(ev.summary)}</div>
                  ${locHtml}
                </button>
              `;
          })
          .join('')
        : '<div class="tt-day-empty">Trống</div>';

      return `
        <div class="tt-day-col${isToday ? ' is-today' : ''}">
          <div class="tt-day-head">
            <div>
              <div class="tt-day-name">${b.name}${isToday ? ' · Hôm nay' : ''}</div>
              <div class="tt-day-date">${_formatDdMm(b.ymd)}</div>
            </div>
            <button type="button" class="tt-day-add-btn" title="Thêm lịch ngày ${_formatDdMm(b.ymd)}"
              aria-label="Thêm lịch ngày ${_formatDdMm(b.ymd)}"
              onclick="openCalendarEventModal(null, '${b.ymd}')">+</button>
          </div>
          <div class="tt-day-body">${cardsHtml}</div>
        </div>
      `;
    })
    .join('');
}

function _toDatetimeLocalInput(isoStr) {
  if (!isoStr) return '';
  const dt = new Date(isoStr);
  if (Number.isNaN(dt.getTime())) return String(isoStr).slice(0, 16);
  const yyyy = dt.getFullYear();
  const mm = String(dt.getMonth() + 1).padStart(2, '0');
  const dd = String(dt.getDate()).padStart(2, '0');
  const hh = String(dt.getHours()).padStart(2, '0');
  const mi = String(dt.getMinutes()).padStart(2, '0');
  return `${yyyy}-${mm}-${dd}T${hh}:${mi}`;
}

function toggleCalendarAllDayFields() {
  const allDay = Boolean(document.getElementById('calEventAllDayInput')?.checked);
  const dtBlock = document.getElementById('calDateTimeFields');
  const adBlock = document.getElementById('calAllDayFields');
  if (dtBlock) dtBlock.hidden = allDay;
  if (adBlock) adBlock.hidden = !allDay;
}

function openCalendarEventModal(eventIndex = null, defaultDateYmd = null) {
  const modal = document.getElementById('calendarEventModal');
  if (!modal) return;
  const errEl = document.getElementById('calEventFormError');
  if (errEl) {
    errEl.hidden = true;
    errEl.textContent = '';
  }

  ttState.deleteConfirmArmed = false;
  const deleteBtn = document.getElementById('calEventDeleteBtn');
  if (deleteBtn) deleteBtn.textContent = 'Xóa sự kiện';

  const isEdit = eventIndex !== null && eventIndex !== undefined && ttState.events[eventIndex];
  const ev = isEdit ? ttState.events[eventIndex] : null;
  ttState.editingEvent = ev;

  document.getElementById('calEventModalTitle').textContent = isEdit ? 'Chỉnh sửa sự kiện' : 'Thêm sự kiện mới';
  document.getElementById('calEventSaveBtn').textContent = isEdit ? 'Lưu thay đổi' : 'Tạo sự kiện';
  if (deleteBtn) deleteBtn.hidden = !isEdit;

  document.getElementById('calEventIdInput').value = isEdit ? ev.id : '';
  document.getElementById('calEventCalendarIdInput').value = isEdit ? (ev.calendar_id || 'primary') : 'primary';
  document.getElementById('calEventSummaryInput').value = isEdit ? (ev.summary || '') : '';
  document.getElementById('calEventLocationInput').value = isEdit ? (ev.location || '') : '';
  document.getElementById('calEventDescInput').value = isEdit ? (ev.description || '') : '';

  const allDayCb = document.getElementById('calEventAllDayInput');
  const isAllDay = isEdit ? Boolean(ev.all_day) : false;
  if (allDayCb) allDayCb.checked = isAllDay;

  const targetYmd = defaultDateYmd || ttState.selectedDay || _toYmdLocal(new Date());
  if (isEdit && isAllDay) {
    const startD = String(ev.start || targetYmd).slice(0, 10);
    let endD = String(ev.end || startD).slice(0, 10);
    if (endD > startD) endD = _addDaysYmd(endD, -1);
    document.getElementById('calEventStartDateInput').value = startD;
    document.getElementById('calEventEndDateInput').value = endD;
    document.getElementById('calEventStartInput').value = `${startD}T08:00`;
    document.getElementById('calEventEndInput').value = `${startD}T09:00`;
  } else if (isEdit) {
    document.getElementById('calEventStartInput').value = _toDatetimeLocalInput(ev.start);
    document.getElementById('calEventEndInput').value = _toDatetimeLocalInput(ev.end);
    const startD = String(ev.start || targetYmd).slice(0, 10);
    document.getElementById('calEventStartDateInput').value = startD;
    document.getElementById('calEventEndDateInput').value = startD;
  } else {
    document.getElementById('calEventStartInput').value = `${targetYmd}T08:00`;
    document.getElementById('calEventEndInput').value = `${targetYmd}T09:30`;
    document.getElementById('calEventStartDateInput').value = targetYmd;
    document.getElementById('calEventEndDateInput').value = targetYmd;
  }
  toggleCalendarAllDayFields();

  const transVal = isEdit && ev.transparency === 'transparent' ? 'transparent' : 'opaque';
  document.querySelectorAll('input[name="calTransparency"]').forEach((r) => {
    r.checked = r.value === transVal;
  });

  // Populate editable calendar selector when creating and user has >1 writable calendar
  const calSelectBlock = document.getElementById('calEventCalendarSelectBlock');
  const calSelect = document.getElementById('calEventCalendarSelect');
  const writableCals = ttState.calendars.filter((c) => c.editable);
  if (!isEdit && calSelectBlock && calSelect && writableCals.length > 1) {
    calSelect.innerHTML = writableCals
      .map((c) => `<option value="${escapeHtml(c.id)}"${c.primary ? ' selected' : ''}>${escapeHtml(c.summary)}</option>`)
      .join('');
    calSelectBlock.hidden = false;
  } else if (calSelectBlock) {
    calSelectBlock.hidden = true;
  }

  modal.hidden = false;
  setTimeout(() => document.getElementById('calEventSummaryInput')?.focus(), 40);
}

function _showCalFormError(msg) {
  const errEl = document.getElementById('calEventFormError');
  if (!errEl) return;
  errEl.textContent = msg;
  errEl.hidden = false;
}

async function submitCalendarEventForm(e) {
  e.preventDefault();
  const errEl = document.getElementById('calEventFormError');
  if (errEl) errEl.hidden = true;

  const eventId = document.getElementById('calEventIdInput')?.value || '';
  const calSelectBlock = document.getElementById('calEventCalendarSelectBlock');
  const calendarId =
    !eventId && calSelectBlock && !calSelectBlock.hidden
      ? document.getElementById('calEventCalendarSelect')?.value || 'primary'
      : document.getElementById('calEventCalendarIdInput')?.value || 'primary';

  const summary = (document.getElementById('calEventSummaryInput')?.value || '').trim();
  if (!summary) {
    _showCalFormError('Vui lòng nhập tiêu đề sự kiện.');
    document.getElementById('calEventSummaryInput')?.focus();
    return;
  }

  const allDay = Boolean(document.getElementById('calEventAllDayInput')?.checked);
  let startVal = '';
  let endVal = '';
  if (allDay) {
    startVal = document.getElementById('calEventStartDateInput')?.value || '';
    endVal = document.getElementById('calEventEndDateInput')?.value || '';
    if (!startVal || !endVal || endVal < startVal) {
      _showCalFormError('Ngày kết thúc phải lớn hơn hoặc bằng ngày bắt đầu.');
      return;
    }
  } else {
    startVal = document.getElementById('calEventStartInput')?.value || '';
    endVal = document.getElementById('calEventEndInput')?.value || '';
    if (!startVal || !endVal || new Date(endVal) <= new Date(startVal)) {
      _showCalFormError('Giờ kết thúc phải sau giờ bắt đầu.');
      return;
    }
  }

  const transparency =
    document.querySelector('input[name="calTransparency"]:checked')?.value || 'opaque';
  const payload = {
    calendar_id: calendarId,
    summary,
    all_day: allDay,
    start: startVal,
    end: endVal,
    location: (document.getElementById('calEventLocationInput')?.value || '').trim(),
    description: (document.getElementById('calEventDescInput')?.value || '').trim(),
    transparency,
  };

  const saveBtn = document.getElementById('calEventSaveBtn');
  const origText = saveBtn ? saveBtn.textContent : '';
  if (saveBtn) {
    saveBtn.disabled = true;
    saveBtn.textContent = 'Đang lưu...';
  }
  try {
    if (eventId) {
      await apiJson(`/api/client/calendar/events/${encodeURIComponent(eventId)}`, {
        method: 'PATCH',
        body: JSON.stringify(payload),
      });
      showToast('Đã cập nhật sự kiện trên Google Calendar.');
    } else {
      await apiJson('/api/client/calendar/events', {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      showToast('Đã thêm sự kiện mới lên Google Calendar.');
    }
    closeModal('calendarEventModal');
    await refreshUnifiedCalendarWeek();
  } catch (err) {
    _showCalFormError(err.message || 'Không thể lưu sự kiện. Vui lòng thử lại.');
  } finally {
    if (saveBtn) {
      saveBtn.disabled = false;
      saveBtn.textContent = origText;
    }
  }
}

async function deleteCurrentCalendarEvent() {
  const eventId = document.getElementById('calEventIdInput')?.value || '';
  const calendarId = document.getElementById('calEventCalendarIdInput')?.value || 'primary';
  const deleteBtn = document.getElementById('calEventDeleteBtn');
  if (!eventId) return;

  if (!ttState.deleteConfirmArmed) {
    ttState.deleteConfirmArmed = true;
    if (deleteBtn) deleteBtn.textContent = 'Bấm lại để xác nhận xóa';
    return;
  }

  if (deleteBtn) {
    deleteBtn.disabled = true;
    deleteBtn.textContent = 'Đang xóa...';
  }
  try {
    await apiJson(
      `/api/client/calendar/events/${encodeURIComponent(eventId)}?calendar_id=${encodeURIComponent(calendarId)}`,
      { method: 'DELETE' }
    );
    closeModal('calendarEventModal');
    showToast('Đã xóa sự kiện khỏi Google Calendar.');
    await refreshUnifiedCalendarWeek();
  } catch (err) {
    _showCalFormError(err.message || 'Không thể xóa sự kiện.');
  } finally {
    ttState.deleteConfirmArmed = false;
    if (deleteBtn) {
      deleteBtn.disabled = false;
      deleteBtn.textContent = 'Xóa sự kiện';
    }
  }
}

/* --------------------------------------------------------------------------
   ONBOARDING MODAL (FIRST LOGIN) & PROFILE PREFERENCE CHIPS
   -------------------------------------------------------------------------- */

const ONBOARD_DISMISSED_KEY = 'nole_drl_onboarding_dismissed';

const PREF_FACULTIES = [
  { value: '', label: 'Chưa chọn khoa' },
  { value: 'Khoa Công nghệ Thông tin', label: 'Khoa Công nghệ Thông tin (CNTT)' },
  { value: 'Khoa Toán - Tin học', label: 'Khoa Toán - Tin học' },
  { value: 'Khoa Vật lý - Vật lý Kỹ thuật', label: 'Khoa Vật lý - Vật lý Kỹ thuật' },
  { value: 'Khoa Hóa học', label: 'Khoa Hóa học' },
  { value: 'Khoa Sinh học - Công nghệ Sinh học', label: 'Khoa Sinh học - Công nghệ Sinh học' },
  { value: 'Khoa Điện tử - Viễn thông', label: 'Khoa Điện tử - Viễn thông' },
  { value: 'Khoa Khoa học và Công nghệ Vật liệu', label: 'Khoa KH & CN Vật liệu' },
  { value: 'Khoa Địa chất', label: 'Khoa Địa chất' },
  { value: 'Khoa Môi trường', label: 'Khoa Môi trường' },
  { value: 'Khoa Khoa học Liên ngành', label: 'Khoa Khoa học Liên ngành' },
];

const PREF_COHORTS = [
  { year: 2022, label: 'K22 (2022)' },
  { year: 2023, label: 'K23 (2023)' },
  { year: 2024, label: 'K24 (2024)' },
  { year: 2025, label: 'K25 (2025)' },
  { year: 2026, label: 'K26 (2026)' },
];

const PREF_PROGRAMS = [
  { value: 'de_an', label: 'Đề án (3 học kỳ/năm)' },
  { value: 'dai_tra', label: 'Đại trà (2 học kỳ/năm)' },
];

const PREF_CAMPUSES = [
  {
    id: 'cs1_nvc',
    coord: '10.7629, 106.6822',
    label: 'CS1 · Nguyễn Văn Cừ',
    sub: '227 Nguyễn Văn Cừ, Quận 5',
  },
  {
    id: 'cs2_linhtrung',
    coord: '10.8753, 106.7991',
    label: 'CS2 · Linh Trung',
    sub: 'Khu đô thị ĐHQG, Thủ Đức',
  },
];

const PREF_TOPICS = [
  { value: 'CNTT, AI & Công nghệ số', label: 'CNTT, AI & Công nghệ số' },
  { value: 'Khoa học Tự nhiên & Môi trường', label: 'Khoa học Tự nhiên & Môi trường' },
  { value: 'Học thuật, NCKH & Học bổng', label: 'Học thuật, NCKH & Học bổng' },
  { value: 'Hướng nghiệp, Kỹ năng & Khởi nghiệp', label: 'Hướng nghiệp, Kỹ năng & Khởi nghiệp' },
  { value: 'Tình nguyện, Thiện nguyện & Sức khỏe', label: 'Tình nguyện, Thiện nguyện & Sức khỏe' },
  { value: 'Văn nghệ, Thiết kế & Văn hóa', label: 'Văn nghệ, Thiết kế & Văn hóa' },
  { value: 'Thể thao, Esports & Giải trí', label: 'Thể thao, Esports & Giải trí' },
  { value: 'Ngoại ngữ & Hội nhập quốc tế', label: 'Ngoại ngữ & Hội nhập quốc tế' },
  { value: 'Đoàn – Hội, Chính trị & Pháp luật', label: 'Đoàn – Hội, Chính trị & Pháp luật' },
];

const LEGACY_TOPIC_LABEL_MAP = {
  'AI & Công nghệ': 'CNTT, AI & Công nghệ số',
  'Học thuật & NCKH': 'Học thuật, NCKH & Học bổng',
  'Kỹ năng mềm & Hướng nghiệp': 'Hướng nghiệp, Kỹ năng & Khởi nghiệp',
  'Khởi nghiệp & Đổi mới sáng tạo': 'Hướng nghiệp, Kỹ năng & Khởi nghiệp',
  'Tình nguyện & Cộng đồng': 'Tình nguyện, Thiện nguyện & Sức khỏe',
  'Văn nghệ & Thể thao': 'Văn nghệ, Thiết kế & Văn hóa',
  'Ngoại ngữ & Hội nhập': 'Ngoại ngữ & Hội nhập quốc tế',
  'Công tác Đoàn - Hội': 'Đoàn – Hội, Chính trị & Pháp luật',
};

const PREF_FORMATS = [
  { value: 'Workshop / Tập huấn', label: 'Workshop / Tập huấn' },
  { value: 'Hội thảo / Tọa đàm', label: 'Hội thảo / Tọa đàm' },
  { value: 'Cuộc thi / Hackathon', label: 'Cuộc thi / Hackathon' },
  { value: 'Ngày hội / Tham quan', label: 'Ngày hội / Tham quan' },
  { value: 'Tình nguyện / Hiến máu / CTV', label: 'Tình nguyện / Hiến máu / CTV' },
  { value: 'Online / Trực tuyến', label: 'Online / Trực tuyến' },
];

const LEGACY_FORMAT_LABEL_MAP = {
  Workshop: 'Workshop / Tập huấn',
  'Workshop / Thực hành': 'Workshop / Tập huấn',
  'Hội thảo / Talkshow': 'Hội thảo / Tọa đàm',
  'Chiến dịch tình nguyện': 'Tình nguyện / Hiến máu / CTV',
  'Thể thao / Văn nghệ': 'Ngày hội / Tham quan',
  Online: 'Online / Trực tuyến',
};

// `users.weights` DB order: [w1_gain, w2_fit, w3_interest, w4_urgency]
const PREF_WEIGHT_PRESETS = [
  {
    id: 'balanced',
    label: 'Cân bằng (Khuyên dùng)',
    sub: 'Kết hợp hài hòa giữa điểm ĐRL, sở thích và lịch rảnh.',
    weights: [0.4, 0.2, 0.25, 0.15],
  },
  {
    id: 'need_points',
    label: 'Cần đủ điểm ĐRL',
    sub: 'Ưu tiên hoạt động cộng điểm cao cho các mục đang thiếu.',
    weights: [0.55, 0.15, 0.15, 0.15],
  },
  {
    id: 'interest_first',
    label: 'Ưu tiên sở thích',
    sub: 'Đẩy cao hoạt động đúng gu chủ đề và hình thức bạn chọn.',
    weights: [0.2, 0.2, 0.5, 0.1],
  },
  {
    id: 'exam_week',
    label: 'Ít thời gian / Tuần thi',
    sub: 'Ưu tiên sự kiện Online, gần cơ sở và ít trùng lịch học.',
    weights: [0.25, 0.45, 0.15, 0.15],
  },
];

const WEIGHT_DIMS = [
  { key: 'w1_gain', label: 'Điểm ĐRL' },
  { key: 'w2_interest', label: 'Sở thích' },
  { key: 'w3_fit', label: 'Lịch & Di chuyển' },
  { key: 'w4_urgency', label: 'Độ gấp' },
];
const WEIGHT_RAW_MAX = 999;

function _sanitizeWeightNumber(val) {
  const n = Number(val);
  if (!Number.isFinite(n) || n <= 0) return 0;
  return Math.min(WEIGHT_RAW_MAX, Math.round(n));
}

function _calcWeightTotal(pctObj) {
  return WEIGHT_DIMS.reduce((acc, d) => acc + _sanitizeWeightNumber((pctObj || {})[d.key]), 0);
}

function _roundFloatsTo100(rawByKey) {
  const keys = WEIGHT_DIMS.map((d) => d.key);
  const sum = keys.reduce((acc, k) => acc + Math.max(0, Number(rawByKey[k] || 0)), 0);
  const scaled = {};
  if (sum <= 1e-9) {
    return { w1_gain: 40, w2_interest: 25, w3_fit: 20, w4_urgency: 15 };
  }
  keys.forEach((k) => {
    scaled[k] = (Math.max(0, Number(rawByKey[k] || 0)) / sum) * 100;
  });
  const out = {};
  let intSum = 0;
  keys.forEach((k) => {
    out[k] = Math.floor(scaled[k]);
    intSum += out[k];
  });
  let rem = 100 - intSum;
  const order = [...keys].sort((a, b) => (scaled[b] - out[b]) - (scaled[a] - out[a]));
  let idx = 0;
  while (rem > 0 && idx < order.length * 4) {
    out[order[idx % order.length]] += 1;
    rem -= 1;
    idx += 1;
  }
  return out;
}

function _dbWeightsToPctObj(arr) {
  const w = Array.isArray(arr) ? arr : [0.4, 0.2, 0.25, 0.15];
  // DB order: [w1_gain, w2_fit, w3_interest, w4_urgency]
  return _roundFloatsTo100({
    w1_gain: Number(w[0] ?? 0.4),
    w2_interest: Number(w[2] ?? 0.25),
    w3_fit: Number(w[1] ?? 0.2),
    w4_urgency: Number(w[3] ?? 0.15),
  });
}

function _p4WeightsToPctObj(obj) {
  const o = obj || {};
  return _roundFloatsTo100({
    w1_gain: Number(o.w1_gain ?? 0.4),
    w2_interest: Number(o.w2_interest ?? 0.25),
    w3_fit: Number(o.w3_fit ?? 0.2),
    w4_urgency: Number(o.w4_urgency ?? 0.15),
  });
}

function _pctObjToDbWeights(pctObj) {
  const g = Math.max(0, Number(pctObj.w1_gain || 0)) / 100;
  const f = Math.max(0, Number(pctObj.w3_fit || 0)) / 100;
  const i = Math.max(0, Number(pctObj.w2_interest || 0)) / 100;
  const u = Math.max(0, Number(pctObj.w4_urgency || 0)) / 100;
  const out = [
    Math.round(g * 10000) / 10000,
    Math.round(f * 10000) / 10000,
    Math.round(i * 10000) / 10000,
    Math.round(u * 10000) / 10000,
  ];
  const diff = Math.round((1 - (out[0] + out[1] + out[2] + out[3])) * 10000) / 10000;
  if (diff !== 0) {
    let maxIdx = 0;
    for (let idx = 1; idx < out.length; idx += 1) {
      if (out[idx] > out[maxIdx]) maxIdx = idx;
    }
    out[maxIdx] = Math.round(Math.max(0, out[maxIdx] + diff) * 10000) / 10000;
  }
  return out;
}

function _detectPresetIdFromPctObj(pctObj) {
  if (Math.abs(_calcWeightTotal(pctObj) - 100) > 0.5) return null;
  for (const p of PREF_WEIGHT_PRESETS) {
    const pObj = _dbWeightsToPctObj(p.weights);
    const match = WEIGHT_DIMS.every((d) => Math.abs((pctObj[d.key] || 0) - pObj[d.key]) <= 1);
    if (match) return p.id;
  }
  return null;
}

const DRL_TARGET_MIN = 50;
const DRL_TARGET_MAX = 100;
const DRL_TARGET_MILESTONES = [
  { score: 50, short: 'TB', tier: 'Trung bình' },
  { score: 65, short: 'Khá', tier: 'Khá' },
  { score: 80, short: 'Giỏi', tier: 'Giỏi' },
  { score: 90, short: 'Xuất sắc', tier: 'Xuất sắc' },
  { score: 100, short: 'Tối đa', tier: 'Tối đa' },
];

function _clampDrlTargetScore(raw) {
  const n = Math.round(Number(raw));
  if (!Number.isFinite(n)) return 90;
  return Math.max(DRL_TARGET_MIN, Math.min(DRL_TARGET_MAX, n));
}

function getDrlTargetRecommendation(score) {
  const s = Number(score);
  if (s >= 90) {
    return {
      tier: s >= 100 ? 'Tối đa' : 'Xuất sắc',
      tierKey: 'excellent',
      presetId: 'need_points',
      note: 'Mục tiêu từ 90đ trở lên — gợi ý chế độ Cần đủ điểm ĐRL để tối ưu các tiêu chí còn thiếu.',
    };
  }
  if (s >= 80) {
    return {
      tier: 'Giỏi',
      tierKey: 'good',
      presetId: 'balanced',
      note: 'Mục tiêu mức Giỏi (80–89đ) — gợi ý chế độ Cân bằng giữa điểm ĐRL, sở thích và lịch rảnh.',
    };
  }
  if (s >= 65) {
    return {
      tier: 'Khá',
      tierKey: 'fair',
      presetId: 'interest_first',
      note: 'Mục tiêu mức Khá (65–79đ) — có nhiều dư địa để bật chế độ Ưu tiên sở thích.',
    };
  }
  return {
    tier: 'Trung bình',
    tierKey: 'pass',
    presetId: 'exam_week',
    note: 'Mục tiêu giữ mức Đạt (50–64đ) — gợi ý chế độ Ít thời gian / Tuần thi nhẹ nhàng.',
  };
}

function _snapDrlTargetScore(rawVal) {
  const v = _clampDrlTargetScore(rawVal);
  for (const m of DRL_TARGET_MILESTONES) {
    const radius = m.score === DRL_TARGET_MIN || m.score === DRL_TARGET_MAX ? 1 : 2;
    if (Math.abs(v - m.score) <= radius) {
      return { score: m.score, snapped: true };
    }
  }
  return { score: v, snapped: false };
}

function _initTargetScoreControl(prefix, initialScore, { onChange } = {}) {
  const slider = document.getElementById(`${prefix}TargetScoreSlider`);
  const numInput = document.getElementById(`${prefix}TargetScoreInput`);
  const dotsWrap = document.getElementById(`${prefix}TargetDots`);
  const msRow = document.getElementById(`${prefix}TargetMilestones`);
  const trackWrap = document.getElementById(`${prefix}TargetTrackWrap`);
  const badgeEl = document.getElementById(`${prefix}TargetTierBadge`);
  if (!slider || !numInput) return;

  if (dotsWrap) {
    dotsWrap.innerHTML = DRL_TARGET_MILESTONES.map((m) => {
      const pct = ((m.score - DRL_TARGET_MIN) / (DRL_TARGET_MAX - DRL_TARGET_MIN)) * 100;
      return `<span class="target-dot" data-score="${m.score}" style="left:${pct}%;"></span>`;
    }).join('');
  }

  if (msRow) {
    msRow.innerHTML = DRL_TARGET_MILESTONES.map((m, idx) => {
      const pct = ((m.score - DRL_TARGET_MIN) / (DRL_TARGET_MAX - DRL_TARGET_MIN)) * 100;
      const edgeCls = idx === 0 ? ' is-edge-start' : idx === DRL_TARGET_MILESTONES.length - 1 ? ' is-edge-end' : '';
      return `
        <button type="button" class="target-ms-btn${edgeCls}" data-score="${m.score}" style="left:${pct}%;">
          <span class="target-ms-num">${m.score}</span>
          <span class="target-ms-tag">${escapeHtml(m.short)}</span>
        </button>
      `;
    }).join('');
  }

  let currentScore = _clampDrlTargetScore(initialScore);
  let interactionMode = 'pointer';

  function renderVisual(score, { snapped = false, syncInput = true } = {}) {
    currentScore = _clampDrlTargetScore(score);
    const rec = getDrlTargetRecommendation(currentScore);
    const onMilestone = DRL_TARGET_MILESTONES.some((m) => m.score === currentScore);

    slider.value = String(currentScore);
    if (syncInput) numInput.value = String(currentScore);
    if (trackWrap) trackWrap.classList.toggle('is-snapped', Boolean(snapped || onMilestone));

    if (badgeEl) {
      badgeEl.textContent = rec.tier;
      badgeEl.className = `target-tier-badge tier-${rec.tierKey}`;
    }

    if (trackWrap) {
      const activeSeg = currentScore >= 90 ? 3 : currentScore >= 80 ? 2 : currentScore >= 65 ? 1 : 0;
      trackWrap.querySelectorAll('.target-seg').forEach((seg) => {
        const idx = parseInt(seg.getAttribute('data-seg') || '0', 10);
        const sMin = Number(seg.getAttribute('data-min') || 50);
        const sMax = Number(seg.getAttribute('data-max') || 100);
        const segPct = Math.max(0, Math.min(100, ((currentScore - sMin) / Math.max(1, sMax - sMin)) * 100));
        const innerFill = seg.querySelector('.target-seg-fill');
        if (innerFill) innerFill.style.width = `${segPct}%`;
        seg.classList.toggle('is-active', idx === activeSeg);
        seg.classList.toggle('is-reached', currentScore >= sMax);
      });
    }

    if (dotsWrap) {
      dotsWrap.querySelectorAll('.target-dot').forEach((dot) => {
        const ms = Number(dot.getAttribute('data-score'));
        dot.classList.toggle('is-passed', currentScore >= ms);
        dot.classList.toggle('is-current', currentScore === ms);
      });
    }

    if (msRow) {
      msRow.querySelectorAll('.target-ms-btn').forEach((btn) => {
        const ms = Number(btn.getAttribute('data-score'));
        btn.classList.toggle('is-active', currentScore === ms);
      });
    }
    return rec;
  }

  function commitScore(nextScore, opts = {}) {
    const rec = renderVisual(nextScore, opts);
    if (typeof onChange === 'function') onChange(currentScore, rec);
  }

  slider.onpointerdown = () => {
    interactionMode = 'pointer';
  };
  slider.onkeydown = (e) => {
    if (['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End', 'PageUp', 'PageDown'].includes(e.key)) {
      interactionMode = 'keyboard';
    }
  };
  slider.oninput = () => {
    const raw = Number(slider.value);
    if (interactionMode === 'pointer') {
      const snapped = _snapDrlTargetScore(raw);
      commitScore(snapped.score, { snapped: snapped.snapped });
    } else {
      commitScore(raw, { snapped: false });
    }
  };
  slider.onchange = () => {
    interactionMode = 'pointer';
  };

  numInput.oninput = () => {
    const rawStr = String(numInput.value || '').trim();
    if (!rawStr) return;
    const val = parseInt(rawStr, 10);
    if (Number.isFinite(val) && val >= DRL_TARGET_MIN && val <= DRL_TARGET_MAX) {
      commitScore(val, { snapped: false, syncInput: false });
    }
  };
  const normalizeNumericField = () => {
    const clamped = _clampDrlTargetScore(numInput.value || currentScore);
    commitScore(clamped, { snapped: DRL_TARGET_MILESTONES.some((m) => m.score === clamped), syncInput: true });
  };
  numInput.onblur = normalizeNumericField;
  numInput.onchange = normalizeNumericField;

  if (msRow) {
    msRow.querySelectorAll('.target-ms-btn').forEach((btn) => {
      btn.onclick = () => {
        const ms = Number(btn.getAttribute('data-score'));
        commitScore(ms, { snapped: true, syncInput: true });
      };
    });
  }

  renderVisual(currentScore, { snapped: DRL_TARGET_MILESTONES.some((m) => m.score === currentScore), syncInput: true });
}

const onboardState = {
  step: 1,
  faculty: '',
  startYear: 2025,
  campusCoord: '10.7629, 106.6822',
  topics: new Set(),
  formats: new Set(),
  targetScore: 90,
  presetId: 'need_points',
  presetManuallyPicked: false,
};

function _extractFacultyAndTopics(rawTopics) {
  const facultyValues = new Set(PREF_FACULTIES.map((f) => f.value).filter(Boolean));
  const presetTopicValues = new Set(PREF_TOPICS.map((t) => t.value));
  let detectedFaculty = '';
  const selectedTopics = new Set();
  const customTopics = [];

  (rawTopics || []).forEach((item) => {
    const clean = String(item || '').trim();
    if (!clean) return;
    const mapped = LEGACY_TOPIC_LABEL_MAP[clean] || clean;
    if (!detectedFaculty && facultyValues.has(clean)) {
      detectedFaculty = clean;
    } else if (presetTopicValues.has(mapped)) {
      selectedTopics.add(mapped);
    } else {
      customTopics.push(clean);
    }
  });
  return { faculty: detectedFaculty, selectedTopics, customTopics };
}

function _splitFormats(rawFormats) {
  const presetFormatValues = new Set(PREF_FORMATS.map((f) => f.value));
  const selectedFormats = new Set();
  const customFormats = [];
  (rawFormats || []).forEach((item) => {
    const clean = String(item || '').trim();
    if (!clean) return;
    const mapped = LEGACY_FORMAT_LABEL_MAP[clean] || clean;
    if (presetFormatValues.has(mapped)) {
      selectedFormats.add(mapped);
    } else {
      customFormats.push(clean);
    }
  });
  return { selectedFormats, customFormats };
}

function _renderMultiSelectChips(containerId, items, selectedSet, onToggle) {
  const el = document.getElementById(containerId);
  if (!el) return;
  el.innerHTML = items
    .map((item) => {
      const active = selectedSet.has(item.value);
      return `<button type="button" class="pref-chip${active ? ' is-selected' : ''}" aria-pressed="${active ? 'true' : 'false'}" data-chip-val="${escapeHtml(item.value)}">${escapeHtml(item.label)}</button>`;
    })
    .join('');
  el.querySelectorAll('.pref-chip').forEach((btn) => {
    btn.addEventListener('click', () => {
      const val = btn.getAttribute('data-chip-val') || '';
      if (selectedSet.has(val)) selectedSet.delete(val);
      else selectedSet.add(val);
      btn.classList.toggle('is-selected', selectedSet.has(val));
      btn.setAttribute('aria-pressed', selectedSet.has(val) ? 'true' : 'false');
      if (typeof onToggle === 'function') onToggle(val);
    });
  });
}

// --- Profile Settings Modal (`#settingsProfilePane`) ---
const profileEditState = {
  program: 'de_an',
  topics: new Set(),
  formats: new Set(),
  targetScore: 90,
  baseWeightsPct: { w1_gain: 40, w2_interest: 25, w3_fit: 20, w4_urgency: 15 },
  weightsPct: { w1_gain: 40, w2_interest: 25, w3_fit: 20, w4_urgency: 15 },
  weightsDirty: false,
  weightsEditing: false,
  lastSaveAutoNormalized: false,
  learningSnapshot: null,
};

function _learningMetaTextFromSnapshot(pl) {
  if (!pl) return 'Chưa có tương tác học — đang dùng mức khởi tạo ban đầu.';
  const count = Number(pl.behavior_count || 0);
  return count > 0
    ? `Đã học từ ${count} tương tác gần đây (tự cập nhật theo click / quan tâm / ẩn).`
    : 'Chưa có tương tác mới — đang dùng trọng số khởi tạo ban đầu.';
}

function _renderSettingsWeightControls({ skipSliderRebuild = false } = {}) {
  const pct = profileEditState.weightsPct || { w1_gain: 40, w2_interest: 25, w3_fit: 20, w4_urgency: 15 };
  const matchedPresetId = _detectPresetIdFromPctObj(pct);
  const recPresetId = getDrlTargetRecommendation(profileEditState.targetScore).presetId;

  const badgeEl = document.getElementById('setWeightModeBadge');
  if (badgeEl) {
    const matchedPreset = PREF_WEIGHT_PRESETS.find((p) => p.id === matchedPresetId);
    const shortName = matchedPreset
      ? matchedPreset.label.replace(/\s*\(Khuyên dùng\)/, '')
      : 'Tùy chỉnh';
    badgeEl.textContent = profileEditState.weightsDirty ? `${shortName} · Chưa lưu` : shortName;
    badgeEl.classList.toggle('is-dirty', Boolean(profileEditState.weightsDirty));
  }

  const gridPresetEl = document.getElementById('setWeightPresetGrid');
  if (gridPresetEl) {
    gridPresetEl.innerHTML = PREF_WEIGHT_PRESETS.map((p) => {
      const pObj = _dbWeightsToPctObj(p.weights);
      const isSelected = matchedPresetId === p.id;
      const isRec = recPresetId === p.id;
      const summaryLine = `${pObj.w1_gain}/${pObj.w2_interest}/${pObj.w3_fit}/${pObj.w4_urgency}`;
      return `
        <button type="button" class="settings-preset-pill${isSelected ? ' is-selected' : ''}${isRec ? ' is-recommended' : ''}"
          role="radio" aria-checked="${isSelected ? 'true' : 'false'}" data-set-preset="${escapeHtml(p.id)}">
          <div class="settings-preset-pill-top">
            <span class="settings-preset-pill-name">${escapeHtml(p.label.replace(/\s*\(Khuyên dùng\)/, ''))}</span>
            ${isRec ? '<span class="settings-preset-rec-tag">Gợi ý</span>' : ''}
          </div>
          <span class="settings-preset-pill-meta">ĐRL·Thích·Lịch·Gấp: ${summaryLine}</span>
        </button>
      `;
    }).join('');
    gridPresetEl.querySelectorAll('.settings-preset-pill').forEach((btn) => {
      btn.onclick = () => {
        const pid = btn.getAttribute('data-set-preset');
        const found = PREF_WEIGHT_PRESETS.find((p) => p.id === pid);
        if (!found) return;
        profileEditState.weightsPct = _dbWeightsToPctObj(found.weights);
        profileEditState.weightsDirty = true;
        _renderSettingsWeightControls();
      };
    });
  }

  const rawPct = profileEditState.weightsPct || { w1_gain: 40, w2_interest: 25, w3_fit: 20, w4_urgency: 15 };
  const totalPct = _calcWeightTotal(rawPct);
  const previewPct = totalPct > 0 ? _roundFloatsTo100(rawPct) : rawPct;
  const needsBalance = totalPct !== 100;

  const metaEl = document.getElementById('settingsLearningMeta');
  if (metaEl) {
    if (profileEditState.weightsDirty) {
      metaEl.textContent = totalPct <= 0
        ? 'Tổng trọng số đang là 0% — hãy nhập ít nhất một tiêu chí > 0%.'
        : needsBalance
          ? `Tổng đang là ${totalPct}% — bấm "Lưu thiết lập" sẽ tự tinh chỉnh về 100%.`
          : 'Đang xem trước bộ trọng số mới — bấm "Lưu thiết lập" để áp dụng.';
    } else {
      metaEl.textContent = _learningMetaTextFromSnapshot(profileEditState.learningSnapshot);
    }
  }

  const tilesEl = document.getElementById('settingsLearningWeights');
  if (tilesEl) {
    const pl = profileEditState.learningSnapshot;
    const useSnapshot = !profileEditState.weightsDirty && pl && pl.current_weights;
    tilesEl.innerHTML = WEIGHT_DIMS.map((d) => {
      if (useSnapshot) {
        const curPct = Math.round(Number(pl.current_weights[d.key] || 0) * 100);
        const declPct = Math.round(Number((pl.declared_weights || {})[d.key] || 0) * 100);
        const delta = curPct - declPct;
        const deltaHtml =
          delta !== 0
            ? `<span class="learning-weight-diff">(${delta > 0 ? '+' : ''}${delta}%)</span>`
            : '';
        return `
          <div class="learning-weight-item">
            <span>${escapeHtml(d.label)}</span>
            <span><span class="learning-weight-val">${curPct}%</span>${deltaHtml}</span>
          </div>
        `;
      }
      const valPct = totalPct > 0
        ? Math.round(Number(previewPct[d.key] || 0))
        : _sanitizeWeightNumber(rawPct[d.key]);
      const previewTag = profileEditState.weightsDirty
        ? `<span class="learning-weight-diff is-preview">${totalPct > 0 && needsBalance ? '(Sau lưu)' : '(Mới)'}</span>`
        : '';
      return `
        <div class="learning-weight-item">
          <span>${escapeHtml(d.label)}</span>
          <span><span class="learning-weight-val">${totalPct > 0 && needsBalance ? '~' : ''}${valPct}%</span>${previewTag}</span>
        </div>
      `;
    }).join('');
  }

  const boxEl = document.getElementById('setCustomWeightsDetails');
  if (boxEl) {
    boxEl.classList.toggle('is-editing', Boolean(profileEditState.weightsEditing));
  }
  const bodyEl = document.getElementById('setCustomWeightsBody');
  if (bodyEl) {
    bodyEl.hidden = !profileEditState.weightsEditing;
  }
  const editBtn = document.getElementById('setWeightsEditBtn');
  if (editBtn) {
    editBtn.textContent = profileEditState.weightsEditing ? 'Thu gọn' : 'Sửa';
    editBtn.setAttribute('aria-expanded', profileEditState.weightsEditing ? 'true' : 'false');
  }

  const slidersWrap = document.getElementById('setCustomWeightSliders');
  if (slidersWrap) {
    const _applyWeightInput = (key, rawVal, { fromSlider = false } = {}) => {
      const nextVal = _sanitizeWeightNumber(rawVal);
      profileEditState.weightsPct = {
        ...profileEditState.weightsPct,
        [key]: nextVal,
      };
      profileEditState.weightsDirty = true;
      const numInp = document.getElementById(`setWeightInput_${key}`);
      if (numInp && fromSlider) {
        numInp.value = String(nextVal);
      }
      const sldInp = document.getElementById(`setWeightSlider_${key}`);
      if (sldInp && !fromSlider) {
        sldInp.value = String(Math.min(100, nextVal));
      }
      _renderSettingsWeightControls({ skipSliderRebuild: true });
    };

    if (!skipSliderRebuild || slidersWrap.children.length !== WEIGHT_DIMS.length) {
      slidersWrap.innerHTML = WEIGHT_DIMS.map((d) => {
        const v = _sanitizeWeightNumber(rawPct[d.key]);
        const sliderV = Math.min(100, v);
        const normV = Math.round(Number(previewPct[d.key] || 0));
        const showPreview = totalPct > 0 && needsBalance;
        return `
          <div class="custom-weight-row" data-weight-key="${d.key}">
            <div class="custom-weight-row-head">
              <label for="setWeightInput_${d.key}" class="custom-weight-row-label">${escapeHtml(d.label)}</label>
              <div class="custom-weight-row-controls">
                <span id="setWeightPreview_${d.key}" class="custom-weight-preview"${showPreview ? '' : ' hidden'}>→ ${normV}%</span>
                <div class="custom-weight-num-wrap">
                  <input id="setWeightInput_${d.key}" class="custom-weight-num-input" type="number"
                    inputmode="numeric" min="0" max="${WEIGHT_RAW_MAX}" step="1" value="${v}"
                    aria-label="Trọng số ${escapeHtml(d.label)} (%)" />
                  <span class="custom-weight-num-unit">%</span>
                </div>
              </div>
            </div>
            <input id="setWeightSlider_${d.key}" class="custom-weight-slider" type="range"
              min="0" max="100" step="1" value="${sliderV}"
              aria-label="Thanh kéo ${escapeHtml(d.label)}" />
          </div>
        `;
      }).join('');
      WEIGHT_DIMS.forEach((d) => {
        const numInp = document.getElementById(`setWeightInput_${d.key}`);
        if (numInp) {
          numInp.oninput = () => {
            if (numInp.value.trim() === '') {
              profileEditState.weightsPct = {
                ...profileEditState.weightsPct,
                [d.key]: 0,
              };
              profileEditState.weightsDirty = true;
              const sldInp = document.getElementById(`setWeightSlider_${d.key}`);
              if (sldInp) sldInp.value = '0';
              _renderSettingsWeightControls({ skipSliderRebuild: true });
              return;
            }
            _applyWeightInput(d.key, numInp.value, { fromSlider: false });
          };
          numInp.onblur = () => {
            const cleaned = _sanitizeWeightNumber(profileEditState.weightsPct?.[d.key]);
            if (numInp.value !== String(cleaned)) {
              numInp.value = String(cleaned);
            }
          };
        }
        const sldInp = document.getElementById(`setWeightSlider_${d.key}`);
        if (sldInp) {
          sldInp.oninput = () => _applyWeightInput(d.key, sldInp.value, { fromSlider: true });
        }
      });
    } else {
      const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
      WEIGHT_DIMS.forEach((d) => {
        const v = _sanitizeWeightNumber(rawPct[d.key]);
        const sliderV = Math.min(100, v);
        const normV = Math.round(Number(previewPct[d.key] || 0));
        const showPreview = totalPct > 0 && needsBalance;

        const numInp = document.getElementById(`setWeightInput_${d.key}`);
        if (numInp && activeEl !== numInp && Number(numInp.value) !== v) {
          numInp.value = String(v);
        }
        const sldInp = document.getElementById(`setWeightSlider_${d.key}`);
        if (sldInp && Number(sldInp.value) !== sliderV) {
          sldInp.value = String(sliderV);
        }
        const prevEl = document.getElementById(`setWeightPreview_${d.key}`);
        if (prevEl) {
          prevEl.hidden = !showPreview;
          if (showPreview) prevEl.textContent = `→ ${normV}%`;
        }
      });
    }
  }

  const sumEl = document.getElementById('setCustomWeightsSum');
  if (sumEl) {
    sumEl.textContent = `Tổng: ${totalPct}%`;
    sumEl.classList.toggle('is-invalid', totalPct <= 0);
    sumEl.classList.toggle('is-unbalanced', totalPct > 0 && needsBalance);
  }
  const noteEl = document.getElementById('setCustomWeightsNote');
  if (noteEl) {
    if (totalPct <= 0) {
      noteEl.textContent = 'Tổng đang bằng 0% — cần ít nhất 1 tiêu chí lớn hơn 0%.';
    } else if (needsBalance) {
      const diff = totalPct - 100;
      const diffTxt = diff > 0 ? `Đang dư +${diff}%` : `Đang thiếu ${Math.abs(diff)}%`;
      noteEl.textContent = `${diffTxt} — khi bấm "Lưu thiết lập", hệ thống sẽ tự tinh chỉnh về 100%.`;
    } else {
      noteEl.textContent = 'Tổng đã cân bằng 100%. Bạn có thể nhập tự do bất kỳ tiêu chí nào.';
    }
    noteEl.classList.toggle('is-invalid', totalPct <= 0);
    noteEl.classList.toggle('is-unbalanced', totalPct > 0 && needsBalance);
  }
  const normBtn = document.getElementById('setWeightsNormalizeBtn');
  if (normBtn) {
    normBtn.hidden = !(totalPct > 0 && needsBalance);
  }
  const revertBtn = document.getElementById('setWeightsRevertBtn');
  if (revertBtn) {
    revertBtn.hidden = !profileEditState.weightsDirty;
  }
}

function toggleSettingsWeightEdit() {
  profileEditState.weightsEditing = !profileEditState.weightsEditing;
  _renderSettingsWeightControls();
  if (profileEditState.weightsEditing) {
    const firstInput = document.getElementById(`setWeightInput_${WEIGHT_DIMS[0].key}`);
    if (firstInput && typeof firstInput.focus === 'function') {
      firstInput.focus();
      if (typeof firstInput.select === 'function') firstInput.select();
    }
  }
}

function normalizeSettingsWeightsNow() {
  const totalPct = _calcWeightTotal(profileEditState.weightsPct);
  if (totalPct <= 0) {
    showToast('Vui lòng nhập ít nhất một trọng số lớn hơn 0%.');
    return;
  }
  profileEditState.weightsPct = _roundFloatsTo100(profileEditState.weightsPct);
  profileEditState.weightsDirty = true;
  _renderSettingsWeightControls();
}

function revertSettingsWeightEdits() {
  profileEditState.weightsPct = { ...profileEditState.baseWeightsPct };
  profileEditState.weightsDirty = false;
  profileEditState.weightsEditing = false;
  _renderSettingsWeightControls();
}

function hydrateProfileSettingsForm(u) {
  const uInp = document.getElementById('setUsernameInput');
  if (uInp) uInp.value = u.username || '';

  const { faculty, selectedTopics, customTopics } = _extractFacultyAndTopics(u.preferred_topics);
  const { selectedFormats, customFormats } = _splitFormats(u.preferred_formats);
  profileEditState.topics = selectedTopics;
  profileEditState.formats = selectedFormats;

  const facSel = document.getElementById('setFacultySelect');
  if (facSel) {
    facSel.innerHTML = PREF_FACULTIES.map(
      (f) => `<option value="${escapeHtml(f.value)}"${f.value === faculty ? ' selected' : ''}>${escapeHtml(f.label)}</option>`
    ).join('');
  }

  const yrSel = document.getElementById('setStartYearSelect');
  const currentYear = Number(u.start_year) || 2025;
  if (yrSel) {
    const years = PREF_COHORTS.map((c) => c.year);
    if (!years.includes(currentYear)) years.push(currentYear);
    years.sort((a, b) => b - a);
    yrSel.innerHTML = years
      .map((y) => `<option value="${y}"${y === currentYear ? ' selected' : ''}>K${String(y).slice(-2)} (${y})</option>`)
      .join('');
  }

  profileEditState.program = _normalizeUserProgram(u.program);
  const progWrap = document.getElementById('setProgramBtns');
  if (progWrap) {
    progWrap.innerHTML = PREF_PROGRAMS.map((p) => {
      const active = profileEditState.program === p.value;
      return `<button type="button" class="pref-chip${active ? ' is-selected' : ''}" role="radio" aria-checked="${active ? 'true' : 'false'}" data-program="${escapeHtml(p.value)}">${escapeHtml(p.label)}</button>`;
    }).join('');
    progWrap.querySelectorAll('.pref-chip').forEach((btn) => {
      btn.addEventListener('click', () => {
        profileEditState.program = _normalizeUserProgram(btn.getAttribute('data-program'));
        progWrap.querySelectorAll('.pref-chip').forEach((b) => {
          const isSel = b === btn;
          b.classList.toggle('is-selected', isSel);
          b.setAttribute('aria-checked', isSel ? 'true' : 'false');
        });
      });
    });
  }

  const coordInp = document.getElementById('setCoordInput');
  const currentCoord = String(u.default_coordinate || '').trim();
  if (coordInp) coordInp.value = currentCoord;

  const campusWrap = document.getElementById('setCampusQuickBtns');
  if (campusWrap) {
    campusWrap.innerHTML = PREF_CAMPUSES.map((c) => {
      const active = currentCoord === c.coord;
      return `<button type="button" class="pref-chip${active ? ' is-selected' : ''}" data-coord="${escapeHtml(c.coord)}">${escapeHtml(c.label)}</button>`;
    }).join('');
    campusWrap.querySelectorAll('.pref-chip').forEach((btn) => {
      btn.addEventListener('click', () => {
        const coord = btn.getAttribute('data-coord') || '';
        if (coordInp) coordInp.value = coord;
        campusWrap.querySelectorAll('.pref-chip').forEach((b) => {
          b.classList.toggle('is-selected', b === btn);
        });
      });
    });
  }

  _renderMultiSelectChips('setTopicsChips', PREF_TOPICS, profileEditState.topics);
  _renderMultiSelectChips('setFormatsChips', PREF_FORMATS, profileEditState.formats);

  const customTopicInp = document.getElementById('setTopicsCustomInput');
  if (customTopicInp) customTopicInp.value = customTopics.join(', ');
  const customFmtInp = document.getElementById('setFormatsCustomInput');
  if (customFmtInp) customFmtInp.value = customFormats.join(', ');

  const initWeights = _dbWeightsToPctObj(u.weights || [0.4, 0.2, 0.25, 0.15]);
  profileEditState.baseWeightsPct = { ...initWeights };
  profileEditState.weightsPct = { ...initWeights };
  profileEditState.weightsDirty = false;
  profileEditState.weightsEditing = false;
  profileEditState.lastSaveAutoNormalized = false;
  profileEditState.learningSnapshot = null;

  profileEditState.targetScore = _clampDrlTargetScore(
    u.target_score ?? state.dashboard?.summary?.target_score ?? 90
  );
  _initTargetScoreControl('set', profileEditState.targetScore, {
    onChange: (score) => {
      profileEditState.targetScore = score;
      _renderSettingsWeightControls({ skipSliderRebuild: true });
    },
  });
  _renderSettingsWeightControls();
}

function _readSelectedChipsFromDom(containerId) {
  const el = document.getElementById(containerId);
  if (!el) return [];
  return Array.from(el.querySelectorAll('.pref-chip.is-selected'))
    .map((btn) => (btn.getAttribute('data-chip-val') || '').trim())
    .filter(Boolean);
}

function collectProfileSettingsPayload() {
  const usernameEl = document.getElementById('setUsernameInput');
  const username = usernameEl ? usernameEl.value.trim() : '';
  if (!username) {
    throw new Error('Vui lòng nhập tên người dùng.');
  }

  const faculty = (document.getElementById('setFacultySelect')?.value || '').trim();
  const startYearRaw = parseInt(document.getElementById('setStartYearSelect')?.value || '', 10);
  const default_coordinate = (document.getElementById('setCoordInput')?.value || '').trim();

  const domTopics = _readSelectedChipsFromDom('setTopicsChips');
  const extraTopics = (document.getElementById('setTopicsCustomInput')?.value || '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  const preferred_topics = Array.from(
    new Set([...(faculty ? [faculty] : []), ...domTopics, ...extraTopics])
  );

  const domFormats = _readSelectedChipsFromDom('setFormatsChips');
  const extraFormats = (document.getElementById('setFormatsCustomInput')?.value || '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  const preferred_formats = Array.from(new Set([...domFormats, ...extraFormats]));

  const payload = {
    username,
    faculty: faculty || '',
    program: _normalizeUserProgram(profileEditState.program),
    default_coordinate,
    preferred_topics,
    preferred_formats,
    target_score: _clampDrlTargetScore(profileEditState.targetScore),
  };
  profileEditState.lastSaveAutoNormalized = false;
  if (profileEditState.weightsDirty) {
    const rawPct = profileEditState.weightsPct || {};
    const totalPct = _calcWeightTotal(rawPct);
    if (totalPct <= 0) {
      throw new Error('Tổng trọng số phải lớn hơn 0% để hệ thống tự tinh chỉnh về 100%.');
    }
    const normalizedPct = _roundFloatsTo100(rawPct);
    profileEditState.lastSaveAutoNormalized = totalPct !== 100;
    profileEditState.weightsPct = normalizedPct;
    _renderSettingsWeightControls();
    payload.weights = _pctObjToDbWeights(normalizedPct);
  }
  if (Number.isFinite(startYearRaw) && startYearRaw >= 2000 && startYearRaw <= 2100) {
    payload.start_year = startYearRaw;
  }
  return payload;
}

// --- First-Login Onboarding Modal (`#onboardingModal`) ---

function maybeOpenFirstLoginOnboarding() {
  const u = state.dashboard?.user;
  if (!u) return;
  if (sessionStorage.getItem(ONBOARD_DISMISSED_KEY) === '1') return;
  const hasTopics = Array.isArray(u.preferred_topics) && u.preferred_topics.length > 0;
  const hasFormats = Array.isArray(u.preferred_formats) && u.preferred_formats.length > 0;
  if (hasTopics || hasFormats) return;
  openOnboardingModal();
}

function openOnboardingModal() {
  const modal = document.getElementById('onboardingModal');
  if (!modal) return;
  const u = state.dashboard?.user || {};
  const { faculty, selectedTopics, customTopics } = _extractFacultyAndTopics(u.preferred_topics);
  const { selectedFormats, customFormats } = _splitFormats(u.preferred_formats);

  onboardState.step = 1;
  onboardState.faculty = faculty;
  onboardState.startYear = Number(u.start_year) || 2025;
  onboardState.program = _normalizeUserProgram(u.program);
  onboardState.campusCoord = String(u.default_coordinate || '').trim() || PREF_CAMPUSES[0].coord;
  onboardState.topics = selectedTopics;
  onboardState.formats = selectedFormats;
  onboardState.targetScore = _clampDrlTargetScore(
    u.target_score ?? state.dashboard?.summary?.target_score ?? 90
  );
  onboardState.presetManuallyPicked = false;
  onboardState.presetId = getDrlTargetRecommendation(onboardState.targetScore).presetId;

  const obCustomTopicsInp = document.getElementById('obTopicsCustomInput');
  if (obCustomTopicsInp) obCustomTopicsInp.value = customTopics.join(', ');
  const obCustomFormatsInp = document.getElementById('obFormatsCustomInput');
  if (obCustomFormatsInp) obCustomFormatsInp.value = customFormats.join(', ');

  const facSel = document.getElementById('obFacultySelect');
  if (facSel) {
    facSel.innerHTML = PREF_FACULTIES.map(
      (f) => `<option value="${escapeHtml(f.value)}"${f.value === onboardState.faculty ? ' selected' : ''}>${escapeHtml(f.label)}</option>`
    ).join('');
    facSel.onchange = () => {
      onboardState.faculty = facSel.value;
    };
  }

  _renderOnboardCohortChips();
  _renderOnboardProgramBtns();
  _renderOnboardCampusCards();
  _renderMultiSelectChips('obTopicsChips', PREF_TOPICS, onboardState.topics);
  _renderMultiSelectChips('obFormatsChips', PREF_FORMATS, onboardState.formats);
  _initTargetScoreControl('ob', onboardState.targetScore, {
    onChange: (score, rec) => {
      onboardState.targetScore = score;
      if (!onboardState.presetManuallyPicked) {
        onboardState.presetId = rec.presetId;
      }
      _renderOnboardPresetCards();
    },
  });
  _renderOnboardPresetCards();
  _syncOnboardStepUi();

  modal.hidden = false;
}

function _renderOnboardCohortChips() {
  const el = document.getElementById('obCohortChips');
  if (!el) return;
  el.innerHTML = PREF_COHORTS.map((c) => {
    const active = onboardState.startYear === c.year;
    return `<button type="button" class="pref-chip${active ? ' is-selected' : ''}" role="radio" aria-checked="${active ? 'true' : 'false'}" data-year="${c.year}">${escapeHtml(c.label)}</button>`;
  }).join('');
  el.querySelectorAll('.pref-chip').forEach((btn) => {
    btn.addEventListener('click', () => {
      onboardState.startYear = parseInt(btn.getAttribute('data-year') || '2025', 10);
      _renderOnboardCohortChips();
    });
  });
}

function _renderOnboardProgramBtns() {
  const el = document.getElementById('obProgramBtns');
  if (!el) return;
  const currentProg = _normalizeUserProgram(onboardState.program);
  el.innerHTML = PREF_PROGRAMS.map((p) => {
    const active = currentProg === p.value;
    return `<button type="button" class="pref-chip${active ? ' is-selected' : ''}" role="radio" aria-checked="${active ? 'true' : 'false'}" data-program="${escapeHtml(p.value)}">${escapeHtml(p.label)}</button>`;
  }).join('');
  el.querySelectorAll('.pref-chip').forEach((btn) => {
    btn.addEventListener('click', () => {
      onboardState.program = _normalizeUserProgram(btn.getAttribute('data-program'));
      _renderOnboardProgramBtns();
    });
  });
}

function _renderOnboardCampusCards() {
  const el = document.getElementById('obCampusCards');
  if (!el) return;
  el.innerHTML = PREF_CAMPUSES.map((c) => {
    const active = onboardState.campusCoord === c.coord;
    return `
      <button type="button" class="onboard-choice-card${active ? ' is-selected' : ''}" role="radio"
        aria-checked="${active ? 'true' : 'false'}" data-coord="${escapeHtml(c.coord)}">
        <span class="onboard-choice-title">${escapeHtml(c.label)}</span>
        <span class="onboard-choice-sub">${escapeHtml(c.sub)}</span>
      </button>
    `;
  }).join('');
  el.querySelectorAll('.onboard-choice-card').forEach((btn) => {
    btn.addEventListener('click', () => {
      onboardState.campusCoord = btn.getAttribute('data-coord') || PREF_CAMPUSES[0].coord;
      _renderOnboardCampusCards();
    });
  });
}

function _renderOnboardPresetCards() {
  const el = document.getElementById('obPresetCards');
  if (!el) return;
  const rec = getDrlTargetRecommendation(onboardState.targetScore);
  const noteEl = document.getElementById('obTargetSuggestNote');
  if (noteEl) {
    noteEl.textContent = rec.note;
  }

  el.innerHTML = PREF_WEIGHT_PRESETS.map((p) => {
    const active = onboardState.presetId === p.id;
    const isRecommended = rec.presetId === p.id;
    return `
      <button type="button" class="onboard-choice-card${active ? ' is-selected' : ''}${isRecommended ? ' is-recommended' : ''}" role="radio"
        aria-checked="${active ? 'true' : 'false'}" data-preset="${escapeHtml(p.id)}">
        <div class="onboard-choice-head">
          <span class="onboard-choice-title">${escapeHtml(p.label)}</span>
          ${isRecommended ? `<span class="onboard-rec-badge">Gợi ý · ${onboardState.targetScore}đ</span>` : ''}
        </div>
        <span class="onboard-choice-sub">${escapeHtml(p.sub)}</span>
      </button>
    `;
  }).join('');
  el.querySelectorAll('.onboard-choice-card').forEach((btn) => {
    btn.addEventListener('click', () => {
      onboardState.presetId = btn.getAttribute('data-preset') || 'balanced';
      onboardState.presetManuallyPicked = true;
      _renderOnboardPresetCards();
    });
  });
}

function _syncOnboardStepUi() {
  const s = onboardState.step;
  [1, 2, 3].forEach((n) => {
    const pane = document.getElementById(`onboardStep${n}`);
    if (pane) pane.hidden = n !== s;
    const dot = document.getElementById(`onboardStepDot${n}`);
    if (dot) {
      dot.classList.toggle('is-active', n === s);
      dot.classList.toggle('is-done', n < s);
    }
  });
  const secBtn = document.getElementById('onboardSecondaryBtn');
  const priBtn = document.getElementById('onboardPrimaryBtn');
  if (secBtn) secBtn.textContent = s === 1 ? 'Để sau' : '← Quay lại';
  if (priBtn) priBtn.textContent = s === 3 ? 'Hoàn tất & Cá nhân hóa' : 'Tiếp tục →';
}

function dismissOnboardingModal() {
  try {
    sessionStorage.setItem(ONBOARD_DISMISSED_KEY, '1');
  } catch (_) { }
  closeModal('onboardingModal');
}

function onboardSecondaryAction() {
  if (onboardState.step > 1) {
    onboardState.step -= 1;
    _syncOnboardStepUi();
  } else {
    dismissOnboardingModal();
  }
}

async function onboardPrimaryAction() {
  if (onboardState.step < 3) {
    onboardState.step += 1;
    _syncOnboardStepUi();
    return;
  }

  const priBtn = document.getElementById('onboardPrimaryBtn');
  if (priBtn) {
    priBtn.disabled = true;
    priBtn.textContent = 'Đang lưu...';
  }

  try {
    const preset = PREF_WEIGHT_PRESETS.find((p) => p.id === onboardState.presetId) || PREF_WEIGHT_PRESETS[0];
    const facultyVal = (document.getElementById('obFacultySelect')?.value || onboardState.faculty || '').trim();
    const domTopics = _readSelectedChipsFromDom('obTopicsChips');
    const domFormats = _readSelectedChipsFromDom('obFormatsChips');
    const extraTopics = (document.getElementById('obTopicsCustomInput')?.value || '')
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
    const extraFormats = (document.getElementById('obFormatsCustomInput')?.value || '')
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
    const preferred_topics = Array.from(
      new Set([...(facultyVal ? [facultyVal] : []), ...domTopics, ...extraTopics])
    );
    const preferred_formats = Array.from(new Set([...domFormats, ...extraFormats]));

    const dash = await apiJson('/api/client/profile', {
      method: 'PATCH',
      body: JSON.stringify({
        start_year: onboardState.startYear,
        faculty: facultyVal || '',
        program: _normalizeUserProgram(onboardState.program),
        default_coordinate: onboardState.campusCoord,
        preferred_topics,
        preferred_formats,
        target_score: _clampDrlTargetScore(onboardState.targetScore),
        weights: preset.weights,
      }),
    });
    applyDashboardPayload(dash);
    dismissOnboardingModal();
    if (state.activeTab === 'discover') {
      await loadDiscoverEvents();
    } else if (state.activeTab === 'recommend') {
      await loadRecommendMmr({ force: true });
    } else if (state.activeTab === 'timetable') {
      if (recState.plannerPayload) {
        await loadWeeklyPlan();
      } else {
        await previewPlannerWeek();
      }
    }
    showToast('Đã lưu sở thích! Gợi ý hoạt động đã được cá nhân hóa cho bạn.');
  } catch (err) {
    showToast(err.message || 'Không thể lưu thiết lập sở thích.');
  } finally {
    if (priBtn) {
      priBtn.disabled = false;
      priBtn.textContent = 'Hoàn tất & Cá nhân hóa';
    }
  }
}

/* --------------------------------------------------------------------------
   P4 Behavior Adaptation Hooks (Silent Click, Dismiss + Reason, Learning Reset)
   -------------------------------------------------------------------------- */

function _extractScoreComponentsForBehavior(ev) {
  const eid = Number(ev?.event_id);
  const recEv = Number.isFinite(eid) ? recState.eventIndex.get(eid) : null;
  const src = ev && (ev.gain != null || ev.fit != null || ev.interested != null || ev.interest != null || ev.urgency != null)
    ? ev
    : recEv;
  if (!src) return null;
  const g = src.gain;
  const i = src.interested ?? src.interest;
  const f = src.fit;
  const u = src.urgency;
  if (g == null && i == null && f == null && u == null) return null;
  return {
    gain: Number(g ?? 0.5),
    interest: Number(i ?? 0.5),
    fit: Number(f ?? 0.5),
    urgency: Number(u ?? 0.2),
  };
}

function trackClientBehavior(eventId, action, ev = null, dismissReason = null) {
  const payload = {
    event_id: `db_${Number(eventId)}`,
    action,
    dismiss_reason: dismissReason || null,
    score_components: _extractScoreComponentsForBehavior(ev),
    event_title: ev?.title || null,
    dedup: true,
  };
  return apiJson('/api/client/behavior', {
    method: 'POST',
    body: JSON.stringify(payload),
  }).catch(() => null);
}

function openDismissConfirmModal(event, eventId) {
  if (event) event.stopPropagation();
  const eid = Number(eventId);
  const { ev, subEntry } = findEventAndSubscription(eid);
  state.pendingDismissEventId = eid;
  state.pendingDismissReason = null;

  const modal = document.getElementById('dismissConfirmModal');
  if (!modal) {
    dismissDiscoverEvent(null, eid, null);
    return;
  }
  const titleEl = document.getElementById('dismissModalEventName');
  if (titleEl) {
    titleEl.textContent = ev?.title || `Hoạt động #${eid}`;
  }
  const descEl = document.getElementById('dismissModalDesc');
  if (descEl) {
    const st = _normalizeSubStatus(subEntry?.status || ev?.subscription?.status);
    if (st === 'registered' || st === 'in_progress') {
      descEl.textContent =
        'Bạn đang ở trạng thái Đã đăng ký hoạt động này. Xác nhận ẩn sẽ chỉ ẩn thẻ khỏi trang Khám phá (không hủy đăng ký của bạn).';
    } else if (st === 'interested') {
      descEl.textContent =
        'Bạn đang quan tâm hoạt động này. Xác nhận ẩn sẽ chỉ ẩn thẻ khỏi trang Khám phá (không bỏ quan tâm hoạt động).';
    } else {
      descEl.textContent = 'Bạn có chắc chắn muốn ẩn hoạt động này khỏi trang Khám phá không?';
    }
  }
  document.querySelectorAll('#dismissModalReasonChips .dismiss-reason-chip').forEach((btn) => {
    btn.classList.remove('active');
    btn.setAttribute('aria-pressed', 'false');
  });
  modal.hidden = false;
}

function selectDismissModalReason(btn, reason) {
  const isSame = state.pendingDismissReason === reason;
  state.pendingDismissReason = isSame ? null : reason;
  document.querySelectorAll('#dismissModalReasonChips .dismiss-reason-chip').forEach((el) => {
    const active = !isSame && el === btn;
    el.classList.toggle('active', active);
    el.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
}

async function confirmDismissEvent() {
  const eid = Number(state.pendingDismissEventId);
  if (!eid) {
    closeModal('dismissConfirmModal');
    return;
  }
  const reason = state.pendingDismissReason || null;
  const confirmBtn = document.getElementById('dismissConfirmBtn');
  if (confirmBtn) confirmBtn.disabled = true;
  try {
    await dismissDiscoverEvent(null, eid, reason);
    closeModal('dismissConfirmModal');
  } finally {
    if (confirmBtn) confirmBtn.disabled = false;
    state.pendingDismissEventId = null;
    state.pendingDismissReason = null;
  }
}

function toggleDismissReasonBar(event, eventId) {
  openDismissConfirmModal(event, eventId);
}

async function dismissDiscoverEvent(event, eventId, reason) {
  if (event) event.stopPropagation();
  const eid = Number(eventId);
  const ev = state.allEvents.find((item) => Number(item.event_id) === eid) || null;
  try {
    await apiJson('/api/client/behavior', {
      method: 'POST',
      body: JSON.stringify({
        event_id: `db_${eid}`,
        action: 'dismiss',
        dismiss_reason: reason || null,
        score_components: _extractScoreComponentsForBehavior(ev),
        event_title: ev?.title || null,
        dedup: true,
      }),
    });
    state.allEvents = state.allEvents.filter((item) => Number(item.event_id) !== eid);
    state.filteredEvents = state.filteredEvents.filter((item) => Number(item.event_id) !== eid);
    state.hiddenLoaded = false;
    if (state.dashboard) {
      const prev = Array.isArray(state.dashboard.hidden_event_ids) ? state.dashboard.hidden_event_ids : [];
      if (!prev.some((id) => Number(id) === eid)) {
        state.dashboard.hidden_event_ids = [...prev, eid];
      }
    }
    updateHiddenNavBadge();
    recState.dirty = true;
    invalidateDiscoverCache();
    renderDiscoverFeed();
    showToast('Đã ẩn hoạt động và cập nhật sở thích gợi ý của bạn.');
  } catch (err) {
    showToast(err.message || 'Không thể ghi nhận phản hồi.');
  }
}

async function loadSettingsLearningSummary() {
  const metaEl = document.getElementById('settingsLearningMeta');
  const gridEl = document.getElementById('settingsLearningWeights');
  const resetBtn = document.getElementById('settingsResetLearningBtn');
  if (!metaEl || !gridEl) return;

  if (!profileEditState.weightsDirty) {
    metaEl.textContent = 'Đang tải trạng thái học thích nghi...';
  }
  setContainerLoading(gridEl, true, 'Đang tải...', { compact: true });
  try {
    const res = await apiJson('/api/client/profile/learning');
    const pl = res?.profile_learning || null;
    profileEditState.learningSnapshot = pl;
    if (!pl) {
      if (resetBtn) resetBtn.disabled = true;
      _renderSettingsWeightControls();
      return;
    }
    const count = Number(pl.behavior_count || 0);
    if (resetBtn) resetBtn.disabled = count === 0;
    if (pl.declared_weights) {
      const declPct = _p4WeightsToPctObj(pl.declared_weights);
      profileEditState.baseWeightsPct = { ...declPct };
      if (!profileEditState.weightsDirty) {
        profileEditState.weightsPct = { ...declPct };
      }
    }
    _renderSettingsWeightControls();
  } catch (_) {
    profileEditState.learningSnapshot = null;
    if (!profileEditState.weightsDirty) {
      metaEl.textContent = 'Không thể tải trạng thái học hành vi.';
    }
    _renderSettingsWeightControls();
  } finally {
    setContainerLoading(gridEl, false);
  }
}

async function resetProfileLearningFromSettings() {
  const btn = document.getElementById('settingsResetLearningBtn');
  const modalBody = document.querySelector('#settingsModal .modal-body');
  if (btn) btn.disabled = true;
  setContainerLoading(modalBody, true, 'Đang đặt lại dữ liệu đã học...', { compact: true });
  try {
    await apiJson('/api/client/profile/reset', { method: 'POST', body: '{}' });
    profileEditState.weightsDirty = false;
    invalidateDiscoverCache();
    await loadSettingsLearningSummary();
    if (state.activeTab === 'discover') {
      await loadDiscoverEvents();
    } else if (state.activeTab === 'recommend') {
      await loadRecommendMmr({ force: true });
    } else if (state.activeTab === 'timetable') {
      if (recState.plannerPayload) {
        await loadWeeklyPlan();
      } else {
        await previewPlannerWeek();
      }
    }
    showToast('Đã đặt lại trọng số và vector sở thích về thiết lập ban đầu.');
  } catch (err) {
    showToast(err.message || 'Không thể đặt lại dữ liệu đã học.');
  } finally {
    if (btn) btn.disabled = false;
    setContainerLoading(modalBody, false);
  }
}


/* ==========================================================================
   FIRST-TIME & MANUAL INTERACTIVE WEB TOUR (#5)
   ========================================================================== */
const USER_TOUR_STEPS = [
  {
    tab: 'overview',
    selector: '#tab-overview .overview-card',
    title: 'Tổng quan · Tổng điểm ĐRL',
    body: 'Theo dõi tổng điểm rèn luyện theo 5 mục tiêu chí, xếp loại hiện tại và thanh tiến độ học kỳ (tự động nhắc điền tổng kết khi vượt mốc 80%).',
  },
  {
    tab: 'overview',
    selector: '#overviewUpcomingCard',
    title: 'Tổng quan · Sự kiện sắp diễn ra',
    body: 'Xem nhanh danh sách hoạt động bạn đã quan tâm hoặc đăng ký trong 3 ngày tới (Hôm nay, Ngày mai, Ngày mốt) để không bỏ lỡ giờ tham gia.',
  },
  {
    tab: 'overview',
    selector: '#overviewPetCard',
    title: 'Tổng quan · Tương tác cùng Gấu mèo ĐRL',
    body: 'Nhấn vào gấu mèo để xem thông báo nhắc nhở & tiến độ sự kiện, hoặc kéo thả gấu mèo lên thanh điều hướng để chuyển nhanh sang trang Khám phá (Feeds).',
  },
  {
    tab: 'discover',
    subTab: 'all',
    selector: '#discoverFilterSidebar',
    title: 'Khám phá · Bộ lọc Học kỳ, Tiêu chí & Fanpages',
    body: 'Lọc sự kiện theo Học kỳ, Năm học, 5 mục Tiêu chí rèn luyện, hình thức Online/Offline hoặc chuyển sang tab Fanpages để lọc và theo dõi (★) các trang yêu thích.',
  },
  {
    tab: 'discover',
    subTab: 'all',
    selector: '#discoverFeedList',
    title: 'Khám phá · Danh sách hoạt động & Kéo thả Gấu mèo',
    body: 'Nhấn vào thẻ để xem chi tiết (link bài gốc, link đăng ký & chọn vai trò), bấm Quan tâm / Đăng ký, hoặc kéo thả gấu mèo lên thẻ để kiểm tra độ phù hợp.',
  },
  {
    tab: 'discover',
    subTab: 'all',
    selector: '.discover-top-tabs',
    title: 'Khám phá · Quan tâm, Đã đăng ký & Đã ẩn',
    body: 'Chuyển nhanh giữa Tất cả hoạt động, Đang quan tâm, Đã đăng ký / Đang tham gia, và Đã ẩn (nơi bạn có thể bỏ ẩn hoạt động bất cứ lúc nào).',
  },
  {
    tab: 'history',
    selector: '#tab-history .sidebar-card',
    title: 'Lịch sử · Tổng điểm ĐRL đã tích lũy',
    body: 'Xem tổng điểm rèn luyện đã đạt được theo từng học kỳ, xếp loại hiện tại và cảnh báo các hoạt động còn thiếu minh chứng.',
  },
  {
    tab: 'history',
    selector: '#historyAccordionStack',
    title: 'Lịch sử · Hoạt động đã hoàn thành & Minh chứng',
    body: 'Quản lý danh sách hoạt động theo 5 mục tiêu chí, xem chi tiết, đổi vai trò và tải minh chứng. Hoạt động đã hoàn thành nhưng chưa qua giờ kết thúc sẽ hiển thị nhãn "(dự tính)".',
  },
  {
    tab: 'recommend',
    selector: '#tab-recommend .rec-mmr-shell',
    title: 'Đề xuất · Gợi ý cá nhân hóa & Lý do',
    body: 'Xem danh sách hoạt động được AI đề xuất riêng theo điểm còn thiếu, sở thích và lịch rảnh, kèm lý do chi tiết vì sao từng hoạt động phù hợp với bạn.',
  },
  {
    tab: 'timetable',
    selector: '#tab-timetable',
    title: 'Lịch · Thời khóa biểu & Lập kế hoạch tuần',
    body: 'Xem lịch Google Calendar đã liên kết theo Ngày/Tuần/Tháng, quản lý sự kiện trong lịch và chạy Lập kế hoạch tuần để sắp xếp hoạt động ĐRL không bị trùng giờ.',
  },
  {
    tab: 'summary',
    selector: '#tab-summary',
    title: 'Tổng kết · Khảo sát cuối học kỳ & Tổng điểm ước tính',
    body: 'Điền phiếu khảo sát cuối học kỳ cho các mục ĐRL cần khai báo thủ công (GPA, nội quy, đánh giá học phần, hoạt động ngoài...) và xem tổng điểm rèn luyện ước tính.',
  },
];

let _tourActive = false;
let _tourStepIdx = 0;
let _tourRepositionTimer = null;
let _tourScrollRaf = null;

function _onTourViewportChange() {
  if (!_tourActive) return;
  if (_tourScrollRaf !== null) return;
  _tourScrollRaf = window.requestAnimationFrame(() => {
    _tourScrollRaf = null;
    if (!_tourActive) return;
    const step = USER_TOUR_STEPS[_tourStepIdx];
    if (step) _positionTourSpotlight(step, { animate: false });
  });
}

function _attachTourViewportListeners() {
  window.removeEventListener('scroll', _onTourViewportChange, true);
  window.removeEventListener('resize', _onTourViewportChange);
  window.addEventListener('scroll', _onTourViewportChange, { capture: true, passive: true });
  window.addEventListener('resize', _onTourViewportChange, { passive: true });
}

function _detachTourViewportListeners() {
  window.removeEventListener('scroll', _onTourViewportChange, true);
  window.removeEventListener('resize', _onTourViewportChange);
  if (_tourScrollRaf !== null) {
    window.cancelAnimationFrame(_tourScrollRaf);
    _tourScrollRaf = null;
  }
}

function maybeStartFirstTimeTour() {
  if (_tourActive) return;
  const userDone = Boolean(state.dashboard?.user?.has_completed_tour);
  const localDone = localStorage.getItem('nole_drl_tour_done') === '1';
  if (userDone || localDone) return;
  // Delay slightly so initial dashboard layout settles
  window.setTimeout(() => {
    if (!_tourActive && !document.querySelector('.modal-backdrop:not([hidden])')) {
      startUserTour(false);
    }
  }, 600);
}

function startUserTour(force = false) {
  if (!force && localStorage.getItem('nole_drl_tour_done') === '1') return;
  _tourActive = true;
  _tourStepIdx = 0;
  _attachTourViewportListeners();
  renderUserTourStep();
}

function stepUserTour(delta) {
  if (!_tourActive) return;
  const next = _tourStepIdx + delta;
  if (next < 0) return;
  if (next >= USER_TOUR_STEPS.length) {
    endUserTour(true);
    return;
  }
  _tourStepIdx = next;
  renderUserTourStep();
}

function endUserTour(markCompleted = true) {
  _tourActive = false;
  _detachTourViewportListeners();
  if (_tourRepositionTimer) {
    window.clearTimeout(_tourRepositionTimer);
    _tourRepositionTimer = null;
  }
  const overlay = document.getElementById('tourOverlay');
  if (overlay) overlay.hidden = true;
  if (markCompleted) {
    localStorage.setItem('nole_drl_tour_done', '1');
    if (state.dashboard?.user) state.dashboard.user.has_completed_tour = true;
    apiJson('/api/client/tour/complete', { method: 'POST', body: '{}' }).catch(() => { });
  }
}

function _positionTourSpotlight(step, { animate = false } = {}) {
  const spotlight = document.getElementById('tourSpotlight');
  const popover = document.getElementById('tourPopover');
  if (!step || !spotlight || !popover) return;
  spotlight.classList.toggle('is-stepping', Boolean(animate));
  const target = document.querySelector(step.selector);
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  if (target) {
    const rect = target.getBoundingClientRect();
    const pad = 6;
    const visLeft = Math.max(4, rect.left - pad);
    const visTop = Math.max(4, rect.top - pad);
    const visRight = Math.min(vw - 4, rect.right + pad);
    const visBottom = Math.min(vh - 4, rect.bottom + pad);
    const visW = visRight - visLeft;
    const visH = visBottom - visTop;

    if (visW > 4 && visH > 4) {
      spotlight.style.display = 'block';
      spotlight.style.left = `${visLeft}px`;
      spotlight.style.top = `${visTop}px`;
      spotlight.style.width = `${visW}px`;
      spotlight.style.height = `${visH}px`;
    } else {
      spotlight.style.display = 'none';
    }

    const popW = Math.min(370, vw - 24);
    const popH = Math.max(160, popover.offsetHeight || 220);
    const left = Math.min(vw - popW - 12, Math.max(12, visLeft));
    let top = visBottom + 14;
    if (top + popH > vh - 12) top = visTop - popH - 14;
    top = Math.max(12, Math.min(vh - popH - 12, top));
    popover.style.left = `${left}px`;
    popover.style.top = `${top}px`;
  } else {
    spotlight.style.display = 'none';
    popover.style.left = `${Math.max(12, (vw - 370) / 2)}px`;
    popover.style.top = `${Math.max(60, (vh - 220) / 2)}px`;
  }
}

function renderUserTourStep() {
  const step = USER_TOUR_STEPS[_tourStepIdx];
  const overlay = document.getElementById('tourOverlay');
  const spotlight = document.getElementById('tourSpotlight');
  const popover = document.getElementById('tourPopover');
  if (!step || !overlay || !spotlight || !popover) return;

  if (step.subTab && step.tab === 'discover') {
    state.discoverSubTab = step.subTab;
  }
  if (step.tab && state.activeTab !== step.tab) {
    switchTab(step.tab, { fromPopstate: true });
  } else if (step.subTab && step.tab === 'discover') {
    _syncDiscoverRightTabButtons();
  }

  overlay.hidden = false;
  document.getElementById('tourStepBadge').textContent = `Bước ${_tourStepIdx + 1} / ${USER_TOUR_STEPS.length}`;
  document.getElementById('tourTitle').textContent = step.title;
  document.getElementById('tourBody').textContent = step.body;
  const prevBtn = document.getElementById('tourPrevBtn');
  const nextBtn = document.getElementById('tourNextBtn');
  if (prevBtn) prevBtn.disabled = _tourStepIdx === 0;
  if (nextBtn) nextBtn.textContent = _tourStepIdx === USER_TOUR_STEPS.length - 1 ? 'Hoàn tất ✓' : 'Tiếp theo →';

  if (_tourRepositionTimer) {
    window.clearTimeout(_tourRepositionTimer);
    _tourRepositionTimer = null;
  }
  window.requestAnimationFrame(() => {
    const target = document.querySelector(step.selector);
    if (target) {
      target.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
    _positionTourSpotlight(step, { animate: true });
    // Re-align spotlight once smooth scroll finishes
    _tourRepositionTimer = window.setTimeout(() => {
      if (_tourActive && USER_TOUR_STEPS[_tourStepIdx] === step) {
        _positionTourSpotlight(step, { animate: false });
      }
    }, 360);
  });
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
  const summaryTab = document.getElementById('tab-summary');
  setContainerLoading(summaryTab, true, 'Đang tải dữ liệu tổng kết...');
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
  } finally {
    setContainerLoading(summaryTab, false);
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
  const discoverBtn = document.getElementById('sumGoDiscoverBtn');
  if (res.nextRank) {
    if (nextText) {
      nextText.textContent = `Còn thiếu ${res.nextRank.pointsNeeded} điểm để đạt ${res.nextRank.label} (${res.nextRank.min}đ)`;
    }
    if (discoverBtn) discoverBtn.hidden = false;
  } else {
    if (nextText) {
      nextText.textContent = res.article8CapScore !== null
        ? `Đã chạm trần xếp loại tối đa theo Điều 8 (${res.rankBand.label})`
        : 'Chúc mừng! Bạn đã đạt mốc xếp loại Xuất sắc (≥ 90đ)';
    }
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
