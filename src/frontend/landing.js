/* ==========================================================================
   No lệ ĐRL — Architectural Minimalist Landing Page (`src/frontend/landing.js`)
   Strict DOM builders (textContent only, zero raw HTML injection) + live demos
   ========================================================================== */

(function () {
  'use strict';

  /* ------------------------------------------------------------------------
     1. Fallback Data & Constants
     ------------------------------------------------------------------------ */
  const FALLBACK_STATS = {
    total_events: 116,
    total_fanpages: 9,
    rubric_groups: 5,
    rubric_items: 51,
  };

  const FALLBACK_EVENTS = [
    {
      event_id: 1001,
      title: 'Hội thảo Nghiên cứu Khoa học sinh viên Khoa CNTT',
      category_group: 'C1',
      min_credit: 5,
      is_online: false,
      event_start_datetime: '2026-04-24T14:00:00',
      reg_end_datetime: '2026-04-22T23:59:00',
      source_type: 'facebook',
    },
    {
      event_id: 1002,
      title: 'Ngày hội Hiến máu nhân đạo Toàn trường HCMUS',
      category_group: 'C3',
      min_credit: 5,
      is_online: false,
      event_start_datetime: '2026-04-27T07:30:00',
      reg_end_datetime: '2026-04-25T17:00:00',
      source_type: 'email',
    },
    {
      event_id: 1003,
      title: 'Workshop Viết CV & Phỏng vấn thực tập',
      category_group: 'C3',
      min_credit: 4,
      is_online: true,
      event_start_datetime: '2026-04-29T19:00:00',
      reg_end_datetime: '2026-04-28T20:00:00',
      source_type: 'facebook',
    },
    {
      event_id: 1004,
      title: 'Tập huấn Quy chế học vụ & Đánh giá ĐRL học kỳ',
      category_group: 'C2',
      min_credit: 4,
      is_online: true,
      event_start_datetime: '2026-05-02T09:00:00',
      reg_end_datetime: '2026-05-01T18:00:00',
      source_type: 'email',
    },
    {
      event_id: 1005,
      title: 'Cuộc thi Lập trình Giải thuật sinh viên HCMUS',
      category_group: 'C1',
      min_credit: 6,
      is_online: false,
      event_start_datetime: '2026-05-05T08:00:00',
      reg_end_datetime: '2026-05-03T22:00:00',
      source_type: 'facebook',
    },
    {
      event_id: 1006,
      title: 'Chiến dịch Chủ nhật Xanh — Cơ sở Linh Trung',
      category_group: 'C4',
      min_credit: 5,
      is_online: false,
      event_start_datetime: '2026-05-10T07:00:00',
      reg_end_datetime: '2026-05-08T17:00:00',
      source_type: 'email',
    },
  ];

  const RUBRIC_GROUPS = [
    { num: 1, id: 'Mục 1', label: 'Mục 1 · Học tập', base: 22, cap: 30, color: '#FF7E5F' },
    { num: 2, id: 'Mục 2', label: 'Mục 2 · Nội quy', base: 18, cap: 20, color: '#3B8C66' },
    { num: 3, id: 'Mục 3', label: 'Mục 3 · Xã hội', base: 15, cap: 25, color: '#D99630' },
    { num: 4, id: 'Mục 4', label: 'Mục 4 · Cộng đồng', base: 14, cap: 25, color: '#527DA3' },
    { num: 5, id: 'Mục 5', label: 'Mục 5 · Cán bộ', base: 5, cap: 30, color: '#A86B84' },
  ];

  const DEFAULT_PET_STATES = {
    idle: ['frame_r0_c0.png', 'frame_r0_c1.png', 'frame_r0_c2.png', 'frame_r0_c3.png', 'frame_r0_c4.png'],
    urgent: ['frame_r0_c5.png', 'frame_r0_c6.png', 'frame_r0_c7.png', 'frame_r1_c0.png', 'frame_r1_c1.png', 'frame_r1_c2.png', 'frame_r1_c3.png'],
    recommend: ['frame_r1_c4.png', 'frame_r1_c5.png', 'frame_r1_c6.png', 'frame_r1_c7.png'],
    celebrate: ['frame_r2_c0.png', 'frame_r2_c1.png', 'frame_r2_c2.png', 'frame_r2_c3.png'],
    conflict: ['frame_r2_c4.png', 'frame_r2_c5.png', 'frame_r2_c6.png', 'frame_r2_c7.png', 'frame_r3_c0.png', 'frame_r3_c1.png', 'frame_r3_c2.png', 'frame_r3_c3.png'],
    focus: ['frame_r3_c4.png', 'frame_r3_c5.png', 'frame_r3_c6.png', 'frame_r3_c7.png'],
  };

  const PET_MOOD_SPEECH = {
    idle: 'Tiến độ học kỳ đang ổn, nghỉ tay chút nhé.',
    recommend: 'Chiều T5 bạn trống lịch, có workshop Mục 3 cộng 5đ.',
    urgent: 'Hạn đăng ký Hiến máu còn dưới 24 giờ đó!',
    conflict: 'Tọa đàm sáng T4 bị trùng giờ môn Cơ sở dữ liệu.',
    celebrate: 'Tuyệt quá, bạn vừa chạm mốc 80 điểm xếp loại Tốt!',
    focus: 'Đang trong giờ học, mình giữ yên lặng giúp bạn tập trung.',
  };

  const SAFE_FRAME_RE = /^[a-zA-Z0-9_.-]+\.png$/;

  /* ------------------------------------------------------------------------
     2. DOM & Formatting Helpers
     ------------------------------------------------------------------------ */
  function createEl(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined && text !== null) el.textContent = String(text);
    return el;
  }

  function formatShortDate(raw) {
    if (!raw || typeof raw !== 'string') return '';
    const trimmed = raw.trim();
    if (!trimmed) return '';
    const parsed = new Date(trimmed);
    if (Number.isNaN(parsed.getTime())) return '';
    const dd = String(parsed.getDate()).padStart(2, '0');
    const mm = String(parsed.getMonth() + 1).padStart(2, '0');
    return `${dd}/${mm}`;
  }

  function extractGroupNum(group) {
    const match = String(group || '').trim().match(/([1-5])/);
    return match ? Number(match[1]) : 0;
  }

  function normalizeGroup(group) {
    const num = extractGroupNum(group);
    return num ? `Mục ${num}` : '';
  }

  /* ------------------------------------------------------------------------
     3. Header Mobile Drawer, Smooth Section Anchors & Scroll-Spy (P0)
     ------------------------------------------------------------------------ */
  function initHeaderAndScrollSpy() {
    const header = document.getElementById('siteHeader');
    const menuBtn = document.getElementById('mobileMenuBtn');
    const drawer = document.getElementById('mobileNavDrawer');
    const navLinks = Array.from(
      document.querySelectorAll('.nav-link[data-section], .mobile-nav-link[data-section]')
    );
    const sectionIds = ['p1-intro', 'p2-aggregate', 'p2-predict', 'p2-schedule', 'p2-companion'];
    const sections = sectionIds.map((id) => document.getElementById(id)).filter(Boolean);
    const reducedMotionQuery = window.matchMedia
      ? window.matchMedia('(prefers-reduced-motion: reduce)')
      : null;

    function setDrawerOpen(open) {
      if (!menuBtn || !drawer) return;
      drawer.hidden = !open;
      menuBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
      menuBtn.setAttribute('aria-label', open ? 'Đóng menu điều hướng' : 'Mở menu điều hướng');
    }

    if (menuBtn && drawer) {
      menuBtn.addEventListener('click', () => setDrawerOpen(drawer.hidden));
      drawer.querySelectorAll('a').forEach((link) => {
        link.addEventListener('click', () => setDrawerOpen(false));
      });
      document.addEventListener('keydown', (evt) => {
        if (evt.key === 'Escape' && !drawer.hidden) {
          setDrawerOpen(false);
          menuBtn.focus();
        }
      });
    }

    function setActiveSection(activeId) {
      navLinks.forEach((link) => {
        const isMatch = link.getAttribute('data-section') === activeId;
        link.classList.toggle('is-active', isMatch);
        if (isMatch) {
          link.setAttribute('aria-current', 'location');
        } else {
          link.removeAttribute('aria-current');
        }
      });
    }

    const SECTION_LABELS = {
      'p1-intro': 'Giới thiệu',
      'p2-aggregate': 'Tổng hợp',
      'p2-predict': 'Tính điểm',
      'p2-schedule': 'Đề xuất lịch',
      'p2-companion': 'Bạn đồng hành',
    };

    const sectionArrows = sections.map((sec) => {
      const arrow = sec.querySelector('.section-next-arrow');
      if (arrow) {
        arrow.dataset.nextHref = arrow.getAttribute('href') || '';
        arrow.dataset.nextLabel = arrow.getAttribute('aria-label') || '';
      }
      return arrow;
    });

    function updateSectionArrows(activeId) {
      const focusedIndex = sections.findIndex((sec) => sec.id === activeId);
      if (focusedIndex < 0) return;

      sections.forEach((sec, idx) => {
        const arrow = sectionArrows[idx];
        if (!arrow) return;
        const isAboveFocused = idx < focusedIndex;
        arrow.classList.toggle('is-up', isAboveFocused);
        if (isAboveFocused) {
          arrow.setAttribute('href', `#${sec.id}`);
          const label = SECTION_LABELS[sec.id] || 'phần trước';
          arrow.setAttribute('aria-label', `Lên phần ${label}`);
        } else {
          if (arrow.dataset.nextHref) {
            arrow.setAttribute('href', arrow.dataset.nextHref);
          }
          if (arrow.dataset.nextLabel) {
            arrow.setAttribute('aria-label', arrow.dataset.nextLabel);
          }
        }
      });
    }

    function setFocusedSection(activeId) {
      sections.forEach((sec) => {
        sec.classList.toggle('is-focused', sec.id === activeId);
      });
      updateSectionArrows(activeId);
      setActiveSection(activeId);
    }

    function computeCenteredSectionId() {
      if (sections.length === 0) return null;
      const headerHeight = header ? header.offsetHeight : 64;
      if (window.scrollY <= 24) {
        return sections[0].id;
      }
      const docBottom = window.scrollY + window.innerHeight;
      if (docBottom >= document.documentElement.scrollHeight - 24) {
        return sections[sections.length - 1].id;
      }
      const viewportCenter = headerHeight + (window.innerHeight - headerHeight) / 2;
      let bestId = sections[0].id;
      let bestDist = Infinity;
      sections.forEach((sec) => {
        const rect = sec.getBoundingClientRect();
        const secCenter = rect.top + rect.height / 2;
        const dist = Math.abs(secCenter - viewportCenter);
        if (dist < bestDist) {
          bestDist = dist;
          bestId = sec.id;
        }
      });
      return bestId;
    }

    function scrollToSectionTarget(target) {
      const headerHeight = header ? header.offsetHeight : 64;
      const rect = target.getBoundingClientRect();
      const absTop = rect.top + window.scrollY;
      const availableHeight = Math.max(0, window.innerHeight - headerHeight);
      let targetY;

      if (target.id === 'p1-intro') {
        targetY = 0;
      } else if (target.id === 'p3-footer' && target.offsetHeight <= availableHeight) {
        const absBottom = rect.bottom + window.scrollY;
        targetY = Math.max(0, Math.round(absBottom - window.innerHeight));
      } else if (target.offsetHeight < availableHeight) {
        const centeredOffset = Math.round((availableHeight - target.offsetHeight) / 2);
        targetY = Math.max(0, Math.round(absTop - headerHeight - centeredOffset));
      } else {
        targetY = Math.max(0, Math.round(absTop - headerHeight));
      }

      const prefersReduced = Boolean(reducedMotionQuery && reducedMotionQuery.matches);
      window.scrollTo({
        top: targetY,
        behavior: prefersReduced ? 'auto' : 'smooth',
      });
    }

    const anchorSelectors = [
      '.section-next-arrow[href^="#"]',
      '.nav-link[href^="#"]',
      '.mobile-nav-link[href^="#"]',
      '.brand-link[href^="#"]',
      '.feature-tile[href^="#"]',
    ].join(', ');

    document.querySelectorAll(anchorSelectors).forEach((anchor) => {
      anchor.addEventListener('click', (evt) => {
        const href = anchor.getAttribute('href') || '';
        if (!href.startsWith('#') || href.length < 2) return;
        const targetId = href.slice(1);
        const target = document.getElementById(targetId);
        if (!target) return;

        evt.preventDefault();
        scrollToSectionTarget(target);

        if (sectionIds.includes(targetId)) {
          setFocusedSection(targetId);
        }

        try {
          window.history.replaceState(null, '', `#${targetId}`);
        } catch (_err) {
          // Ignore history errors in restricted browsing contexts
        }
      });
    });

    const backToTopBtn = document.getElementById('backToTopBtn');

    function updateBackToTopVisibility() {
      if (!backToTopBtn) return;
      backToTopBtn.classList.toggle('is-visible', window.scrollY > 240);
    }

    if (backToTopBtn) {
      backToTopBtn.addEventListener('click', () => {
        const prefersReduced = Boolean(reducedMotionQuery && reducedMotionQuery.matches);
        window.scrollTo({
          top: 0,
          behavior: prefersReduced ? 'auto' : 'smooth',
        });
        setFocusedSection('p1-intro');
        try {
          window.history.replaceState(null, '', '#p1-intro');
        } catch (_err) {
          // Ignore history errors in restricted browsing contexts
        }
      });
    }

    let rafPending = false;
    function scheduleFocusUpdate() {
      if (rafPending) return;
      rafPending = true;
      window.requestAnimationFrame(() => {
        rafPending = false;
        updateBackToTopVisibility();
        const bestId = computeCenteredSectionId();
        if (bestId) setFocusedSection(bestId);
      });
    }

    if (sections.length > 0) {
      const initialId = computeCenteredSectionId() || sections[0].id;
      setFocusedSection(initialId);
      updateBackToTopVisibility();
      window.addEventListener('scroll', scheduleFocusUpdate, { passive: true });
      window.addEventListener('resize', scheduleFocusUpdate, { passive: true });
    }
  }

  /* ------------------------------------------------------------------------
     3b. Center-Focus Spotlight (keep adjacent sections softly blurred)
     ------------------------------------------------------------------------ */
  function initSectionSnapReveal() {
    const snapSections = Array.from(document.querySelectorAll('.snap-section'));
    if (snapSections.length === 0) return;

    const reducedMotionQuery = window.matchMedia
      ? window.matchMedia('(prefers-reduced-motion: reduce)')
      : null;

    function applyFocusMode() {
      const reduced = Boolean(reducedMotionQuery && reducedMotionQuery.matches);
      document.documentElement.classList.toggle('has-focus-dim', !reduced);
      snapSections.forEach((sec) => sec.classList.add('is-inview'));
    }

    applyFocusMode();

    if (reducedMotionQuery && typeof reducedMotionQuery.addEventListener === 'function') {
      reducedMotionQuery.addEventListener('change', applyFocusMode);
    }
  }

  /* ------------------------------------------------------------------------
     4. P2a Live Stats & Scrollable Public Feed (max 20 + Register CTA)
     ------------------------------------------------------------------------ */
  function initAggregateFeed(onEventsChange) {
    const statTotalEvents = document.getElementById('statTotalEvents');
    const statTotalFanpages = document.getElementById('statTotalFanpages');
    const feedList = document.getElementById('aggregateFeedList');

    let currentEvents = FALLBACK_EVENTS.slice();

    function updateStats(stats) {
      const safe = stats && typeof stats === 'object' ? stats : {};
      const totalEvents = Number(safe.total_events);
      const totalFanpages = Number(safe.total_fanpages);

      if (statTotalEvents) {
        if (Number.isFinite(totalEvents) && totalEvents > 0) {
          statTotalEvents.textContent = totalEvents >= 10
            ? `${totalEvents.toLocaleString('vi-VN')}+`
            : `${totalEvents}`;
        } else {
          statTotalEvents.textContent = `${FALLBACK_STATS.total_events}+`;
        }
      }

      if (statTotalFanpages) {
        if (Number.isFinite(totalFanpages) && totalFanpages > 0) {
          statTotalFanpages.textContent = totalFanpages.toLocaleString('vi-VN');
        } else {
          statTotalFanpages.textContent = `${FALLBACK_STATS.total_fanpages}`;
        }
      }
    }

    function renderEventCard(ev) {
      const card = createEl('article', 'feed-card');

      const topRow = createEl('div', 'feed-card-top');
      const isEmail = ev.source_type === 'email';
      topRow.appendChild(
        createEl(
          'span',
          `source-tag${isEmail ? ' source-tag--email' : ''}`,
          isEmail ? 'Email' : 'Fanpage'
        )
      );

      const minCredit = Number(ev.min_credit);
      if (Number.isFinite(minCredit) && minCredit > 0) {
        topRow.appendChild(createEl('span', 'feed-credit', `+${minCredit}đ`));
      }
      card.appendChild(topRow);

      const titleText = typeof ev.title === 'string' && ev.title.trim()
        ? ev.title.trim()
        : 'Hoạt động sinh viên HCMUS';
      card.appendChild(createEl('h3', 'feed-card-title', titleText));

      const metaParts = [];
      const groupCode = normalizeGroup(ev.category_group);
      if (groupCode) metaParts.push(groupCode);
      metaParts.push(ev.is_online ? 'Trực tuyến' : 'Trực tiếp');

      const regDate = formatShortDate(ev.reg_end_datetime);
      const startDate = formatShortDate(ev.event_start_datetime);
      if (regDate) {
        metaParts.push(`Hạn ${regDate}`);
      } else if (startDate) {
        metaParts.push(startDate);
      }

      card.appendChild(createEl('p', 'feed-card-meta', metaParts.join(' · ')));
      return card;
    }

    function renderMoreRegisterCta() {
      const row = createEl('div', 'feed-more-row');
      const link = createEl('a', 'feed-more-cta');
      link.href = '/login?tab=register';
      link.setAttribute('aria-label', 'Đăng ký tài khoản để xem thêm hoạt động');
      link.appendChild(createEl('span', 'feed-more-icon', '+'));
      link.appendChild(createEl('span', null, 'Xem thêm hoạt động · Đăng ký'));
      row.appendChild(link);
      return row;
    }

    function renderFeed() {
      if (!feedList) return;
      feedList.replaceChildren();

      const visible = currentEvents.slice(0, 20);

      if (visible.length === 0) {
        feedList.appendChild(
          createEl('div', 'feed-empty', 'Chưa có hoạt động công khai. Đăng ký để theo dõi đầy đủ.')
        );
        feedList.appendChild(renderMoreRegisterCta());
        return;
      }

      const fragment = document.createDocumentFragment();
      visible.forEach((ev) => fragment.appendChild(renderEventCard(ev)));
      fragment.appendChild(renderMoreRegisterCta());
      feedList.appendChild(fragment);
    }

    updateStats(FALLBACK_STATS);
    renderFeed();
    if (typeof onEventsChange === 'function') {
      onEventsChange(currentEvents);
    }

    fetch('/api/public/landing-summary?limit=20', { headers: { Accept: 'application/json' } })
      .then((res) => (res.ok ? res.json() : null))
      .then((payload) => {
        if (!payload || typeof payload !== 'object') return;
        updateStats(payload.stats);

        const liveEvents = Array.isArray(payload.sample_events)
          ? payload.sample_events.filter(
              (item) => item && typeof item === 'object' && typeof item.title === 'string' && item.title.trim()
            )
          : [];

        if (liveEvents.length > 0) {
          currentEvents = liveEvents.map((ev) => ({
            event_id: ev.event_id,
            title: ev.title,
            category: ev.category || '',
            category_group: ev.category_group || '',
            min_credit: Number(ev.min_credit) || 0,
            is_online: Boolean(ev.is_online),
            event_start_datetime: ev.event_start_datetime || '',
            reg_end_datetime: ev.reg_end_datetime || '',
            source_type: ev.source_type === 'email' ? 'email' : 'facebook',
          }));
          renderFeed();
          if (typeof onEventsChange === 'function') {
            onEventsChange(currentEvents);
          }
        }
      })
      .catch(() => {
        // Silently retain clean Vietnamese fallback events
      });
  }

  /* ------------------------------------------------------------------------
     5. P2b Interactive Rubric Predictor & Overview-Style Horseshoe Gauge
     ------------------------------------------------------------------------ */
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

  function renderPredictHorseshoeGauge(svg, groupStates) {
    if (!svg || !Array.isArray(groupStates) || groupStates.length === 0) return;
    const svgNs = 'http://www.w3.org/2000/svg';
    svg.replaceChildren();

    const cx = 120;
    const cy = 108;
    const r = 84;
    const strokeW = 14;
    const startAngle = 138;
    const totalSweep = 264;
    const gapDeg = 6.5;
    const usableSweep = totalSweep - gapDeg * (groupStates.length - 1);
    const sumMax = groupStates.reduce((acc, g) => acc + Math.max(1, g.cap), 0);

    let cursor = startAngle;

    groupStates.forEach((group) => {
      const maxC = Math.max(1, group.cap);
      const achC = Math.min(maxC, Math.max(0, group.finalVal));
      const segSpan = (maxC / sumMax) * usableSweep;
      const segStart = cursor;
      const segEnd = cursor + segSpan;

      const trackPath = document.createElementNS(svgNs, 'path');
      trackPath.setAttribute('d', describeArc(cx, cy, r, segStart, segEnd));
      trackPath.setAttribute('fill', 'none');
      trackPath.setAttribute('stroke', group.color);
      trackPath.setAttribute('stroke-opacity', '0.20');
      trackPath.setAttribute('stroke-width', String(strokeW));
      trackPath.setAttribute('stroke-linecap', 'round');
      svg.appendChild(trackPath);

      if (achC > 0) {
        const ratio = Math.min(1, achC / maxC);
        const fillSpan = Math.max(1.8, segSpan * ratio);
        const fillPath = document.createElementNS(svgNs, 'path');
        fillPath.setAttribute('d', describeArc(cx, cy, r, segStart, segStart + fillSpan));
        fillPath.setAttribute('fill', 'none');
        fillPath.setAttribute('stroke', group.color);
        fillPath.setAttribute('stroke-width', String(strokeW));
        fillPath.setAttribute('stroke-linecap', 'round');
        svg.appendChild(fillPath);
      }

      cursor = segEnd + gapDeg;
    });
  }

  function initPredictSimulator() {
    const cardList = document.getElementById('predictScenarioList');
    const gaugeSvg = document.getElementById('predictGaugeSvg');
    const totalScoreEl = document.getElementById('predictTotalScore');
    const rankTextEl = document.getElementById('predictRankText');
    const joinedSummaryEl = document.getElementById('predictJoinedSummary');
    const capNoticeEl = document.getElementById('predictCapNotice');
    const rubricBarsEl = document.getElementById('predictRubricBars');

    if (!cardList || !rubricBarsEl) return { setSourceEvents: function () {} };

    let sampleItems = [];
    const joinedIds = new Set();

    function getRankLabel(score) {
      if (score >= 90) return 'Xuất sắc';
      if (score >= 80) return 'Tốt';
      if (score >= 65) return 'Khá';
      return 'Trung bình';
    }

    function normalizeSampleItems(events) {
      const pool = Array.isArray(events) && events.length > 0 ? events : FALLBACK_EVENTS;
      const withCredits = pool.filter((ev) => Number(ev.min_credit) > 0);
      const picked = (withCredits.length >= 4 ? withCredits : pool).slice(0, 4);

      return picked.map((ev, idx) => {
        const groupNum = extractGroupNum(ev.category_group) || extractGroupNum(ev.category) || ((idx % 4) + 1);
        const rawPoints = Math.max(2, Number(ev.min_credit) || 5);
        const regDate = formatShortDate(ev.reg_end_datetime);
        const startDate = formatShortDate(ev.event_start_datetime);
        const metaParts = [ev.is_online ? 'Trực tuyến' : 'Trực tiếp'];
        if (regDate) {
          metaParts.push(`Hạn ${regDate}`);
        } else if (startDate) {
          metaParts.push(startDate);
        }

        return {
          id: String(ev.event_id || idx + 1),
          title: typeof ev.title === 'string' && ev.title.trim() ? ev.title.trim() : `Hoạt động mẫu #${idx + 1}`,
          groupNum,
          groupLabel: `Mục ${groupNum}`,
          rawPoints,
          meta: metaParts.join(' · '),
        };
      });
    }

    function renderCards() {
      cardList.replaceChildren();
      const fragment = document.createDocumentFragment();

      sampleItems.forEach((item) => {
        const isJoined = joinedIds.has(item.id);
        const card = createEl('article', `sim-card${isJoined ? ' is-joined' : ''}`);
        card.setAttribute('data-sim-id', item.id);

        const top = createEl('div', 'sim-card-top');
        top.appendChild(createEl('span', 'sim-card-tag', item.groupLabel));
        top.appendChild(createEl('span', 'sim-card-credit', `+${item.rawPoints}đ`));
        card.appendChild(top);

        card.appendChild(createEl('h3', 'sim-card-title', item.title));

        const foot = createEl('div', 'sim-card-foot');
        foot.appendChild(createEl('span', 'sim-card-meta', item.meta));

        const joinBtn = createEl(
          'button',
          `sim-join-btn${isJoined ? ' is-joined' : ''}`,
          isJoined ? 'Đã tham gia' : 'Tham gia'
        );
        joinBtn.type = 'button';
        joinBtn.setAttribute('aria-pressed', isJoined ? 'true' : 'false');
        joinBtn.addEventListener('click', () => {
          if (joinedIds.has(item.id)) {
            joinedIds.delete(item.id);
          } else {
            joinedIds.add(item.id);
          }
          renderCards();
          updatePredictView();
        });
        foot.appendChild(joinBtn);

        card.appendChild(foot);
        fragment.appendChild(card);
      });

      cardList.appendChild(fragment);
    }

    function updatePredictView() {
      const rawAddedByGroup = { 1: 0, 2: 0, 3: 0, 4: 0, 5: 0 };
      let joinedCount = 0;

      sampleItems.forEach((item) => {
        if (joinedIds.has(item.id)) {
          joinedCount += 1;
          rawAddedByGroup[item.groupNum] = (rawAddedByGroup[item.groupNum] || 0) + item.rawPoints;
        }
      });

      let totalAddedCapped = 0;
      const capAlerts = [];

      const groupStates = RUBRIC_GROUPS.map((group) => {
        const rawAdded = rawAddedByGroup[group.num] || 0;
        const room = Math.max(0, group.cap - group.base);
        const added = Math.min(rawAdded, room);
        const finalVal = group.base + added;
        totalAddedCapped += added;

        if (rawAdded > room) {
          capAlerts.push(`Chạm trần ${group.id} (${group.cap}/${group.cap}) · chỉ cộng +${added}/${rawAdded}đ`);
        }

        return {
          ...group,
          added,
          finalVal,
        };
      });

      const baseTotal = RUBRIC_GROUPS.reduce((sum, g) => sum + g.base, 0);
      const newTotal = Math.min(100, baseTotal + totalAddedCapped);

      renderPredictHorseshoeGauge(gaugeSvg, groupStates);

      if (totalScoreEl) totalScoreEl.textContent = String(newTotal);
      if (rankTextEl) rankTextEl.textContent = getRankLabel(newTotal);
      if (joinedSummaryEl) {
        joinedSummaryEl.textContent = joinedCount > 0
          ? `Đã tham gia ${joinedCount} hoạt động · +${totalAddedCapped}đ`
          : 'Chưa chọn hoạt động nào';
      }

      if (capNoticeEl) {
        if (capAlerts.length > 0) {
          capNoticeEl.hidden = false;
          capNoticeEl.textContent = capAlerts.join(' · ');
        } else {
          capNoticeEl.hidden = true;
          capNoticeEl.textContent = '';
        }
      }

      rubricBarsEl.replaceChildren();
      const fragment = document.createDocumentFragment();

      groupStates.forEach((group) => {
        const isTarget = group.added > 0;
        const basePct = (group.base / group.cap) * 100;
        const addedPct = (group.added / group.cap) * 100;

        const row = createEl('div', 'rubric-bar-row');

        const head = createEl('div', 'rubric-bar-head');
        head.appendChild(createEl('span', 'rubric-bar-name', group.label));
        const valText = group.added > 0
          ? `${group.finalVal}/${group.cap} (+${group.added})`
          : `${group.base}/${group.cap}`;
        head.appendChild(createEl('span', `rubric-bar-val${isTarget ? ' is-active' : ''}`, valText));
        row.appendChild(head);

        const track = createEl('div', 'rubric-track');
        track.setAttribute('role', 'progressbar');
        track.setAttribute('aria-label', group.label);
        track.setAttribute('aria-valuemin', '0');
        track.setAttribute('aria-valuemax', String(group.cap));
        track.setAttribute('aria-valuenow', String(group.finalVal));

        const baseFill = createEl('div', 'rubric-fill-base');
        baseFill.style.width = `${basePct.toFixed(1)}%`;
        baseFill.style.backgroundColor = group.color;
        track.appendChild(baseFill);

        if (group.added > 0) {
          const addedFill = createEl('div', 'rubric-fill-added');
          addedFill.style.left = `${basePct.toFixed(1)}%`;
          addedFill.style.width = `${addedPct.toFixed(1)}%`;
          addedFill.style.backgroundColor = group.color;
          track.appendChild(addedFill);
        }

        row.appendChild(track);
        fragment.appendChild(row);
      });

      rubricBarsEl.appendChild(fragment);
    }

    function setSourceEvents(events) {
      sampleItems = normalizeSampleItems(events);
      const validIds = new Set(sampleItems.map((it) => it.id));
      Array.from(joinedIds).forEach((id) => {
        if (!validIds.has(id)) joinedIds.delete(id);
      });
      renderCards();
      updatePredictView();
    }

    setSourceEvents(FALLBACK_EVENTS);
    return { setSourceEvents };
  }

  /* ------------------------------------------------------------------------
     6. P2c Interactive Weekly Timetable & Google Calendar Sync Demo
     ------------------------------------------------------------------------ */
  function initScheduleSyncDemo() {
    const joinButtons = Array.from(document.querySelectorAll('.schedule-join-btn[data-slot-target]'));
    const syncStatusEl = document.getElementById('scheduleSyncStatus');

    if (joinButtons.length === 0) return;

    function updateScheduleState() {
      let syncedCount = 0;

      joinButtons.forEach((btn) => {
        const isJoined = btn.getAttribute('aria-pressed') === 'true';
        const targetId = btn.getAttribute('data-slot-target');
        const label = btn.getAttribute('data-slot-label') || 'Hoạt động';
        const slotEl = targetId ? document.getElementById(targetId) : null;
        const slotTextEl = slotEl ? slotEl.querySelector('.tt-slot-text') : null;

        btn.classList.toggle('is-joined', isJoined);
        btn.textContent = isJoined ? 'Đã tham gia' : 'Tham gia';

        if (slotEl) {
          slotEl.classList.toggle('is-synced', isJoined);
        }
        if (slotTextEl) {
          slotTextEl.textContent = isJoined ? label : 'Trống';
        }

        if (isJoined) syncedCount += 1;
      });

      if (syncStatusEl) {
        syncStatusEl.hidden = syncedCount === 0;
      }
    }

    joinButtons.forEach((btn) => {
      btn.addEventListener('click', () => {
        const nextState = btn.getAttribute('aria-pressed') !== 'true';
        btn.setAttribute('aria-pressed', nextState ? 'true' : 'false');
        updateScheduleState();
      });
    });

    updateScheduleState();
  }

  /* ------------------------------------------------------------------------
     7. P2d Pixel-Art Raccoon Companion Stage
     ------------------------------------------------------------------------ */
  function initPetCompanionStage() {
    const spriteImg = document.getElementById('petStageSprite');
    const speechTextEl = document.getElementById('petSpeechText');
    const moodButtons = Array.from(document.querySelectorAll('.mood-pill[data-mood]'));

    if (!spriteImg || moodButtons.length === 0) return;

    let framesByMood = { ...DEFAULT_PET_STATES };
    let currentMood = 'idle';
    let frameIndex = 0;
    let intervalId = null;

    const reducedMotionQuery = window.matchMedia
      ? window.matchMedia('(prefers-reduced-motion: reduce)')
      : null;

    function isReducedMotion() {
      return Boolean(reducedMotionQuery && reducedMotionQuery.matches);
    }

    function getFramesForMood(mood) {
      const candidate = framesByMood[mood];
      if (Array.isArray(candidate) && candidate.length > 0) {
        const clean = candidate.filter((f) => typeof f === 'string' && SAFE_FRAME_RE.test(f));
        if (clean.length > 0) return clean;
      }
      return DEFAULT_PET_STATES.idle;
    }

    function renderCurrentFrame() {
      const frames = getFramesForMood(currentMood);
      const safeIdx = frameIndex % frames.length;
      spriteImg.src = `/assets/pet/${frames[safeIdx]}`;
    }

    function stopLoop() {
      if (intervalId !== null) {
        window.clearInterval(intervalId);
        intervalId = null;
      }
    }

    function startLoop() {
      stopLoop();
      if (isReducedMotion()) {
        frameIndex = 0;
        renderCurrentFrame();
        return;
      }
      intervalId = window.setInterval(() => {
        const frames = getFramesForMood(currentMood);
        frameIndex = (frameIndex + 1) % frames.length;
        renderCurrentFrame();
      }, 280);
    }

    function selectMood(mood) {
      if (!PET_MOOD_SPEECH[mood]) return;
      currentMood = mood;
      frameIndex = 0;

      if (speechTextEl) speechTextEl.textContent = PET_MOOD_SPEECH[mood];

      moodButtons.forEach((btn) => {
        const active = btn.getAttribute('data-mood') === mood;
        btn.classList.toggle('is-active', active);
        btn.setAttribute('aria-pressed', active ? 'true' : 'false');
      });

      renderCurrentFrame();
    }

    moodButtons.forEach((btn) => {
      btn.addEventListener('click', () => {
        const mood = btn.getAttribute('data-mood');
        if (mood) selectMood(mood);
      });
    });

    if (reducedMotionQuery && typeof reducedMotionQuery.addEventListener === 'function') {
      reducedMotionQuery.addEventListener('change', startLoop);
    }

    fetch('/assets/pet/states.json', { headers: { Accept: 'application/json' } })
      .then((res) => (res.ok ? res.json() : null))
      .then((manifest) => {
        if (!manifest || typeof manifest !== 'object') return;
        const merged = { ...DEFAULT_PET_STATES };
        Object.keys(DEFAULT_PET_STATES).forEach((moodKey) => {
          const list = manifest[moodKey];
          if (Array.isArray(list)) {
            const safeList = list.filter((f) => typeof f === 'string' && SAFE_FRAME_RE.test(f));
            if (safeList.length > 0) merged[moodKey] = safeList;
          }
        });
        framesByMood = merged;

        const seen = new Set();
        Object.values(framesByMood).forEach((list) => {
          list.forEach((frame) => {
            if (!seen.has(frame)) {
              seen.add(frame);
              const img = new Image();
              img.src = `/assets/pet/${frame}`;
            }
          });
        });
      })
      .catch(() => {
        // Fallback DEFAULT_PET_STATES matches real files in /assets/pet/
      });

    selectMood('idle');
    startLoop();
  }

  /* ------------------------------------------------------------------------
     Bootstrap
     ------------------------------------------------------------------------ */
  document.addEventListener('DOMContentLoaded', () => {
    initHeaderAndScrollSpy();
    initSectionSnapReveal();
    const predictSim = initPredictSimulator();
    initAggregateFeed((events) => {
      if (predictSim && typeof predictSim.setSourceEvents === 'function') {
        predictSim.setSourceEvents(events);
      }
    });
    initScheduleSyncDemo();
    initPetCompanionStage();
  });
})();
