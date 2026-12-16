/* ==========================================================================
   Rèn luyện — Admin Console JavaScript (`src/frontend/admin.js`)
   ========================================================================== */

const ADMIN_EVENTS_PAGE_SIZE = 6;
const ADMIN_FANPAGES_CACHE_KEY = 'admin_fanpages_cache_v1';
const ADMIN_FANPAGES_CACHE_TTL_MS = 5 * 60 * 1000;

const adminState = {
  tab: 'events',
  events: [],
  filteredEvents: [],
  eventsPage: 1,
  openOnly: false,
  uncategorizedOnly: false,
  selectedCategories: new Set(),
  fanpages: [],
  fanpagesLoaded: false,
  fanpagesLoadedAt: 0,
  fanpagesPromise: null,
  fanpagesRefreshTimer: null,
  selectedFanpages: new Set(),
  batchScrapeRunning: false,
  inboxMessages: [],
  ws: null,
};

function escapeHtml(str) {
  return String(str ?? '')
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
  } catch (_) {}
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
      warningText: `Liên kết rút gọn (${displayHost}) — kiểm tra kỹ địa chỉ đích`,
    };
  }
  if (TRUSTED_LINK_SUFFIXES.some((s) => host === s || host.endsWith(`.${s}`))) {
    return {
      url: cleanUrl,
      host,
      displayHost,
      tier: 'trusted',
      warningText: '',
    };
  }
  return {
    url: cleanUrl,
    host,
    displayHost,
    tier: 'external',
    warningText: `Liên kết ngoài trường (${displayHost}) — kiểm tra kỹ trước khi mở`,
  };
}

function showAdminToast(message, type = 'success') {
  const stack = document.getElementById('toastStack');
  if (!stack) return;
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.textContent = message;
  stack.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 3600);
}

function setAdminStatus(text) {
  const el = document.getElementById('adminStatusMsg');
  if (el) el.textContent = text;
}

async function adminApiJson(url, options = {}) {
  const adminToken = sessionStorage.getItem('adminToken') || '';
  const headers = {
    'Content-Type': 'application/json',
    'ngrok-skip-browser-warning': 'true',
    ...(adminToken ? { 'X-Admin-Token': adminToken } : {}),
    ...(options.headers || {}),
  };
  const res = await fetch(url, {
    credentials: 'same-origin',
    ...options,
    headers,
  });
  if (res.status === 401) {
    window.location.href = '/login';
    throw new Error('Phiên quản trị đã hết hạn.');
  }
  const raw = await res.text();
  let data = {};
  try {
    data = raw ? JSON.parse(raw) : {};
  } catch (e) {}
  if (!res.ok) {
    throw new Error(data.detail || data.message || res.statusText || 'Lỗi máy chủ');
  }
  return data;
}

/* ==========================================================================
   DATE / EVENT HELPERS (Matches client.js)
   ========================================================================== */

function parseIsoDate(raw) {
  if (!raw) return null;
  const d = new Date(raw);
  return Number.isNaN(d.getTime()) ? null : d;
}

function formatEventDateTimeShort(startIso, endIso) {
  const start = parseIsoDate(startIso);
  if (!start) return 'Đang cập nhật thời gian';
  const pad = (n) => String(n).padStart(2, '0');
  const dStr = `${pad(start.getDate())}/${pad(start.getMonth() + 1)}/${start.getFullYear()}`;
  const tStart = `${pad(start.getHours())}:${pad(start.getMinutes())}`;
  const end = parseIsoDate(endIso);
  if (end) {
    const tEnd = `${pad(end.getHours())}:${pad(end.getMinutes())}`;
    if (
      start.getDate() === end.getDate() &&
      start.getMonth() === end.getMonth() &&
      start.getFullYear() === end.getFullYear()
    ) {
      return `${dStr} · ${tStart}–${tEnd}`;
    }
    const eStr = `${pad(end.getDate())}/${pad(end.getMonth() + 1)}/${end.getFullYear()}`;
    return `${dStr} ${tStart} → ${eStr} ${tEnd}`;
  }
  return `${dStr} · ${tStart}`;
}

function formatDeadlineLabel(isoStr, isOpen) {
  const d = parseIsoDate(isoStr);
  if (!d) return isOpen ? 'Mở tự do' : 'Đã đóng';
  const pad = (n) => String(n).padStart(2, '0');
  const label = `${pad(d.getHours())}:${pad(d.getMinutes())} · ${pad(d.getDate())}/${pad(d.getMonth() + 1)}/${d.getFullYear()}`;
  return isOpen ? label : `${label} (Đã đóng)`;
}

function formatDateTimeFull(isoStr) {
  const d = parseIsoDate(isoStr);
  if (!d) return 'Chưa kiểm tra';
  const pad = (n) => String(n).padStart(2, '0');
  return `${pad(d.getHours())}:${pad(d.getMinutes())} · ${pad(d.getDate())}/${pad(d.getMonth() + 1)}/${d.getFullYear()}`;
}

function computeIsEventOpen(ev) {
  if (ev.is_cancelled) return false;
  const closeDt =
    parseIsoDate(ev.reg_end_datetime) ||
    parseIsoDate(ev.event_end_datetime) ||
    parseIsoDate(ev.event_start_datetime);
  if (!closeDt) return true;
  return closeDt.getTime() >= Date.now();
}

function resolveRubricCategory(ev) {
  if (ev.rubric_category != null) {
    const m = /^(?:c|mục\s*)?([1-5])(?:\.\w+)?$/i.exec(String(ev.rubric_category).trim());
    if (m) return Number(m[1]);
  }
  if (Array.isArray(ev.category)) {
    for (const tag of ev.category) {
      const m = /^C(\d)$/i.exec(String(tag || '').trim());
      if (m) return Number(m[1]);
    }
  }
  return null;
}

/* ==========================================================================
   TAB SWITCHING & LOGOUT
   ========================================================================== */

function switchAdminTab(tabName) {
  const tabs = ['events', 'fanpages', 'inbox'];
  adminState.tab = tabs.includes(tabName) ? tabName : 'events';

  document.getElementById('navTabEvents')?.classList.toggle('active', adminState.tab === 'events');
  document.getElementById('navTabFanpages')?.classList.toggle('active', adminState.tab === 'fanpages');
  document.getElementById('navTabInbox')?.classList.toggle('active', adminState.tab === 'inbox');

  tabs.forEach((t) => {
    const el = document.getElementById(`tab-${t}`);
    if (el) el.classList.toggle('active', t === adminState.tab);
  });

  if (adminState.tab === 'fanpages') loadFanpages();
  if (adminState.tab === 'inbox') {
    loadInboxMessages();
    loadPendingInboxEvents();
  }
}

async function logoutAdmin() {
  try {
    await fetch('/api/admin/logout', { method: 'POST', credentials: 'same-origin' });
    await fetch('/api/auth/logout', { method: 'POST', credentials: 'same-origin' });
  } catch (e) {}
  sessionStorage.removeItem('adminToken');
  invalidateFanpagesCache();
  window.location.href = '/login';
}

/* ==========================================================================
   TAB 1: EVENTS LIST (Same card as user feed, NO recommendation)
   ========================================================================== */

function getAdminSemesterValue() {
  const termSel = document.getElementById('adminTermSelect');
  const yearSel = document.getElementById('adminYearSelect');
  if (!termSel && !yearSel) {
    const legacySel = document.getElementById('adminEventSemesterSelect');
    return (legacySel ? legacySel.value : 'all') || 'all';
  }
  const term = (termSel ? termSel.value : 'all').trim() || 'all';
  const year = (yearSel ? yearSel.value : 'all').trim() || 'all';
  if (term !== 'all' && year !== 'all') return `${term}, ${year}`;
  if (term !== 'all') return term;
  if (year !== 'all') return year;
  return 'all';
}

async function loadAdminEvents() {
  const feedEl = document.getElementById('adminEventsFeedList');
  const semVal = getAdminSemesterValue();
  const yearSel = document.getElementById('adminYearSelect');
  try {
    const semQuery = semVal !== 'all' ? `&semester=${encodeURIComponent(semVal)}` : '';
    const data = await adminApiJson(`/api/events?limit=200${semQuery}`);
    const rawEvents = data.events || [];
    if (yearSel && semVal === 'all') {
      const yearSet = new Set(['26-27', '25-26', '24-25']);
      rawEvents.forEach((e) => {
        const m = String(e.semester || '').match(/(\d{2}-\d{2})/);
        if (m) {
          const y = m[1];
          const startYr = Number(y.slice(0, 2));
          if (y !== '96-97' && startYr < 90) yearSet.add(y);
        }
      });
      const years = Array.from(yearSet).sort((a, b) => b.localeCompare(a));
      const prevYear = yearSel.value || 'all';
      yearSel.innerHTML = [
        `<option value="all">Tất cả năm</option>`,
        ...years.map((y) => `<option value="${escapeHtml(y)}">${escapeHtml(y)}</option>`),
      ].join('');
      yearSel.value = prevYear === 'all' || years.includes(prevYear) ? prevYear : 'all';
    }
    adminState.events = rawEvents.map((ev) => ({
      ...ev,
      _rubricCategory: resolveRubricCategory(ev),
      _isOpen: computeIsEventOpen(ev),
    }));
    applyAdminEventFilters(false);
  } catch (err) {
    if (feedEl) {
      feedEl.innerHTML = `<div class="card empty-box">Không thể tải danh sách sự kiện: ${escapeHtml(err.message)}</div>`;
    }
  }
}

function onAdminSemesterChange() {
  loadAdminEvents();
}

function onToggleAdminAllCategories(checked) {
  if (checked) {
    adminState.selectedCategories.clear();
    document.querySelectorAll('.admin-cat-cb').forEach((cb) => {
      cb.checked = false;
      cb.closest('.check-row')?.classList.remove('checked');
    });
    document.getElementById('adminCatRowAll')?.classList.add('checked');
  }
  applyAdminEventFilters(true);
}

function onToggleAdminCategory() {
  adminState.selectedCategories.clear();
  document.querySelectorAll('.admin-cat-cb').forEach((cb) => {
    const row = cb.closest('.check-row');
    if (cb.checked) {
      adminState.selectedCategories.add(cb.value === 'null' ? 'null' : Number(cb.value));
      row?.classList.add('checked');
    } else {
      row?.classList.remove('checked');
    }
  });
  const allCb = document.getElementById('adminCatCheckAll');
  const allRow = document.getElementById('adminCatRowAll');
  const noneSelected = adminState.selectedCategories.size === 0;
  if (allCb) allCb.checked = noneSelected;
  allRow?.classList.toggle('checked', noneSelected);
  applyAdminEventFilters(true);
}

function toggleAdminOpenOnly() {
  adminState.openOnly = !adminState.openOnly;
  document.getElementById('adminOpenOnlyPill')?.classList.toggle('active', adminState.openOnly);
  applyAdminEventFilters(true);
}

function toggleAdminUncategorizedOnly() {
  adminState.uncategorizedOnly = !adminState.uncategorizedOnly;
  document.getElementById('adminUncategorizedOnlyPill')?.classList.toggle('active', adminState.uncategorizedOnly);
  applyAdminEventFilters(true);
}

function resetAdminEventFilters() {
  const termSel = document.getElementById('adminTermSelect');
  const yearSel = document.getElementById('adminYearSelect');
  const semSel = document.getElementById('adminEventSemesterSelect');
  const hadSem = getAdminSemesterValue() !== 'all';
  if (termSel) termSel.value = 'all';
  if (yearSel) yearSel.value = 'all';
  if (semSel) semSel.value = 'all';
  const sortSel = document.getElementById('adminEventSortSelect');
  const srcSel = document.getElementById('adminEventSourceSelect');
  const searchIn = document.getElementById('adminEventSearchInput');
  if (sortSel) sortSel.value = 'start_desc';
  if (srcSel) srcSel.value = 'all';
  if (searchIn) searchIn.value = '';
  adminState.openOnly = false;
  document.getElementById('adminOpenOnlyPill')?.classList.remove('active');
  adminState.uncategorizedOnly = false;
  document.getElementById('adminUncategorizedOnlyPill')?.classList.remove('active');
  const allCb = document.getElementById('adminCatCheckAll');
  if (allCb) allCb.checked = true;
  if (hadSem) {
    loadAdminEvents();
    return;
  }
  onToggleAdminAllCategories(true);
}

function onAdminEventFilterChange() {
  applyAdminEventFilters(true);
}

function applyAdminEventFilters(resetPage = false) {
  if (resetPage) adminState.eventsPage = 1;
  const query = (document.getElementById('adminEventSearchInput')?.value || '').trim().toLowerCase();
  const sortMode = document.getElementById('adminEventSortSelect')?.value || 'start_desc';
  const sourceFilter = document.getElementById('adminEventSourceSelect')?.value || 'all';

  let items = adminState.events.slice();

  if (sourceFilter !== 'all') {
    items = items.filter((ev) => String(ev.source_type || '').toLowerCase() === sourceFilter);
  }

  if (adminState.selectedCategories.size > 0) {
    items = items.filter((ev) => {
      if (ev._rubricCategory == null) {
        return adminState.selectedCategories.has('null');
      }
      return adminState.selectedCategories.has(Number(ev._rubricCategory));
    });
  }

  if (adminState.uncategorizedOnly) {
    items = items.filter((ev) => ev._rubricCategory == null);
  }

  if (adminState.openOnly) {
    items = items.filter((ev) => ev._isOpen);
  }

  if (query) {
    items = items.filter((ev) => {
      const hay = [
        ev.title,
        ev.description,
        ev.organizer,
        ev.location,
        ev.sources,
      ]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();
      return hay.includes(query);
    });
  }

  items.sort((a, b) => {
    if (sortMode === 'start_desc') {
      const ta = parseIsoDate(a.event_start_datetime)?.getTime();
      const tb = parseIsoDate(b.event_start_datetime)?.getTime();
      const va = Number.isFinite(ta) ? ta : Number.MIN_SAFE_INTEGER;
      const vb = Number.isFinite(tb) ? tb : Number.MIN_SAFE_INTEGER;
      if (vb !== va) return vb - va;
      return Number(b.event_id || 0) - Number(a.event_id || 0);
    }
    if (sortMode === 'credit') {
      return Number(b.min_credit || 0) - Number(a.min_credit || 0) || Number(b.event_id) - Number(a.event_id);
    }
    if (sortMode === 'deadline') {
      const da = parseIsoDate(a.reg_end_datetime || a.event_start_datetime)?.getTime() ?? Number.MAX_SAFE_INTEGER;
      const db = parseIsoDate(b.reg_end_datetime || b.event_start_datetime)?.getTime() ?? Number.MAX_SAFE_INTEGER;
      return da - db;
    }
    return Number(b.event_id || 0) - Number(a.event_id || 0);
  });

  adminState.filteredEvents = items;
  renderAdminEventsFeed();
}

function renderAdminEventsFeed() {
  const total = adminState.filteredEvents.length;
  const totalPages = Math.max(1, Math.ceil(total / ADMIN_EVENTS_PAGE_SIZE));
  if (adminState.eventsPage > totalPages) adminState.eventsPage = totalPages;

  const startIdx = (adminState.eventsPage - 1) * ADMIN_EVENTS_PAGE_SIZE;
  const pageItems = adminState.filteredEvents.slice(startIdx, startIdx + ADMIN_EVENTS_PAGE_SIZE);

  const totalLabel = document.getElementById('adminEventsTotalLabel');
  const rangeLabel = document.getElementById('adminEventsRangeLabel');
  if (totalLabel) totalLabel.textContent = `${total} hoạt động`;
  if (rangeLabel) {
    rangeLabel.textContent =
      total === 0
        ? 'Hiển thị 0–0 trong 0 hoạt động'
        : `Hiển thị ${startIdx + 1}–${startIdx + pageItems.length} trong ${total} hoạt động`;
  }

  const feedEl = document.getElementById('adminEventsFeedList');
  if (!feedEl) return;

  if (!pageItems.length) {
    feedEl.innerHTML = `<div class="card empty-box">Không tìm thấy sự kiện nào phù hợp với bộ lọc hiện tại.</div>`;
    renderAdminEventsPagination(0, 1);
    return;
  }

  feedEl.innerHTML = pageItems
    .map((ev) => {
      const eid = Number(ev.event_id);
      const catNum = ev._rubricCategory;
      const catText = catNum ? `Mục ${catNum}` : 'ĐRL';
      const pts = Number(ev.min_credit || 0);
      const ptsBadge = pts > 0 ? `+${pts} ĐRL · ${catText}` : `Ghi nhận · ${catText}`;
      const isOnline = Boolean(ev.is_online);
      const modeLabel = isOnline ? 'Online' : 'Offline';
      const modeClass = isOnline ? 'online' : 'offline';

      const startStr = formatEventDateTimeShort(ev.event_start_datetime, ev.event_end_datetime);
      const locStr = ev.location || (isOnline ? 'Trực tuyến (Online)' : 'Đang cập nhật');
      const descStr = (ev.description || '').trim();

      const regDeadlineStr = ev.reg_end_datetime
        ? `Hạn đăng ký: ${formatDeadlineLabel(ev.reg_end_datetime, ev._isOpen)}`
        : ev._isOpen
        ? 'Hạn đăng ký: Mở tự do / Không giới hạn'
        : 'Hạn đăng ký: Đã đóng';

      const topics = Array.isArray(ev.topic) ? ev.topic.filter(Boolean) : [];
      const formats = Array.isArray(ev.format) ? ev.format.filter(Boolean) : [];
      const chipsHtml = [
        ...topics.map((t) => `<span class="event-chip topic">${escapeHtml(t)}</span>`),
        ...formats.map((f) => `<span class="event-chip format">${escapeHtml(f)}</span>`),
      ].join('');

      const regTrust = getExternalUrlTrust(ev.registration_url);
      const postTrust = getExternalUrlTrust(ev.post_url);
      const extLinks = [];
      if (regTrust) {
        if (regTrust.tier === 'trusted') {
          extLinks.push(
            `<a class="event-ext-link" href="${escapeHtml(regTrust.url)}" target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()">Đăng ký ↗</a>`
          );
        } else {
          extLinks.push(
            `<a class="event-ext-link external-warn" href="${escapeHtml(regTrust.url)}" title="${escapeHtml(regTrust.warningText)}" target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()">⚠ Đăng ký (${escapeHtml(regTrust.displayHost)}) ↗</a>`
          );
        }
      }
      if (postTrust) {
        extLinks.push(
          `<a class="event-ext-link" href="${escapeHtml(postTrust.url)}" target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()">Nguồn bài viết ↗</a>`
        );
      }
      if (!extLinks.length) {
        extLinks.push(`<span style="font-size:12px; color:var(--muted);">Nhấn để xem chi tiết sự kiện</span>`);
      }

      return `
        <article class="card event-card" onclick="openAdminEventModal(${eid})">
          <div class="event-card-top">
            <span class="event-org">${escapeHtml(ev.organizer || 'Nhà trường / Đoàn - Hội')}</span>
            <div class="event-top-badges">
              <span class="badge-mint">${escapeHtml(ptsBadge)}</span>
              <span class="mode-pill ${modeClass}">${modeLabel}</span>
            </div>
          </div>

          <h3 class="event-title">${escapeHtml(ev.title)}</h3>
          ${descStr ? `<p class="event-desc">${escapeHtml(descStr)}</p>` : ''}

          <div class="event-primary-logistics">
            <span class="event-logistic-item">
              <span class="event-logistic-icon" aria-hidden="true">
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="4" rx="2"/><line x1="16" x2="16" y1="2" y2="6"/><line x1="8" x2="8" y1="2" y2="6"/><line x1="3" x2="21" y1="10" y2="10"/></svg>
              </span>
              <span>${escapeHtml(startStr)}</span>
            </span>
            <span class="event-logistic-item">
              <span class="event-logistic-icon pin" aria-hidden="true">
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="3"/></svg>
              </span>
              <span>${escapeHtml(locStr)}</span>
            </span>
          </div>

          <div class="event-secondary-meta">
            <div class="event-deadline-line">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 22h14"/><path d="M5 2h14"/><path d="M17 22v-4.172a2 2 0 0 0-.586-1.414L12 12l-4.414 4.414A2 2 0 0 0 7 17.828V22"/><path d="M7 2v4.172a2 2 0 0 0 .586 1.414L12 12l4.414-4.414A2 2 0 0 0 17 6.172V2"/></svg>
              <span>${escapeHtml(regDeadlineStr)}</span>
            </div>
            ${chipsHtml ? `<div class="event-chips-row">${chipsHtml}</div>` : ''}
          </div>

          <div class="event-card-footer">
            <div class="event-ext-links">${extLinks.join('')}</div>
            <div class="admin-card-actions">
              <button type="button" class="event-sub-btn" onclick="event.stopPropagation(); openAdminEventModal(${eid})">
                Xem chi tiết
              </button>
              <button type="button" class="btn btn-danger-soft btn-sm" id="adminDeleteEventBtn_${eid}" onclick="event.stopPropagation(); deleteAdminEvent(${eid})">
                Xóa bài
              </button>
            </div>
          </div>
        </article>
      `;
    })
    .join('');

  renderAdminEventsPagination(total, totalPages);
}

function _wireAdminCardDeckPagination(numsWrap) {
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

function renderAdminEventsPagination(total, totalPages) {
  const bar = document.getElementById('adminEventsPagination');
  if (!bar) return;
  if (total <= ADMIN_EVENTS_PAGE_SIZE) {
    bar.innerHTML = '';
    return;
  }

  const cur = adminState.eventsPage;
  const overlapPx = totalPages > 22 ? -28 : totalPages > 14 ? -24 : totalPages > 8 ? -20 : -14;
  const pageBtns = Array.from({ length: totalPages }, (_, i) => {
    const p = i + 1;
    const isActive = p === cur;
    return `<button type="button" class="page-num-btn${isActive ? ' active' : ''}" aria-label="Trang ${p}" aria-current="${isActive ? 'page' : 'false'}" onclick="goToAdminEventsPage(${p})"><span class="page-num-label">${p}</span></button>`;
  }).join('');

  bar.innerHTML = `
    <button type="button" class="page-nav-link" ${cur <= 1 ? 'disabled' : ''} onclick="goToAdminEventsPage(${cur - 1})">
      ‹ Trước
    </button>
    <div class="page-numbers" style="--deck-overlap:${overlapPx}px;" role="navigation" aria-label="Phân trang sự kiện quản trị">${pageBtns}</div>
    <div style="display:flex; align-items:center; gap:10px;">
      <span class="page-deck-counter">Trang ${cur}/${totalPages}</span>
      <button type="button" class="page-nav-link" ${cur >= totalPages ? 'disabled' : ''} onclick="goToAdminEventsPage(${cur + 1})">
        Sau ›
      </button>
    </div>
  `;

  _wireAdminCardDeckPagination(bar.querySelector('.page-numbers'));
}

function goToAdminEventsPage(page) {
  adminState.eventsPage = Math.max(1, Number(page || 1));
  renderAdminEventsFeed();
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

/* ==========================================================================
   EVENT DETAIL MODAL (No Recommendation)
   ========================================================================== */

function openAdminEventModal(eventId) {
  const ev = adminState.events.find((e) => Number(e.event_id) === Number(eventId));
  if (!ev) return;

  const catNum = ev._rubricCategory;
  const pts = Number(ev.min_credit || 0);
  const catText = catNum ? `Mục ${catNum}` : 'ĐRL';
  document.getElementById('adminModalCategoryTag').textContent = pts > 0 ? `+${pts} ĐRL · ${catText}` : catText;

  const modePill = document.getElementById('adminModalModePill');
  modePill.textContent = ev.is_online ? 'Online' : 'Offline';
  modePill.className = `mode-pill ${ev.is_online ? 'online' : 'offline'}`;

  document.getElementById('adminModalTitle').textContent = ev.title || 'Sự kiện';
  document.getElementById('adminModalOrg').textContent = ev.organizer || 'Nhà trường / Đoàn - Hội';
  document.getElementById('adminModalSourceNote').textContent = `Nguồn: ${ev.sources || ev.source_type || '—'}`;

  const imgs = Array.isArray(ev.images_url) ? ev.images_url.filter(Boolean) : [];
  const imgsHtml = imgs.length
    ? `<div class="event-detail-images">${imgs.map((u) => {
        const proxied = /^https?:\/\//i.test(u) ? `/api/media/proxy?url=${encodeURIComponent(u)}` : u;
        return `<img src="${escapeHtml(proxied)}" alt="Poster" loading="lazy" decoding="async" />`;
      }).join('')}</div>`
    : '';

  const audience = Array.isArray(ev.target_audience) && ev.target_audience.length
    ? ev.target_audience.join(', ')
    : 'Tất cả sinh viên';

  const rawCatStr = ev.rubric_category != null ? String(ev.rubric_category).trim() : '';
  const classificationReviewHtml = !rawCatStr
    ? `<div id="adminClassificationReview" style="margin-bottom:10px; padding:10px 12px; border:1px solid var(--border); border-radius:8px; font-size:12px; color:var(--muted);">Đang tải gợi ý CLF...</div>`
    : '';
  const rubricGroups = Array.isArray(adminState.rubricCriteria?.groups) ? adminState.rubricCriteria.groups : [];
  const knownRefs = new Set(['', '1', '2', '3', '4', '5']);
  rubricGroups.forEach((g) => (g.items || []).forEach((it) => knownRefs.add(String(it.ref))));
  const extraCatOpt =
    rawCatStr && !knownRefs.has(rawCatStr)
      ? `<option value="${escapeHtml(rawCatStr)}" selected>Mục ${escapeHtml(rawCatStr)} (hiện tại)</option>`
      : '';

  const groupedCriteriaOpts = rubricGroups.length
    ? rubricGroups
        .map((g) => {
          const gNum = String(g.group);
          const groupTopOpt = `<option value="${escapeHtml(gNum)}" ${rawCatStr === gNum ? 'selected' : ''}>${escapeHtml(g.title)} (chung)</option>`;
          const subOpts = (g.items || [])
            .map((it) => {
              const ref = String(it.ref);
              const ptsHint = it.default_points != null ? ` (+${it.default_points}đ)` : '';
              return `<option value="${escapeHtml(ref)}" data-points="${it.default_points != null ? Number(it.default_points) : ''}" data-note="${escapeHtml(it.scope_note || '')}" ${rawCatStr === ref ? 'selected' : ''}>${escapeHtml(ref)} · ${escapeHtml(it.name)}${ptsHint}</option>`;
            })
            .join('');
          return `<optgroup label="${escapeHtml(g.title)}">${groupTopOpt}${subOpts}</optgroup>`;
        })
        .join('')
    : `
      <option value="1" ${rawCatStr === '1' ? 'selected' : ''}>Mục 1 · Học tập</option>
      <option value="2" ${rawCatStr === '2' ? 'selected' : ''}>Mục 2 · Nội quy, quy chế</option>
      <option value="3" ${rawCatStr === '3' ? 'selected' : ''}>Mục 3 · Hoạt động xã hội</option>
      <option value="4" ${rawCatStr === '4' ? 'selected' : ''}>Mục 4 · Cộng đồng</option>
      <option value="5" ${rawCatStr === '5' ? 'selected' : ''}>Mục 5 · Công tác đoàn thể</option>
    `;

  document.getElementById('adminModalBody').innerHTML = `
    <p style="margin:0 0 14px; color:var(--text-secondary); line-height:1.6; white-space:pre-wrap;">${escapeHtml(ev.description || 'Chưa có mô tả chi tiết.')}</p>
    <div style="display:grid; grid-template-columns:1fr 1fr; gap:10px; font-size:13px;">
      <div style="background:var(--surface-subtle); padding:10px 12px; border-radius:10px;">
        <div style="color:var(--muted); font-size:11.5px; font-weight:700;">THỜI GIAN DIỄN RA</div>
        <div style="font-weight:600; margin-top:3px;">${escapeHtml(formatEventDateTimeShort(ev.event_start_datetime, ev.event_end_datetime))}</div>
      </div>
      <div style="background:var(--surface-subtle); padding:10px 12px; border-radius:10px;">
        <div style="color:var(--muted); font-size:11.5px; font-weight:700;">ĐỊA ĐIỂM</div>
        <div style="font-weight:600; margin-top:3px;">${escapeHtml(ev.location || 'Đang cập nhật')}</div>
      </div>
      <div style="background:var(--surface-subtle); padding:10px 12px; border-radius:10px;">
        <div style="color:var(--muted); font-size:11.5px; font-weight:700;">HẠN ĐĂNG KÝ</div>
        <div style="font-weight:600; margin-top:3px;">${escapeHtml(formatDeadlineLabel(ev.reg_end_datetime, ev._isOpen))}</div>
      </div>
      <div style="background:var(--surface-subtle); padding:10px 12px; border-radius:10px;">
        <div style="color:var(--muted); font-size:11.5px; font-weight:700;">ĐỐI TƯỢNG &amp; PHÍ</div>
        <div style="font-weight:600; margin-top:3px;">${escapeHtml(audience)} · ${escapeHtml(ev.fee || 'Miễn phí')}</div>
      </div>
    </div>
    ${ev.award ? `<div style="margin-top:12px; padding:10px 12px; background:var(--brand-soft); color:var(--brand); border-radius:10px; font-size:13px;"><strong>Quyền lợi:</strong> ${escapeHtml(ev.award)}</div>` : ''}
    <div style="margin-top:14px; padding:12px; border:1px solid var(--border); border-radius:10px; background:var(--surface-subtle);">
      <div style="font-size:12px; font-weight:700; color:var(--muted); margin-bottom:8px;">PHÂN LOẠI THỦ CÔNG (MANUAL CLF · THEO TIÊU CHÍ ĐRL)</div>
      ${classificationReviewHtml}
      <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap;">
        <select id="adminManualCategorySelect" class="filter-select" style="flex:1; min-width:220px;" onchange="onAdminCriteriaChange()">
          <option value="" ${!rawCatStr ? 'selected' : ''}>Chưa phân loại (Null)</option>
          ${extraCatOpt}
          ${groupedCriteriaOpts}
        </select>
        <input id="adminManualCreditInput" type="number" min="0" step="1" class="filter-select" style="width:110px;"
          value="${ev.min_credit != null ? Number(ev.min_credit) : ''}" placeholder="Điểm ĐRL" title="Để trống để tự tính theo CRD" />
        <button type="button" id="adminSaveClfBtn" class="btn btn-primary" onclick="saveAdminEventClassification(${Number(ev.event_id)})">Lưu phân loại</button>
      </div>
      <div id="adminCriteriaScopeNote" style="margin-top:6px; font-size:12px; color:var(--muted);"></div>
    </div>
    ${imgsHtml}
  `;

  const modalPostTrust = getExternalUrlTrust(ev.post_url);
  const modalRegTrust = getExternalUrlTrust(ev.registration_url);
  const btns = [];
  if (modalPostTrust) {
    btns.push(`<a class="btn btn-outline" href="${escapeHtml(modalPostTrust.url)}" target="_blank" rel="noopener noreferrer">Nguồn bài viết ↗</a>`);
  }
  if (modalRegTrust) {
    if (modalRegTrust.tier === 'trusted') {
      btns.push(`<a class="btn btn-primary" href="${escapeHtml(modalRegTrust.url)}" target="_blank" rel="noopener noreferrer">Link đăng ký ↗</a>`);
    } else {
      btns.push(`<a class="btn btn-warn-link" href="${escapeHtml(modalRegTrust.url)}" title="${escapeHtml(modalRegTrust.warningText)}" target="_blank" rel="noopener noreferrer">⚠ Link đăng ký (${escapeHtml(modalRegTrust.displayHost)}) ↗</a>`);
    }
  }
  btns.push(`<button type="button" class="btn btn-danger-soft" onclick="deleteAdminEvent(${Number(ev.event_id)})">Xóa bài viết</button>`);
  btns.push(`<button type="button" class="btn btn-outline" onclick="closeAdminModal('adminEventModal')">Đóng</button>`);
  document.getElementById('adminModalFooterBtns').innerHTML = btns.join('');

  document.getElementById('adminEventModal').dataset.eventId = String(ev.event_id);
  openAdminModal('adminEventModal');
  if (!rawCatStr) loadAdminClassificationReview(ev.event_id);
}

async function loadAdminClassificationReview(eventId) {
  const panel = document.getElementById('adminClassificationReview');
  if (!panel) return;
  try {
    const data = await adminApiJson(
      `/api/admin/events/${encodeURIComponent(String(eventId))}/classification-review`,
    );
    const modal = document.getElementById('adminEventModal');
    if (!modal || modal.dataset.eventId !== String(eventId) || !panel.isConnected) return;

    if (data.stale) {
      panel.textContent = 'Gợi ý CLF đã cũ do thông tin sự kiện thay đổi. Hãy chạy lại CLF để làm mới.';
      return;
    }

    const candidates = Array.isArray(data.suggested_candidates) ? data.suggested_candidates : [];
    const reasons = Array.isArray(data.review_reasons) ? data.review_reasons.filter((r) => String(r || '').trim()) : [];
    if (!candidates.length) {
      const reasonSuffix = reasons.length ? ` (${reasons.map((r) => String(r)).join(', ')})` : '';
      panel.textContent = data.status
        ? `CLF: ${data.status}${reasonSuffix}. Không có gợi ý phù hợp; có thể chọn từ danh sách đầy đủ bên dưới.`
        : 'Chưa có gợi ý CLF. Có thể chọn từ danh sách đầy đủ bên dưới.';
      return;
    }

    const candidateRows = candidates.map((candidate) => {
      const ref = String(candidate.criterion_ref || '').trim();
      const name = String(candidate.criterion_name || candidate.criterion_key || ref);
      const rawScore = candidate.fused_score;
      const score = (rawScore !== null && rawScore !== undefined && String(rawScore).trim() !== '')
        ? Number(rawScore)
        : NaN;
      const scoreLabel = Number.isFinite(score) ? `Điểm xếp hạng ${score.toFixed(3)}` : 'Điểm xếp hạng không có sẵn';
      return `<div style="display:flex; justify-content:space-between; align-items:center; gap:8px; padding:5px 0;">
        <span><strong>${escapeHtml(ref)}</strong> · ${escapeHtml(name)} <span>(${escapeHtml(scoreLabel)})</span></span>
        <button type="button" class="btn btn-outline btn-sm" data-category-ref="${escapeHtml(ref)}" data-category-name="${escapeHtml(name)}">Chọn</button>
      </div>`;
    }).join('');
    panel.innerHTML = `
      <div style="font-weight:700; margin-bottom:4px;">Gợi ý CLF · ${escapeHtml(String(data.status || 'NEEDS_REVIEW'))}</div>
      <div style="margin-bottom:4px;">Điểm là thứ hạng tương đối, không phải xác suất.</div>
      ${reasons.length ? `<div style="margin-bottom:4px;">${reasons.map((reason) => escapeHtml(String(reason))).join(' · ')}</div>` : ''}
      ${candidateRows}
    `;
    panel.querySelectorAll('[data-category-ref]').forEach((button) => {
      button.addEventListener('click', () => {
        selectAdminSuggestedCategory(
          button.getAttribute('data-category-ref') || '',
          button.getAttribute('data-category-name') || '',
        );
      });
    });
  } catch (err) {
    const modal = document.getElementById('adminEventModal');
    if (modal && modal.dataset.eventId === String(eventId) && panel.isConnected) {
      panel.textContent = `Không thể tải gợi ý CLF: ${err.message || 'Lỗi không xác định.'}`;
    }
  }
}

function selectAdminSuggestedCategory(ref, name) {
  const select = document.getElementById('adminManualCategorySelect');
  if (!select || !ref) return;
  let option = Array.from(select.options).find((item) => item.value === ref);
  if (!option) {
    option = document.createElement('option');
    option.value = ref;
    option.textContent = `${ref} · ${name || ref}`;
    select.add(option);
  }
  select.value = ref;
  onAdminCriteriaChange();
}

async function saveAdminEventClassification(eventId) {
  const eid = Number(eventId);
  const catSel = document.getElementById('adminManualCategorySelect');
  const crdIn = document.getElementById('adminManualCreditInput');
  const btn = document.getElementById('adminSaveClfBtn');
  const catVal = (catSel ? catSel.value : '').trim();
  const crdRaw = (crdIn ? crdIn.value : '').trim();

  const payload = { category: catVal || null };
  if (crdRaw !== '') payload.min_credit = Number(crdRaw);

  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Đang lưu...';
  }
  try {
    const res = await adminApiJson(`/api/admin/events/${encodeURIComponent(String(eid))}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
    const ev = adminState.events.find((e) => Number(e.event_id) === eid);
    if (ev) {
      ev.rubric_category = res.category;
      ev.min_credit = res.min_credit;
      ev._rubricCategory = resolveRubricCategory(ev);
      if (res.category) {
        const grp = String(res.category).split('.')[0];
        ev.category = [`C${grp}`];
      } else {
        ev.category = [];
      }
    }
    if (res.category) {
      const reviewPanel = document.getElementById('adminClassificationReview');
      if (reviewPanel) reviewPanel.remove();
    }
    if (crdIn) crdIn.value = res.min_credit != null ? String(res.min_credit) : '';
    applyAdminEventFilters(false);
    showAdminToast(`Đã cập nhật phân loại #${eid}: ${res.category ? 'Mục ' + res.category : 'Null'} (+${res.min_credit || 0} ĐRL).`);
  } catch (err) {
    showAdminToast(err.message || 'Không thể cập nhật phân loại.', 'error');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = 'Lưu phân loại';
    }
  }
}

async function deleteAdminEvent(eventId) {
  const eid = Number(eventId);
  const ev = adminState.events.find((e) => Number(e.event_id) === eid);
  const label = ev?.title ? `"${ev.title}"` : `#${eid}`;
  if (!confirm(`Bạn có chắc chắn muốn xóa bài viết / sự kiện ${label}?`)) return;

  const cardBtn = document.getElementById(`adminDeleteEventBtn_${eid}`);
  if (cardBtn) {
    cardBtn.disabled = true;
    cardBtn.textContent = 'Đang xóa...';
  }
  try {
    await adminApiJson(`/api/admin/events/${encodeURIComponent(String(eid))}`, {
      method: 'DELETE',
    });
    closeAdminModal('adminEventModal');
    adminState.events = adminState.events.filter((e) => Number(e.event_id) !== eid);
    applyAdminEventFilters(false);
    showAdminToast(`Đã xóa bài viết ${label}.`);
    invalidateFanpagesCache();
    if (adminState.tab === 'fanpages') {
      loadFanpages({ force: true });
    }
  } catch (err) {
    showAdminToast(err.message, 'error');
    if (cardBtn) {
      cardBtn.disabled = false;
      cardBtn.textContent = 'Xóa bài';
    }
  }
}

/* ==========================================================================
   TAB 2: FANPAGES MANAGEMENT (Ongoing events, last checked, add/edit/delete, rescrape)
   ========================================================================== */

function readFanpagesSessionCache() {
  try {
    const raw = sessionStorage.getItem(ADMIN_FANPAGES_CACHE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || !Array.isArray(parsed.data) || typeof parsed.ts !== 'number') return null;
    if (Date.now() - parsed.ts >= ADMIN_FANPAGES_CACHE_TTL_MS) {
      sessionStorage.removeItem(ADMIN_FANPAGES_CACHE_KEY);
      return null;
    }
    return parsed;
  } catch (_) {
    return null;
  }
}

function writeFanpagesSessionCache(fps, ts) {
  try {
    sessionStorage.setItem(ADMIN_FANPAGES_CACHE_KEY, JSON.stringify({ data: fps, ts }));
  } catch (_) {}
}

function invalidateFanpagesCache() {
  adminState.fanpagesLoaded = false;
  adminState.fanpagesLoadedAt = 0;
  try {
    sessionStorage.removeItem(ADMIN_FANPAGES_CACHE_KEY);
  } catch (_) {}
}

function scheduleFanpagesRefresh() {
  if (adminState.fanpagesRefreshTimer) {
    clearTimeout(adminState.fanpagesRefreshTimer);
  }
  adminState.fanpagesRefreshTimer = setTimeout(() => {
    adminState.fanpagesRefreshTimer = null;
    if (adminState.tab === 'fanpages' && !adminState.batchScrapeRunning) {
      loadFanpages({ force: true });
    }
  }, 800);
}

function renderFanpagesTable() {
  const tbody = document.getElementById('fanpagesTableBody');
  const validIds = new Set(adminState.fanpages.map((fp) => Number(fp.id)));
  for (const id of Array.from(adminState.selectedFanpages)) {
    if (!validIds.has(id)) adminState.selectedFanpages.delete(id);
  }

  const badge = document.getElementById('fanpagesCountBadge');
  if (badge) badge.textContent = `${adminState.fanpages.length} fanpage`;

  if (!tbody) {
    updateFanpageSelectionUI();
    return;
  }

  if (!adminState.fanpages.length) {
    tbody.innerHTML = `<tr><td colspan="6" style="text-align:center; padding:28px; color:var(--muted);">Chưa có fanpage nào được theo dõi. Nhấn "+ Thêm Fanpage" để bắt đầu.</td></tr>`;
    updateFanpageSelectionUI();
    return;
  }

  tbody.innerHTML = adminState.fanpages
    .map((fp) => {
      const fpId = Number(fp.id);
      const isSelected = adminState.selectedFanpages.has(fpId);
      const ongoing = Number(fp.ongoing_event_count ?? 0);
      const totalEv = Number(fp.number_of_events ?? fp.event_count ?? 0);
      const lastChecked = fp.last_checked_at ? formatDateTimeFull(fp.last_checked_at) : 'Chưa kiểm tra';
      return `
        <tr data-fp-row="${fpId}" class="${isSelected ? 'fp-row-selected' : ''}">
          <td class="fp-select-col">
            <input
              type="checkbox"
              class="fp-checkbox fp-row-checkbox"
              data-fp-id="${fpId}"
              aria-label="Chọn ${escapeHtml(fp.name || fp.slug)}"
              onchange="toggleFanpageSelection(${fpId}, this.checked)"
              ${isSelected ? 'checked' : ''}
            />
          </td>
          <td>
            <div class="fp-name">${escapeHtml(fp.name || fp.slug)}</div>
            ${safeExternalUrl(fp.url) ? `<a class="fp-url" href="${escapeHtml(safeExternalUrl(fp.url))}" target="_blank" rel="noopener noreferrer">${escapeHtml(fp.url)}</a>` : `<span class="fp-url">${escapeHtml(fp.url)}</span>`}
          </td>
          <td>
            <span class="badge-mint">${ongoing} đang diễn ra</span>
            <div style="font-size:11.5px; color:var(--muted); margin-top:4px;">Tổng sự kiện: ${totalEv}</div>
          </td>
          <td>
            <span style="font-size:13px; color:var(--text-secondary);">${escapeHtml(lastChecked)}</span>
          </td>
          <td>
            <div class="fp-rescrape-group">
              <input type="number" class="fp-limit-input" id="fpLimit_${fpId}" min="1" max="50" value="5" title="Số bài viết cần rescrape" />
              <button type="button" class="btn btn-outline btn-sm" id="fpRescrapeBtn_${fpId}" onclick="rescrapeSingleFanpage(${fpId}, '${escapeHtml(fp.slug)}')">
                Rescrape
              </button>
            </div>
          </td>
          <td>
            <div class="fp-actions">
              <button type="button" class="btn btn-outline btn-sm" onclick="openEditFanpageModal(${fpId})">Sửa</button>
              <button type="button" class="btn btn-danger-soft btn-sm" onclick="deleteFanpage(${fpId}, '${escapeHtml(fp.name || fp.slug)}')">Xóa</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join('');
  updateFanpageSelectionUI();
}

const _ADMIN_BTN_SPIN_STATE = new Map();
const MIN_SPIN_MS = 550;

function _setAdminBtnSpinning(btnId, isSpinning) {
  const btn = document.getElementById(btnId);
  if (!btn) return;
  const prev = _ADMIN_BTN_SPIN_STATE.get(btnId) || { startedAt: 0, timer: null };
  if (prev.timer) {
    window.clearTimeout(prev.timer);
    prev.timer = null;
  }
  if (isSpinning) {
    prev.startedAt = performance.now();
    _ADMIN_BTN_SPIN_STATE.set(btnId, prev);
    btn.disabled = true;
    btn.classList.add('is-spinning');
    btn.setAttribute('aria-busy', 'true');
    return;
  }
  const elapsed = performance.now() - (prev.startedAt || 0);
  const remaining = Math.max(0, MIN_SPIN_MS - elapsed);
  const stopNow = () => {
    btn.disabled = false;
    btn.classList.remove('is-spinning');
    btn.setAttribute('aria-busy', 'false');
    _ADMIN_BTN_SPIN_STATE.delete(btnId);
  };
  if (remaining > 16) {
    prev.timer = window.setTimeout(stopNow, remaining);
    _ADMIN_BTN_SPIN_STATE.set(btnId, prev);
  } else {
    stopNow();
  }
}

async function loadFanpages({ force = false } = {}) {
  const tbody = document.getElementById('fanpagesTableBody');

  if (!force) {
    const isMemoryFresh =
      adminState.fanpagesLoaded &&
      Date.now() - adminState.fanpagesLoadedAt < ADMIN_FANPAGES_CACHE_TTL_MS;
    if (isMemoryFresh) {
      renderFanpagesTable();
      return adminState.fanpages;
    }

    const cached = readFanpagesSessionCache();
    if (cached) {
      adminState.fanpages = cached.data;
      adminState.fanpagesLoaded = true;
      adminState.fanpagesLoadedAt = cached.ts;
      renderFanpagesTable();
      return adminState.fanpages;
    }

    if (adminState.fanpagesPromise) {
      return adminState.fanpagesPromise;
    }
  }

  const fetchPromise = (async () => {
    _setAdminBtnSpinning('adminRefreshFanpagesBtn', true);
    try {
      const url = force ? '/api/admin/fanpages?force=1' : '/api/admin/fanpages';
      const fps = await adminApiJson(url);
      const now = Date.now();
      adminState.fanpages = Array.isArray(fps) ? fps : [];
      adminState.fanpagesLoaded = true;
      adminState.fanpagesLoadedAt = now;
      writeFanpagesSessionCache(adminState.fanpages, now);
      renderFanpagesTable();
      return adminState.fanpages;
    } catch (err) {
      if (tbody) {
        tbody.innerHTML = `<tr><td colspan="6" style="text-align:center; padding:24px; color:var(--danger);">Lỗi tải fanpages: ${escapeHtml(err.message)}</td></tr>`;
      }
      updateFanpageSelectionUI();
      return [];
    } finally {
      _setAdminBtnSpinning('adminRefreshFanpagesBtn', false);
      if (adminState.fanpagesPromise === fetchPromise) {
        adminState.fanpagesPromise = null;
      }
    }
  })();

  adminState.fanpagesPromise = fetchPromise;
  return fetchPromise;
}

function toggleFanpageSelection(fanpageId, checked) {
  const id = Number(fanpageId);
  if (checked) {
    adminState.selectedFanpages.add(id);
  } else {
    adminState.selectedFanpages.delete(id);
  }
  updateFanpageSelectionUI();
}

function toggleSelectAllFanpages(checked) {
  adminState.selectedFanpages.clear();
  if (checked) {
    for (const fp of adminState.fanpages) {
      adminState.selectedFanpages.add(Number(fp.id));
    }
  }
  updateFanpageSelectionUI();
}

function updateFanpageSelectionUI() {
  const total = adminState.fanpages.length;
  const count = adminState.selectedFanpages.size;

  const selectAllEl = document.getElementById('fpSelectAllCheckbox');
  if (selectAllEl) {
    selectAllEl.disabled = total === 0 || adminState.batchScrapeRunning;
    selectAllEl.checked = total > 0 && count === total;
    selectAllEl.indeterminate = count > 0 && count < total;
  }

  document.querySelectorAll('.fp-row-checkbox').forEach((cb) => {
    const id = Number(cb.getAttribute('data-fp-id'));
    const selected = adminState.selectedFanpages.has(id);
    cb.checked = selected;
    cb.disabled = adminState.batchScrapeRunning;
    const row = cb.closest('tr');
    if (row) row.classList.toggle('fp-row-selected', selected);
  });

  const btn = document.getElementById('queueSelectedScrapeBtn');
  if (btn) {
    btn.disabled = count === 0 || adminState.batchScrapeRunning;
    btn.textContent = adminState.batchScrapeRunning
      ? `Đang Scrape (${count})...`
      : `Scrape đã chọn (${count})`;
  }
}

function openAddFanpageModal() {
  document.getElementById('fpEditId').value = '';
  document.getElementById('fanpageModalTitle').textContent = 'Thêm Fanpage mới';
  document.getElementById('fpUrlInput').value = '';
  document.getElementById('fpNameInput').value = '';
  document.getElementById('fpModalStatus').textContent = 'Nhập URL fanpage Facebook hợp lệ.';
  openAdminModal('fanpageModal');
}

function openEditFanpageModal(fanpageId) {
  const fp = adminState.fanpages.find((f) => Number(f.id) === Number(fanpageId));
  if (!fp) return;
  document.getElementById('fpEditId').value = String(fp.id);
  document.getElementById('fanpageModalTitle').textContent = 'Chỉnh sửa Fanpage';
  document.getElementById('fpUrlInput').value = fp.url || '';
  document.getElementById('fpNameInput').value = fp.name || '';
  document.getElementById('fpModalStatus').textContent = `Đang chỉnh sửa fanpage #${fp.id}`;
  openAdminModal('fanpageModal');
}

async function saveFanpageModal() {
  const editId = document.getElementById('fpEditId').value.trim();
  const url = document.getElementById('fpUrlInput').value.trim();
  const name = document.getElementById('fpNameInput').value.trim();
  if (!url) {
    showAdminToast('Vui lòng nhập URL fanpage.', 'error');
    return;
  }

  const btn = document.getElementById('fpSaveBtn');
  btn.disabled = true;
  btn.textContent = 'Đang lưu...';
  try {
    if (editId) {
      await adminApiJson(`/api/admin/fanpages/${editId}`, {
        method: 'PATCH',
        body: JSON.stringify({ url, name: name || null }),
      });
      showAdminToast('Đã cập nhật thông tin fanpage.');
    } else {
      const res = await adminApiJson('/api/admin/fanpages', {
        method: 'POST',
        body: JSON.stringify({ url, name: name || null }),
      });
      showAdminToast(res.message || 'Đã thêm fanpage thành công.');
    }
    closeAdminModal('fanpageModal');
    await Promise.all([loadFanpages({ force: true }), loadAdminEvents()]);
  } catch (err) {
    showAdminToast(err.message, 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = 'Lưu';
  }
}

async function deleteFanpage(fanpageId, displayName) {
  if (!confirm(`Bạn có chắc chắn muốn xóa fanpage "${displayName}" và các sự kiện liên quan?`)) return;
  try {
    await adminApiJson(`/api/admin/fanpages?identifier=${encodeURIComponent(String(fanpageId))}`, {
      method: 'DELETE',
    });
    showAdminToast(`Đã xóa fanpage ${displayName}.`);
    await Promise.all([loadFanpages({ force: true }), loadAdminEvents()]);
  } catch (err) {
    showAdminToast(err.message, 'error');
  }
}

/* ==========================================================================
   SCRAPE & EXTRACT (All or Specific Fanpage with N posts)
   ========================================================================== */

async function scrapeAndExtractAll() {
  const limit = Math.max(1, Math.min(50, Number(document.getElementById('globalScrapeLimit')?.value || 5)));
  const forceRecheck = Boolean(document.getElementById('globalForceRecheck')?.checked);
  const btn = document.getElementById('globalScrapeBtn');

  btn.disabled = true;
  btn.textContent = 'Đang Scrape & Extract...';
  setAdminStatus(`Đang thu thập tối đa ${limit} bài mới nhất từ tất cả fanpages...`);
  try {
    const res = await adminApiJson('/api/admin/refetch-extract', {
      method: 'POST',
      body: JSON.stringify({ fanpage: 'all', limit, force_recheck: forceRecheck }),
    });
    setAdminStatus(res.message || 'Hoàn tất Scrape & Extract All.');
    showAdminToast(res.message || 'Đã hoàn tất Scrape & Extract All!');
    await Promise.all([loadAdminEvents(), loadFanpages({ force: true })]);
  } catch (err) {
    setAdminStatus(`Lỗi: ${err.message}`);
    showAdminToast(err.message, 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = 'Scrape & Extract All';
  }
}

async function rescrapeSingleFanpage(fanpageId, slug) {
  const limitInput = document.getElementById(`fpLimit_${fanpageId}`);
  const limit = Math.max(1, Math.min(50, Number(limitInput?.value || 5)));
  const forceRecheck = Boolean(document.getElementById('globalForceRecheck')?.checked);
  const btn = document.getElementById(`fpRescrapeBtn_${fanpageId}`);

  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Đang chạy...';
  }
  setAdminStatus(`Đang rescrape ${limit} bài viết mới nhất từ ${slug}...`);
  try {
    const res = await adminApiJson('/api/admin/refetch-extract', {
      method: 'POST',
      body: JSON.stringify({ fanpage: String(fanpageId), limit, force_recheck: forceRecheck }),
    });
    setAdminStatus(res.message || `Đã rescrape ${slug}.`);
    showAdminToast(res.message || `Đã rescrape ${slug}!`);
    await Promise.all([loadFanpages({ force: true }), loadAdminEvents()]);
  } catch (err) {
    setAdminStatus(`Lỗi rescrape ${slug}: ${err.message}`);
    showAdminToast(err.message, 'error');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = 'Rescrape';
    }
  }
}

async function rescrapeSelectedFanpages() {
  const selectedFps = adminState.fanpages.filter((fp) => adminState.selectedFanpages.has(Number(fp.id)));
  if (!selectedFps.length) {
    showAdminToast('Vui lòng chọn ít nhất 1 fanpage để scrape.', 'error');
    return;
  }

  const defaultLimit = Math.max(1, Math.min(50, Number(document.getElementById('globalScrapeLimit')?.value || 5)));
  const forceRecheck = Boolean(document.getElementById('globalForceRecheck')?.checked);
  const fanpages = [];
  const fanpageLimits = {};

  for (const fp of selectedFps) {
    const idStr = String(fp.id);
    fanpages.push(idStr);
    const limitInput = document.getElementById(`fpLimit_${fp.id}`);
    const rowLimit = Math.max(1, Math.min(50, Number(limitInput?.value || defaultLimit)));
    fanpageLimits[idStr] = rowLimit;
  }

  adminState.batchScrapeRunning = true;
  updateFanpageSelectionUI();
  selectedFps.forEach((fp) => {
    const rowBtn = document.getElementById(`fpRescrapeBtn_${fp.id}`);
    if (rowBtn) {
      rowBtn.disabled = true;
      rowBtn.textContent = 'Đang chờ...';
    }
  });

  setAdminStatus(`Đang xếp hàng scrape cho ${selectedFps.length} fanpage đã chọn...`);
  try {
    const res = await adminApiJson('/api/admin/refetch-extract', {
      method: 'POST',
      body: JSON.stringify({
        fanpages,
        limit: defaultLimit,
        fanpage_limits: fanpageLimits,
        force_recheck: forceRecheck,
      }),
    });
    adminState.selectedFanpages.clear();
    setAdminStatus(res.message || `Đã hoàn tất scrape ${selectedFps.length} fanpage.`);
    showAdminToast(res.message || `Đã hoàn tất scrape ${selectedFps.length} fanpage!`);
    await Promise.all([loadFanpages({ force: true }), loadAdminEvents()]);
  } catch (err) {
    setAdminStatus(`Lỗi scrape hàng loạt: ${err.message}`);
    showAdminToast(err.message, 'error');
  } finally {
    adminState.batchScrapeRunning = false;
    selectedFps.forEach((fp) => {
      const rowBtn = document.getElementById(`fpRescrapeBtn_${fp.id}`);
      if (rowBtn) {
        rowBtn.disabled = false;
        rowBtn.textContent = 'Rescrape';
      }
    });
    updateFanpageSelectionUI();
  }
}

/* ==========================================================================
   TAB 3: RECEIVE INBOX
   ========================================================================== */

async function loadInboxMessages() {
  const listEl = document.getElementById('inboxMessagesList');
  _setAdminBtnSpinning('adminRefreshInboxBtn', true);
  try {
    const data = await adminApiJson('/api/inbox?limit=50');
    const msgs = data.messages || [];
    adminState.inboxMessages = msgs;
    const badge = document.getElementById('inboxCountBadge');
    if (badge) badge.textContent = `${msgs.length} thư`;

    if (!msgs.length) {
      listEl.innerHTML = `<div class="empty-box">Chưa có email nào trong hộp thư.</div>`;
      return;
    }

    listEl.innerHTML = msgs
      .map((m) => {
        const st = String(m.status || 'created').toLowerCase();
        const stClass = ['updated', 'duplicate', 'ignored'].includes(st) ? st : '';
        const when = formatDateTimeFull(m.received_at || m.created_at);
        const changes = m.changes && Object.keys(m.changes).length
          ? `<div class="inbox-changes">Cập nhật: ${escapeHtml(JSON.stringify(m.changes))}</div>`
          : '';
        return `
          <div class="inbox-item">
            <div class="inbox-item-head">
              <div class="inbox-subject">${escapeHtml(m.subject || '(Không có tiêu đề)')}</div>
              <span class="status-pill ${stClass}">${escapeHtml(st)}</span>
            </div>
            <div class="inbox-meta">
              Từ: <strong>${escapeHtml(m.sender || 'Ẩn danh')}</strong> · Client: ${escapeHtml(m.client_id || 'anonymous')} · ${escapeHtml(when)}
            </div>
            <div class="inbox-body-preview">${escapeHtml(m.content || '')}</div>
            ${changes}
          </div>
        `;
      })
      .join('');
  } catch (err) {
    listEl.innerHTML = `<div class="empty-box" style="color:var(--danger);">Lỗi tải hộp thư: ${escapeHtml(err.message)}</div>`;
  } finally {
    _setAdminBtnSpinning('adminRefreshInboxBtn', false);
  }
}

async function submitInboxEmail() {
  const sender = document.getElementById('inboxSender').value.trim();
  const subject = document.getElementById('inboxSubject').value.trim();
  const client_id = document.getElementById('inboxClientId').value.trim() || 'anonymous';
  const content = document.getElementById('inboxContent').value.trim();

  if (!content) {
    showAdminToast('Vui lòng nhập nội dung email.', 'error');
    return;
  }

  const btn = document.getElementById('inboxSubmitBtn');
  btn.disabled = true;
  btn.textContent = 'Đang phân tích & trích xuất...';
  try {
    const res = await adminApiJson('/api/inbox', {
      method: 'POST',
      body: JSON.stringify({ sender: sender || null, subject, client_id, content }),
    });
    showAdminToast(`Đã xử lý email (${res.status || 'ok'})!`);
    document.getElementById('inboxSubject').value = '';
    document.getElementById('inboxContent').value = '';
    await Promise.all([loadInboxMessages(), loadAdminEvents()]);
  } catch (err) {
    showAdminToast(err.message, 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = 'Nhận & Trích xuất Email';
  }
}

/* ==========================================================================
   MODALS & WEBSOCKET
   ========================================================================== */

function openAdminModal(id) {
  const el = document.getElementById(id);
  if (el) el.hidden = false;
}

function closeAdminModal(id) {
  const el = document.getElementById(id);
  if (el) el.hidden = true;
}

function onAdminBackdropClick(event, id) {
  if (event.target === event.currentTarget) closeAdminModal(id);
}

function connectAdminWebSocket() {
  const pill = document.getElementById('wsStatusPill');
  const text = document.getElementById('wsStatusText');
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  try {
    const ws = new WebSocket(`${proto}//${window.location.host}/ws`);
    adminState.ws = ws;
    ws.onopen = () => {
      pill?.classList.add('connected');
      if (text) text.textContent = 'Đã kết nối';
    };
    ws.onclose = () => {
      pill?.classList.remove('connected');
      if (text) text.textContent = 'Mất kết nối';
    };
    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.event === 'scrape_progress') {
          renderScrapeProgress(msg);
          if (msg.message) setAdminStatus(msg.message);
          return;
        }
        if (msg.message) setAdminStatus(msg.message);
        if (msg.event === 'fanpage_submitted') {
          showAdminToast(msg.message || 'Sinh viên vừa đóng góp Fanpage mới!');
          invalidateFanpagesCache();
          scheduleFanpagesRefresh();
          loadAdminEvents();
        } else if (msg.event === 'inbox_updated') {
          loadInboxMessages();
          loadPendingInboxEvents();
          loadAdminEvents();
        } else if (msg.refresh_tree || msg.event === 'new_posts' || msg.event === 'events_updated') {
          loadAdminEvents();
          invalidateFanpagesCache();
          scheduleFanpagesRefresh();
        }
      } catch (e) {}
    };
  } catch (e) {
    if (text) text.textContent = 'Offline';
  }
}

async function classifyUnclassifiedEvents() {
  const btn = document.getElementById('classifyUnclassifiedBtn');
  const origText = btn ? btn.textContent : 'Phân loại sự kiện (CLF)';
  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Đang chạy CLF...';
  }
  setAdminStatus('Đang truy vấn các sự kiện có category = null và chạy CLF...');
  renderClassifyProgress({ running: true, message: 'Đang phân loại các sự kiện chưa có mục (CLF)...' });
  try {
    const res = await adminApiJson('/api/admin/classify', {
      method: 'POST',
      body: JSON.stringify({ only_unclassified: true }),
    });
    const scanned = Number(res.scanned || 0);
    const updated = Number(res.updated || 0);
    const sc = res.status_counts || {};
    const detailParts = [];
    if (sc.PREDICTED) detailParts.push(`PREDICTED: ${sc.PREDICTED}`);
    if (sc.NEEDS_REVIEW) detailParts.push(`NEEDS_REVIEW: ${sc.NEEDS_REVIEW}`);
    if (sc.NO_MATCH) detailParts.push(`NO_MATCH: ${sc.NO_MATCH}`);
    if (sc.SKIPPED_NOT_EVENT) detailParts.push(`SKIPPED: ${sc.SKIPPED_NOT_EVENT}`);
    const detailSuffix = detailParts.length ? ` (${detailParts.join(', ')})` : '';
    let msg;
    if (res.note) {
      msg = `Đã quét ${scanned} sự kiện (category = null): ${res.note}.`;
    } else if (scanned === 0) {
      msg = 'Không có sự kiện nào có category = null cần phân loại.';
    } else {
      msg = `Đã chạy CLF trên ${scanned} sự kiện (category = null): cập nhật ${updated} sự kiện${detailSuffix}.`;
    }
    setAdminStatus(msg);
    renderClassifyProgress({
      running: false,
      error: Boolean(res.note),
      scanned,
      updated,
      message: msg,
    });
    showAdminToast(msg, res.note ? 'error' : 'success');
    if (updated > 0) {
      await loadAdminEvents();
    }
  } catch (err) {
    const errMsg = `Lỗi chạy CLF: ${err.message}`;
    setAdminStatus(errMsg);
    renderClassifyProgress({ running: false, error: true, message: errMsg });
    showAdminToast(err.message || 'Không thể chạy phân loại CLF.', 'error');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = origText;
    }
  }
}

async function downloadCurrentDatabase() {
  const btn = document.getElementById('downloadDbBtn');
  const origHtml = btn ? btn.innerHTML : '';
  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Đang xuất DB...';
  }
  setAdminStatus('Đang trích xuất bản sao cơ sở dữ liệu hiện tại...');
  try {
    const adminToken = sessionStorage.getItem('adminToken') || '';
    const res = await fetch('/api/admin/download-drl-db', {
      method: 'GET',
      credentials: 'same-origin',
      headers: {
        'ngrok-skip-browser-warning': 'true',
        ...(adminToken ? { 'X-Admin-Token': adminToken } : {}),
      },
    });
    if (res.status === 401) {
      window.location.href = '/login';
      return;
    }
    if (!res.ok) {
      let detail = res.statusText || 'Không thể tải DB';
      try {
        const errJson = await res.json();
        detail = errJson.detail || errJson.message || detail;
      } catch (_) {}
      throw new Error(detail);
    }
    const blob = await res.blob();
    const now = new Date();
    const pad = (n) => String(n).padStart(2, '0');
    const stamp = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}_${pad(now.getHours())}${pad(now.getMinutes())}`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `drl_database_${stamp}.db`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    setAdminStatus('Đã xuất và tải xuống cơ sở dữ liệu thành công.');
    showAdminToast('Đã tải xuống bản sao DB hiện tại!');
  } catch (err) {
    setAdminStatus(`Lỗi tải DB: ${err.message}`);
    showAdminToast(err.message || 'Không thể tải cơ sở dữ liệu.', 'error');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = origHtml;
    }
  }
}

function onAdminCriteriaChange() {
  const sel = document.getElementById('adminManualCategorySelect');
  const noteEl = document.getElementById('adminCriteriaScopeNote');
  const crdEl = document.getElementById('adminManualCreditInput');
  if (!sel) return;
  const opt = sel.options[sel.selectedIndex];
  if (!opt) return;
  const note = opt.getAttribute('data-note') || '';
  const pts = opt.getAttribute('data-points') || '';
  if (noteEl) noteEl.textContent = note;
  if (crdEl && pts !== '') crdEl.value = pts;
}

async function loadRubricCriteria() {
  try {
    adminState.rubricCriteria = await adminApiJson('/api/admin/rubric-criteria');
  } catch (_) {
    adminState.rubricCriteria = null;
  }
}

let _progressHideTimer = null;

function _clearProgressHideTimer() {
  if (_progressHideTimer !== null) {
    window.clearTimeout(_progressHideTimer);
    _progressHideTimer = null;
  }
}

function _scheduleProgressAutoHide(delayMs = 6000) {
  _clearProgressHideTimer();
  _progressHideTimer = window.setTimeout(() => {
    const wrap = document.getElementById('adminScrapeProgressWrap');
    if (wrap) wrap.hidden = true;
    _progressHideTimer = null;
  }, delayMs);
}

function renderScrapeProgress(prog) {
  const wrap = document.getElementById('adminScrapeProgressWrap');
  const fill = document.getElementById('adminScrapeProgressFill');
  const txt = document.getElementById('adminScrapeProgressText');
  const pctEl = document.getElementById('adminScrapeProgressPct');
  const countsEl = document.getElementById('adminScrapeProgressCounts');
  const stepsEl = document.getElementById('adminScrapeSteps');
  const stepScrape = document.getElementById('adminStepScrape');
  const stepExtract = document.getElementById('adminStepExtract');
  const trackEl = fill?.parentElement;
  if (!wrap || !fill || !txt || !pctEl) return;

  if (!prog || (!prog.running && prog.stage === 'idle')) {
    _clearProgressHideTimer();
    wrap.hidden = true;
    return;
  }

  _clearProgressHideTimer();
  const pct = Math.max(0, Math.min(100, Number(prog.percent || 0)));
  const stage = String(prog.stage || 'starting').toLowerCase();
  wrap.hidden = false;
  fill.classList.remove('is-indeterminate', 'is-error');
  fill.style.width = `${pct}%`;
  if (trackEl) trackEl.setAttribute('aria-valuenow', String(pct));

  pctEl.hidden = false;
  pctEl.textContent = `${pct}%`;

  const countParts = [
    `${Number(prog.completed || 0)}/${Number(prog.total || 0)} fanpage`,
    `${Number(prog.posts_fetched || 0)} bài`,
    `${Number(prog.events_found || 0)} sự kiện`,
  ];
  const errCount = Number(prog.errors || 0);
  if (errCount > 0) countParts.push(`${errCount} lỗi`);
  if (countsEl) countsEl.textContent = countParts.join(' · ');

  txt.textContent = prog.message || 'Đang thu thập & trích xuất...';

  if (stepsEl && stepScrape && stepExtract) {
    stepsEl.hidden = false;
    stepScrape.classList.remove('is-active', 'is-done');
    stepExtract.classList.remove('is-active', 'is-done');
    if (stage === 'done') {
      stepScrape.classList.add('is-done');
      stepExtract.classList.add('is-done');
    } else if (stage === 'extracting' || stage === 'syncing') {
      stepScrape.classList.add('is-done');
      stepExtract.classList.add('is-active');
    } else {
      stepScrape.classList.add('is-active');
    }
  }

  if (!prog.running && stage === 'done') {
    _scheduleProgressAutoHide(6000);
  }
}

function renderClassifyProgress({ running = false, error = false, scanned = 0, updated = 0, message = '' } = {}) {
  const wrap = document.getElementById('adminScrapeProgressWrap');
  const fill = document.getElementById('adminScrapeProgressFill');
  const txt = document.getElementById('adminScrapeProgressText');
  const pctEl = document.getElementById('adminScrapeProgressPct');
  const countsEl = document.getElementById('adminScrapeProgressCounts');
  const stepsEl = document.getElementById('adminScrapeSteps');
  const trackEl = fill?.parentElement;
  if (!wrap || !fill || !txt || !pctEl) return;

  _clearProgressHideTimer();
  wrap.hidden = false;
  if (stepsEl) stepsEl.hidden = true;
  txt.textContent = message || 'Đang phân loại sự kiện (CLF)...';

  if (running) {
    fill.classList.remove('is-error');
    fill.classList.add('is-indeterminate');
    fill.style.width = '';
    if (trackEl) trackEl.removeAttribute('aria-valuenow');
    pctEl.hidden = true;
    if (countsEl) countsEl.textContent = '1 bước · CLF';
    return;
  }

  fill.classList.remove('is-indeterminate');
  fill.classList.toggle('is-error', Boolean(error));
  fill.style.width = '100%';
  if (trackEl) trackEl.setAttribute('aria-valuenow', '100');
  pctEl.hidden = false;
  pctEl.textContent = error ? 'Lỗi' : '100%';
  if (countsEl) {
    countsEl.textContent = error ? '' : `Quét ${scanned} · Cập nhật ${updated} sự kiện`;
  }
  _scheduleProgressAutoHide(6000);
}

async function loadInitialScrapeStatus() {
  try {
    const prog = await adminApiJson('/api/admin/scrape-status');
    if (prog && prog.running) renderScrapeProgress(prog);
  } catch (_) {}
}

async function loadPendingInboxEvents() {
  const listEl = document.getElementById('pendingInboxModerationList');
  const badge = document.getElementById('pendingInboxBadge');
  const navBadge = document.getElementById('navInboxPendingBadge');
  try {
    const data = await adminApiJson('/api/admin/inbox/pending');
    const items = data.events || [];
    if (badge) badge.textContent = `${items.length} chờ duyệt`;
    if (navBadge) {
      navBadge.textContent = String(items.length);
      navBadge.hidden = items.length <= 0;
    }
    if (!listEl) return;
    if (!items.length) {
      listEl.innerHTML = `<div class="empty-box">Không có sự kiện nào đang chờ duyệt.</div>`;
      return;
    }
    listEl.innerHTML = items
      .map(
        (ev) => `
          <div class="inbox-item">
            <div class="inbox-item-head">
              <div class="inbox-subject">#${Number(ev.event_id)} · ${escapeHtml(ev.title || '(Chưa có tiêu đề)')}</div>
              <span class="status-pill updated">Chờ duyệt</span>
            </div>
            <div class="inbox-meta">
              Nguồn: <strong>${escapeHtml(ev.sources || 'Email')}</strong> · ${escapeHtml(ev.location || 'Đang cập nhật')}
            </div>
            <div class="inbox-body-preview">${escapeHtml((ev.description || '').slice(0, 260))}</div>
            <div style="display:flex; gap:8px; margin-top:10px;">
              <button type="button" class="btn btn-primary btn-sm" onclick="moderateInboxEvent(${Number(ev.event_id)}, 'approve')">Duyệt &amp; Hiển thị</button>
              <button type="button" class="btn btn-danger-soft btn-sm" onclick="moderateInboxEvent(${Number(ev.event_id)}, 'reject')">Từ chối</button>
            </div>
          </div>
        `
      )
      .join('');
  } catch (err) {
    if (listEl) listEl.innerHTML = `<div class="empty-box" style="color:var(--danger);">Lỗi tải danh sách chờ duyệt: ${escapeHtml(err.message)}</div>`;
  }
}

async function moderateInboxEvent(eventId, action) {
  try {
    await adminApiJson(`/api/admin/events/${Number(eventId)}/moderate`, {
      method: 'POST',
      body: JSON.stringify({ action }),
    });
    showAdminToast(action === 'approve' ? `Đã duyệt sự kiện #${eventId}!` : `Đã từ chối sự kiện #${eventId}.`);
    await Promise.all([loadPendingInboxEvents(), loadAdminEvents()]);
  } catch (err) {
    showAdminToast(err.message || 'Không thể kiểm duyệt sự kiện.', 'error');
  }
}

document.addEventListener('DOMContentLoaded', () => {
  loadAdminEvents();
  loadFanpages();
  loadRubricCriteria();
  loadPendingInboxEvents();
  loadInitialScrapeStatus();
  connectAdminWebSocket();
});
