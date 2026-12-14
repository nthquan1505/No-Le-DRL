/* No-Le-DRL Frontend Controller — Dual-Branch Classification + Module 6 */

const $ = (sel) => document.querySelector(sel);

const QUICK_SAMPLES = {
  ctf: {
    title: "Cuộc thi An toàn thông tin HCMUS CTF 2026",
    description: "Cuộc thi học thuật cấp Khoa dành cho sinh viên yêu thích bảo mật và lập trình.",
    format: "contest",
    organizer: "Khoa CNTT",
    role: "participant",
  },
  seminar: {
    title: "Seminar Học thuật về Nghiên cứu AI và Machine Learning",
    description: "Buổi chia sẻ chuyên đề nghiên cứu khoa học sinh viên và định hướng khóa luận tốt nghiệp.",
    format: "seminar, workshop",
    organizer: "Khoa CNTT",
    role: "participant",
  },
  volunteer: {
    title: "Chiến dịch Tình nguyện Mùa Hè Xanh 2026 (3 ngày)",
    description: "Hoạt động tình nguyện vì cộng đồng kéo dài 3 ngày tại xã vùng ven.",
    format: "volunteer, campaign",
    organizer: "Đoàn Thanh niên - Hội Sinh viên HCMUS",
    role: "participant",
  },
  blood: {
    title: "Ngày hội Hiến máu tình nguyện Giọt hồng HCMUS",
    description: "Chương trình hiến máu nhân đạo vì cộng đồng do Hội Sinh viên Trường tổ chức.",
    format: "volunteer, donation",
    organizer: "HSV",
    role: "participant",
  },
  mobilize: {
    title: "Huy động lực lượng cổ vũ Giải Bóng đá Futsal sinh viên ĐHQG-HCM",
    description: "Thông báo huy động sinh viên tham gia cổ vũ trận đấu cấp Trường.",
    format: "sports, cheering",
    organizer: "CTSV",
    role: "participant",
  },
};

const GROUP_NAMES = {
  C1: "Ý thức & học tập",
  C2: "Chấp hành nội quy",
  C3: "Chính trị – Xã hội – Văn thể",
  C4: "Phẩm chất công dân",
  C5: "Khuyến khích",
  P: "Điểm trừ / Nghĩa vụ",
};

const state = {
  bootstrap: null,
  dualBranchSummary: null,
  dualBranchEvents: [],
  batchStatusFilter: "ALL",
  batchSearchQuery: "",
  selectedBatchPostId: null,
  selectedBatchEventDetail: null,
  // Tab 3 (Scoring P5-P6) & Tab 4 (MMR Selector P7) state
  recBootstrap: null,
  recLastResult: null,
  recActivePersonaId: "balanced_cs1",
  recSubTab: "ranked", // "ranked" (pre-MMR Scoring) | "dropped"
  recDropReasonFilter: "ALL",
  recParticipatedIds: [],
  recHiddenIds: [],
  recWeeklySlots: [],
  recBusyIntervals: [],
  mmrLastResult: null,
  mmrSubTab: "selected", // "selected" (P7 MMR) | "ranked" (pre-MMR P6 comparison)
  mmrNeedsRefresh: true,
  // Tab 5 (Benchmark 3x3 Read-Only) state
  benchmarkRuns: [],
  benchmarkSelectedRunId: null,
  benchmarkDetail: null,
  benchmarkSubTab: "matrix", // "matrix" | "criteria" | "errors" | "audit"
  benchmarkCriteriaPartition: "test", // "test" | "dev"
  benchmarkErrorFilter: "ALL",
  benchmarkErrorSearch: "",
  // Tab 5 (Weekly Schedule Planner P7) state
  plannerLastResult: null,
  plannerLastError: null,
  plannerSubTab: "core", // "core" | "optional" | "excluded" | "dropped"
  plannerNeedsRefresh: true,
};

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function fmtOptNum(val, digits = 3) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
  return Number(val).toFixed(digits);
}

function statusBadgeClass(status) {
  if (status === "PREDICTED") return "badge-teal";
  if (status === "NEEDS_REVIEW") return "badge-orange";
  if (status === "NO_MATCH" || status === "SKIPPED_NOT_EVENT") return "badge-danger";
  return "badge-muted";
}

function showToast(msg) {
  const el = $("#toast");
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => {
    el.hidden = true;
  }, 2600);
}

async function apiGet(path) {
  const res = await fetch(path);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

async function apiPost(path, payload) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

/* =========================================================================
   SHARED RESULT RENDERER (Tab 1 & Tab 2)
   ========================================================================= */

function renderClassificationResult(res) {
  const db = res.dual_branch || {};
  const m6 = res.module6_credit_estimate || {};
  const m6Mode = res.module6_ref_mode || "none";
  const params = res.knn_params_used || {};
  const pools = res.reference_pool_sizes || {};
  const conf = db.confidence || {};
  const scores = db.scores || {};
  const s1Fused = (scores.stage1 && scores.stage1.fused) || [];
  const s2Fused = (scores.stage2 && scores.stage2.fused) || [];
  const evi = db.evidence || {};
  const sampleNbs = evi.sample_neighbors || [];
  const rubricProtos = evi.rubric_prototypes || [];
  const rubricCtx = evi.rubric_context;
  const reasons = db.review_reasons || [];

  const status = db.status || "NEEDS_REVIEW";
  const selectedGroups = s1Fused.filter((g) => g.selected_for_stage2).map((g) => g.group_id);
  const topCandidate = s2Fused[0] || null;

  let headlineHtml = "";
  let sublineHtml = "";
  if (status === "PREDICTED") {
    headlineHtml = `<span class="mono text-teal">${escapeHtml(db.predicted_criterion_ref)} (${escapeHtml(db.predicted_group_id)})</span> — ${escapeHtml(db.predicted_criterion_name || "")}`;
    sublineHtml = "Hai nhánh đồng thuận và đạt ngưỡng kiểm tra tạm thời.";
  } else if (status === "NEEDS_REVIEW") {
    headlineHtml = "Cần kiểm tra thủ công";
    sublineHtml = topCandidate
      ? `Ứng viên #1: <strong class="mono">${escapeHtml(topCandidate.criterion_ref)} (${escapeHtml(topCandidate.group_id)})</strong> — ${escapeHtml(topCandidate.criterion_name || "")}`
      : "Chưa đủ căn cứ để tự động chốt tiêu chí.";
  } else if (status === "NO_MATCH") {
    headlineHtml = "Không khớp tiêu chí ĐRL phù hợp";
    sublineHtml = "Độ tương đồng thấp hơn ngưỡng tối thiểu (không tự gán nhãn NONE).";
  } else {
    headlineHtml = "Bỏ qua bản ghi";
    sublineHtml = "Không phải thông báo sự kiện hợp lệ hoặc thiếu nội dung.";
  }

  const agreementBadge =
    conf.branch_agreement === true
      ? `<span class="badge badge-teal">2 nhánh đồng thuận</span>`
      : conf.branch_agreement === false
        ? `<span class="badge badge-orange">2 nhánh bất đồng</span>`
        : `<span class="badge badge-muted">Thiếu 1 nhánh tham chiếu</span>`;

  const pointsText =
    m6.min_points !== undefined &&
      m6.max_points !== undefined &&
      Number(m6.min_points) !== Number(m6.max_points)
      ? `+${m6.expected_points}đ (${m6.min_points}–${m6.max_points}đ)`
      : `+${m6.expected_points ?? 0}đ`;

  const m6ModeBadge =
    m6Mode === "predicted"
      ? `<span class="badge badge-teal">Theo nhãn dự đoán</span>`
      : m6Mode === "suggested_preview"
        ? `<span class="badge badge-orange">Xem trước theo ứng viên #1</span>`
        : `<span class="badge badge-muted">Chưa xác định mục</span>`;

  const rMeta = res.rubric_meta || {};
  const rubricPillHtml = rMeta.version
    ? `<span class="badge badge-orange mono" title="${escapeHtml(rMeta.source || "")}">Rubric: ${escapeHtml(rMeta.version)} (${rMeta.total_prototypes ?? "?"} protos)</span>`
    : "";

  return `
    <div class="card decision-card status-${escapeHtml(status)}">
      <div class="card-title-row">
        <div class="badge-row">
          <span class="badge ${statusBadgeClass(status)} mono">${escapeHtml(status)}</span>
          ${agreementBadge}
          ${rubricPillHtml}
          <span class="badge badge-muted mono">provisional · chưa hiệu chỉnh</span>
        </div>
        <span class="mono text-muted" style="font-size:12px">${escapeHtml(res.elapsed_ms)} ms</span>
      </div>
      <div class="decision-headline">${headlineHtml}</div>
      <div class="decision-subline">${sublineHtml}</div>
      ${reasons.length
      ? `<ul class="review-reasons-list">${reasons.map((r) => `<li><code class="mono">${escapeHtml(r)}</code></li>`).join("")}</ul>`
      : ""
    }
    </div>

    <div class="card">
      <div class="card-title-row">
        <h2 class="card-title">Ước tính điểm ĐRL (Module 6)</h2>
        <div class="badge-row">
          ${m6ModeBadge}
          <span class="badge ${m6.is_credit_eligible ? "badge-teal" : "badge-muted"}">
            ${m6.is_credit_eligible ? "Đủ điều kiện cộng điểm" : "Không cộng điểm"}
          </span>
        </div>
      </div>
      <div class="kpi-strip">
        <div class="kpi-box">
          <div class="kpi-label">Mã mục áp dụng</div>
          <div class="kpi-val mono">${escapeHtml(m6.rubric_item_id || "—")} ${m6.group_id ? `(${escapeHtml(m6.group_id)})` : ""}</div>
        </div>
        <div class="kpi-box">
          <div class="kpi-label">Điểm quy chế dự kiến</div>
          <div class="kpi-val mono text-teal">${escapeHtml(pointsText)}</div>
        </div>
        <div class="kpi-box">
          <div class="kpi-label">Nguồn tính</div>
          <div class="kpi-val mono">${escapeHtml(m6.source || "—")}</div>
        </div>
      </div>
      ${res.rubric_item_name ? `<p class="helper-text" style="margin-top:10px">${escapeHtml(res.rubric_item_name)}</p>` : ""}
      ${m6.warning_flags && m6.warning_flags.length
      ? `<div class="badge-row" style="margin-top:10px">${m6.warning_flags.map((f) => `<span class="badge badge-muted mono">${escapeHtml(f)}</span>`).join("")}</div>`
      : ""
    }
    </div>

    <details class="tech-details">
      <summary class="tech-details-summary">
        <span>Chi tiết kỹ thuật 2 nhánh &amp; Bằng chứng</span>
        <span class="mono text-muted" style="font-size:11.5px">
          margin G=${fmtOptNum(conf.group_margin, 3)} · C=${fmtOptNum(conf.criterion_margin, 3)} · Top-${params.stage1_top_k ?? 2}: ${escapeHtml(selectedGroups.join(", ") || "—")}
        </span>
      </summary>
      <div class="tech-details-body">
        <div class="tech-section">
          <div class="card-title-row">
            <h3 class="card-subtitle">Query Vectors (3 profiles · ${escapeHtml(res.embedder_status?.active_model || "e5-small")})</h3>
            <span class="mono text-muted" style="font-size:11.5px">${res.vector_dimension}d · ||v||₂ = ${res.vector_l2_norm} · ${res.reused_cached_query ? "cached" : "live"}</span>
          </div>
          <div class="badge-row" style="margin:6px 0 8px">
            <span class="badge badge-teal mono">Sample → ${escapeHtml((db.vector_routing_used && db.vector_routing_used.sample_stage1) || params.sample_branch_vector || "title_description")}</span>
            <span class="badge badge-orange mono">Rubric → ${escapeHtml((db.vector_routing_used && db.vector_routing_used.rubric_stage1) || params.rubric_branch_vector || "title_description")}</span>
          </div>
          ${res.profile_query_texts
      ? ["title", "title_description", "title_description_format"]
        .map((pname) => {
          const sProf = (db.vector_routing_used && db.vector_routing_used.sample_stage1) || params.sample_branch_vector || "title_description";
          const rProf = (db.vector_routing_used && db.vector_routing_used.rubric_stage1) || params.rubric_branch_vector || "title_description";
          const tags = [];
          if (sProf === pname) tags.push("Sample");
          if (rProf === pname) tags.push("Rubric");
          const activeTag = tags.length ? ` [${tags.join(" + ")}]` : "";
          return `<div class="query-preview mono" style="margin-top:4px"><strong>${escapeHtml(pname)}${escapeHtml(activeTag)}:</strong> ${escapeHtml(res.profile_query_texts[pname] || "")}</div>`;
        })
        .join("")
      : `<div class="query-preview mono">${escapeHtml(res.formatted_query_text)}</div>`
    }
        </div>

        <div class="tech-section">
          <div class="card-title-row">
            <h3 class="card-subtitle">Stage 1 · Nhóm lớn (K1=${params.k1 ?? 10}, β=${params.beta ?? 0.5})</h3>
            <span class="badge badge-teal mono">Top-${params.stage1_top_k ?? 2}: ${escapeHtml(selectedGroups.join(", "))}</span>
          </div>
          <table class="dual-table">
            <thead>
              <tr>
                <th>Nhóm</th>
                <th>Sample raw / norm</th>
                <th>Rubric raw / norm</th>
                <th>Fused S1(g)</th>
                <th>Stage 2</th>
              </tr>
            </thead>
            <tbody>
              ${s1Fused
      .map(
        (g) => `
                    <tr class="${g.selected_for_stage2 ? "selected-row" : ""}">
                      <td><strong class="mono">${escapeHtml(g.group_id)}</strong> · ${escapeHtml(GROUP_NAMES[g.group_id] || "")}</td>
                      <td class="mono">${fmtOptNum(g.sample_raw_score, 3)} / ${fmtOptNum(g.sample_norm_score, 3)}</td>
                      <td class="mono">${fmtOptNum(g.rubric_raw_score, 3)} / ${fmtOptNum(g.rubric_norm_score, 3)}</td>
                      <td class="mono"><strong>${fmtOptNum(g.fused_score, 4)}</strong></td>
                      <td>${g.selected_for_stage2 ? '<span class="badge badge-teal">Chọn</span>' : '<span class="text-muted">—</span>'}</td>
                    </tr>
                  `
      )
      .join("")}
            </tbody>
          </table>
        </div>

        <div class="tech-section">
          <div class="card-title-row">
            <h3 class="card-subtitle">Stage 2 · Tiêu chí (K2=${params.k2 ?? 10}, α=${params.alpha ?? 0.5})</h3>
            <span class="mono text-muted" style="font-size:11.5px">Sample pool: ${pools.sample_stage2_filtered ?? "?"} · Rubric pool: ${pools.rubric_stage2_filtered ?? "?"}</span>
          </div>
          <table class="dual-table">
            <thead>
              <tr>
                <th>#</th>
                <th>Tiêu chí</th>
                <th>Sample</th>
                <th>Rubric</th>
                <th>Fused S2(c)</th>
                <th>Bằng chứng</th>
              </tr>
            </thead>
            <tbody>
              ${s2Fused
      .slice(0, 8)
      .map((c) => {
        const sampleCell =
          c.sample_evidence_status === "no_reference_samples"
            ? `<span class="badge badge-muted mono">no_samples</span>`
            : c.sample_evidence_status === "not_in_top_k"
              ? `<span class="text-muted mono">not_in_topK</span>`
              : `<span class="mono">${fmtOptNum(c.sample_raw_score, 3)}</span>`;
        const verBadge =
          c.evidence_verification_status === "official_definition"
            ? `<span class="badge badge-teal mono">official_v2</span>`
            : c.evidence_verification_status === "verified_from_school_list"
              ? `<span class="badge badge-teal mono">verified</span>`
              : c.evidence_verification_status === "verified_partial"
                ? `<span class="badge badge-orange mono">partial</span>`
                : c.evidence_verification_status === "draft_only"
                  ? `<span class="badge badge-orange mono">draft_only</span>`
                  : `<span class="badge badge-muted mono">def_only</span>`;
        return `
                    <tr class="${c.rank === 1 ? "selected-row" : ""}">
                      <td class="mono">#${c.rank}</td>
                      <td>
                        <strong class="mono">${escapeHtml(c.criterion_ref)}</strong>
                        <span class="text-muted mono">(${escapeHtml(c.group_id)})</span>
                        <div class="text-muted" style="font-size:11.5px">${escapeHtml((c.criterion_name || "").slice(0, 72))}</div>
                      </td>
                      <td>${sampleCell}</td>
                      <td class="mono">${fmtOptNum(c.rubric_raw_score, 3)}</td>
                      <td class="mono"><strong>${fmtOptNum(c.fused_score, 4)}</strong></td>
                      <td>${verBadge}</td>
                    </tr>
                  `;
      })
      .join("")}
            </tbody>
          </table>
        </div>

        <div class="tech-section">
          <h3 class="card-subtitle">Bằng chứng truy xuất độc lập</h3>
          <div class="evidence-grid">
            <div class="evidence-col">
              <div class="card-subtitle">Top Sample Neighbors (${sampleNbs.length})</div>
              ${sampleNbs.length
      ? sampleNbs
        .map(
          (nb) => `
                          <div class="evidence-item">
                            <div class="card-title-row">
                              <span class="mono"><strong>${escapeHtml(nb.criterion_ref)}</strong> · ${escapeHtml(nb.sample_id)}</span>
                              <span class="mono text-teal"><strong>${fmtOptNum(nb.similarity, 4)}</strong></span>
                            </div>
                            <div>${escapeHtml(nb.event_title)}</div>
                          </div>
                        `
        )
        .join("")
      : `<p class="helper-text">Không có mẫu tương đồng trong Top-k nhóm.</p>`
    }
            </div>
            <div class="evidence-col">
              <div class="card-subtitle">Top Rubric Prototypes (${rubricProtos.length})</div>
              ${rubricProtos.length
      ? rubricProtos
        .map(
          (p) => `
                          <div class="evidence-item">
                            <div class="card-title-row">
                              <span class="mono"><strong>${escapeHtml(p.criterion_ref)}</strong> · ${escapeHtml(p.prototype_type)}</span>
                              <span class="mono text-teal"><strong>${fmtOptNum(p.similarity, 4)}</strong></span>
                            </div>
                            ${p.text ? `<div style="margin-top:2px">${escapeHtml(p.text)}</div>` : ""}
                            <div class="text-muted mono" style="font-size:11px;margin-top:2px">${escapeHtml(p.prototype_id)} · ${escapeHtml(p.anchor_status || "-")}</div>
                          </div>
                        `
        )
        .join("")
      : `<p class="helper-text">Không có prototype phù hợp.</p>`
    }
            </div>
          </div>
          ${rubricCtx
      ? `
                <div class="rubric-context-box">
                  <div><strong>Ngữ cảnh Rubric (${escapeHtml(rubricCtx.criterion_ref)} · ${escapeHtml(rubricCtx.criterion_key)}):</strong> <span class="badge badge-muted mono">${escapeHtml(rubricCtx.anchors_status || "-")}</span></div>
                  ${rubricCtx.scope_note ? `<div style="margin-top:4px">${escapeHtml(rubricCtx.scope_note)}</div>` : ""}
                  ${rubricCtx.open_questions && rubricCtx.open_questions.length
        ? `<div style="margin-top:6px;font-size:12px;color:#9A3412"><strong>Open questions:</strong> ${rubricCtx.open_questions.map((q) => `${escapeHtml(q.id)} (${escapeHtml(q.topic)})`).join(" · ")}</div>`
        : ""
      }
                </div>
              `
      : ""
    }
        </div>
      </div>
    </details>
  `;
}

/* =========================================================================
   TAB SWITCHING & TAB 1 FORM
   ========================================================================= */

function switchTab(target) {
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    const active = btn.dataset.tab === target;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `tab-${target}`);
  });
}

function syncDefaultParams() {
  const dp = state.dualBranchSummary?.default_params;
  if (!dp) return;
  $("#paramTopK").value = dp.stage1_top_k;
  $("#paramK1").value = dp.k1;
  $("#paramK2").value = dp.k2;
  $("#paramBeta").value = dp.beta;
  $("#paramAlpha").value = dp.alpha;
  if ($("#paramSampleVec")) {
    $("#paramSampleVec").value = dp.sample_branch_vector || "title_description";
  }
  if ($("#paramRubricVec")) {
    $("#paramRubricVec").value = dp.rubric_branch_vector || "title_description";
  }
  if ($("#batchSampleVec")) {
    $("#batchSampleVec").value = dp.sample_branch_vector || "title_description";
  }
  if ($("#batchRubricVec")) {
    $("#batchRubricVec").value = dp.rubric_branch_vector || "title_description";
  }
}

async function runLiveClassify(options = {}) {
  const btn = $("#btnClassifySubmit");
  btn.disabled = true;
  try {
    const payload = {
      post_id: $("#clsPostId").value,
      use_cached_query: Boolean(options.useCachedQuery),
      title: $("#clsTitle").value,
      description: $("#clsDesc").value,
      format: $("#clsFormat") ? $("#clsFormat").value : "",
      organizer: $("#clsOrg").value,
      role: $("#clsRole").value,
      sample_branch_vector: $("#paramSampleVec") ? $("#paramSampleVec").value : "title_description",
      rubric_branch_vector: $("#paramRubricVec") ? $("#paramRubricVec").value : "title_description",
      stage1_top_k: Number($("#paramTopK").value || 2),
      k1: Number($("#paramK1").value || 10),
      k2: Number($("#paramK2").value || 10),
      beta: Number($("#paramBeta").value ?? 0.5),
      alpha: Number($("#paramAlpha").value ?? 0.5),
    };
    const res = await apiPost("/api/classify", payload);
    $("#classifyResultPane").innerHTML = renderClassificationResult(res);
  } catch (err) {
    showToast(`Lỗi phân loại: ${err.message}`);
  } finally {
    btn.disabled = false;
  }
}

/* =========================================================================
   TAB 2: 108-EVENT BATCH BROWSER
   ========================================================================= */

function renderBatchBrowser() {
  const summary = state.dualBranchSummary;
  const counts = (summary && summary.status_counts) || {};
  const totalCount = state.dualBranchEvents.length;
  const navLbl = $("#navEventsLabel");
  if (navLbl) {
    navLbl.textContent = `Sự kiện DB (${totalCount})`;
  }
  const skippedOrNoMatch = (counts.NO_MATCH || 0) + (counts.SKIPPED_NOT_EVENT || 0);

  const pills = [
    { key: "ALL", label: `Tất cả (${totalCount})` },
    { key: "PREDICTED", label: `PREDICTED (${counts.PREDICTED || 0})` },
    { key: "NEEDS_REVIEW", label: `NEEDS_REVIEW (${counts.NEEDS_REVIEW || 0})` },
    { key: "OTHER", label: `NO_MATCH / Bỏ qua (${skippedOrNoMatch})` },
  ];

  $("#batchStatusPills").innerHTML = pills
    .map(
      (p) => `
        <button type="button" class="filter-pill ${state.batchStatusFilter === p.key ? "active" : ""}" data-batch-filter="${p.key}">
          ${escapeHtml(p.label)}
        </button>
      `
    )
    .join("");

  const q = state.batchSearchQuery.trim().toLowerCase();
  const filtered = state.dualBranchEvents.filter((ev) => {
    if (state.batchStatusFilter === "OTHER") {
      if (ev.status !== "NO_MATCH" && ev.status !== "SKIPPED_NOT_EVENT") return false;
    } else if (state.batchStatusFilter !== "ALL" && ev.status !== state.batchStatusFilter) {
      return false;
    }
    if (!q) return true;
    const ref = ev.predicted_criterion_ref || ev.top_suggested_ref || "";
    const hay = `${ev.post_id} ${ev.title} ${ev.organizer} ${ref}`.toLowerCase();
    return hay.includes(q);
  });

  $("#batchCountLabel").textContent = `${filtered.length} / ${totalCount} sự kiện`;

  if (!filtered.length) {
    $("#batchEventsList").innerHTML = `<div class="empty-state">Không có sự kiện khớp bộ lọc.</div>`;
    return;
  }

  $("#batchEventsList").innerHTML = filtered
    .map((ev) => {
      const refLabel = ev.predicted_criterion_ref
        ? `${ev.predicted_criterion_ref} (${ev.predicted_group_id})`
        : ev.top_suggested_ref
          ? `Gợi ý #1: ${ev.top_suggested_ref} (${ev.top_suggested_group})`
          : "—";
      const active = state.selectedBatchPostId === ev.post_id ? "active" : "";
      return `
        <button type="button" class="batch-event-item ${active}" data-batch-post-id="${escapeHtml(ev.post_id)}">
          <div class="batch-event-head">
            <span class="mono text-muted" style="font-size:11.5px">${escapeHtml(ev.post_id)}</span>
            <span class="badge ${statusBadgeClass(ev.status)} mono">${escapeHtml(ev.status)}</span>
          </div>
          <div class="batch-event-title">${escapeHtml(ev.title)}</div>
          <div class="batch-event-meta">
            <span class="mono">${escapeHtml(refLabel)}</span>
            <span>${escapeHtml(ev.organizer || "")}</span>
          </div>
        </button>
      `;
    })
    .join("");
}

async function selectBatchEvent(postId) {
  const ev = state.dualBranchEvents.find((item) => item.post_id === postId);
  if (!ev) return;
  state.selectedBatchPostId = postId;
  renderBatchBrowser();

  $("#batchDetailPane").innerHTML = `
    <div class="card event-meta-card">
      <div class="card-title-row">
        <span class="mono text-muted" style="font-size:12px">${escapeHtml(ev.post_id)}${ev.date ? ` · ${escapeHtml(ev.date)}` : ""}</span>
        <button id="btnOpenInClassify" type="button" class="btn btn-ghost btn-sm">Mở sang form thử nghiệm</button>
      </div>
      <h2 class="card-title" style="margin-top:8px">${escapeHtml(ev.title)}</h2>
      ${ev.organizer ? `<p class="helper-text">Đơn vị tổ chức: <strong>${escapeHtml(ev.organizer)}</strong></p>` : ""}
      ${ev.description ? `<p class="event-desc">${escapeHtml(ev.description)}</p>` : ""}
    </div>
    <div id="batchDetailResult" class="result-col">
      <div class="card empty-state">Đang tải chi tiết và ước tính điểm Module 6...</div>
    </div>
  `;

  try {
    const res = await apiPost("/api/classify", {
      post_id: ev.post_id || "",
      use_cached_query: true,
      title: ev.title || "",
      description: ev.description || "",
      format: ev.format || [],
      organizer: ev.organizer || "",
      role: "participant",
    });
    state.selectedBatchEventDetail = { event: ev, result: res };
    if (state.selectedBatchPostId === postId) {
      $("#batchDetailResult").innerHTML = renderClassificationResult(res);
    }
  } catch (err) {
    $("#batchDetailResult").innerHTML = `<div class="card empty-state">Không tải được chi tiết: ${escapeHtml(err.message)}</div>`;
  }
}

/* =========================================================================
   TAB 3: RECOMMENDATION DEMO (P4 Demo + Demo M4/M6 + P5 + P6)
   ========================================================================= */

const WEEKDAY_LABELS = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"];

const DISMISS_REASON_OPTIONS = [
  { code: "too_far", label: "Đường đi xa" },
  { code: "inconvenient_time", label: "Khung giờ bất tiện" },
  { code: "too_busy", label: "Đang bận" },
  { code: "low_points", label: "Ít điểm ĐRL" },
  { code: "not_interested", label: "Không hợp sở thích" },
  { code: "deadline_too_close", label: "Sát hạn đăng ký" },
  { code: "", label: "Không nêu lý do" },
];

const WEIGHT_DISPLAY_META = [
  { key: "w1_gain", label: "Điểm ĐRL" },
  { key: "w2_interest", label: "Sở thích" },
  { key: "w3_fit", label: "Thuận tiện" },
  { key: "w4_urgency", label: "Độ gấp" },
];

function getCurrentRecUserId() {
  return (
    (state.mmrLastResult &&
      state.mmrLastResult.profile_learning &&
      state.mmrLastResult.profile_learning.user_id) ||
    state.recActivePersonaId ||
    "demo_sv_01"
  );
}

function fmtHour(h) {
  const mins = Math.round(Number(h) * 60);
  const hh = String(Math.floor(mins / 60)).padStart(2, "0");
  const mm = String(mins % 60).padStart(2, "0");
  return `${hh}:${mm}`;
}

function fmtShortDateTime(iso) {
  if (!iso) return "Chưa rõ thời gian";
  const m = String(iso).match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})/);
  if (!m) return String(iso);
  return `${m[3]}/${m[2]}/${m[1]} ${m[4]}`;
}

function updateRecCurrentTotalBadge() {
  const c1 = Math.min(30, Math.max(0, Number($("#recPtsC1").value || 0)));
  const c2 = Math.min(20, Math.max(0, Number($("#recPtsC2").value || 0)));
  const c3 = Math.min(25, Math.max(0, Number($("#recPtsC3").value || 0)));
  const c4 = Math.min(25, Math.max(0, Number($("#recPtsC4").value || 0)));
  const c5 = Math.min(30, Math.max(0, Number($("#recPtsC5").value || 0)));
  const total = Math.min(100, c1 + c2 + c3 + c4 + c5);
  const target = Number($("#recTargetTotal").value || 85);
  $("#recCurrentTotalBadge").textContent = `${total} / ${target}đ`;
}

function renderRecSlotsList() {
  const container = $("#recSlotsList");
  const items = [];
  state.recWeeklySlots.forEach((s, idx) => {
    const day = WEEKDAY_LABELS[Number(s.day_of_week) % 7] || "T?";
    items.push(`
      <div class="slot-pill">
        <span><strong class="mono">${day} ${fmtHour(s.start_hour)}–${fmtHour(s.end_hour)}</strong> · ${escapeHtml(s.label || "Lịch học")}</span>
        <button type="button" class="slot-remove-btn" data-remove-slot="${idx}" title="Xóa slot">×</button>
      </div>
    `);
  });
  state.recBusyIntervals.forEach((b, idx) => {
    items.push(`
      <div class="slot-pill">
        <span><span class="badge badge-danger mono" style="padding:1px 6px">${b.is_exam ? "THI" : "BẬN"}</span> ${escapeHtml(b.label || "Lịch cố định")} <span class="mono text-muted">(${fmtShortDateTime(b.start_datetime)})</span></span>
        <button type="button" class="slot-remove-btn" data-remove-busy="${idx}" title="Xóa lịch">×</button>
      </div>
    `);
  });
  container.innerHTML = items.length
    ? items.join("")
    : `<div class="helper-text">Chưa có khung giờ bận nào.</div>`;
}

function renderRecUserActionState() {
  const box = $("#recUserActionState");
  if (!state.recParticipatedIds.length && !state.recHiddenIds.length) {
    box.hidden = true;
    box.innerHTML = "";
    return;
  }
  box.hidden = false;
  box.innerHTML = `
    <div class="card-title-row">
      <strong>Trạng thái test P5 đang bật:</strong>
      <button id="btnRecClearActions" type="button" class="btn btn-ghost btn-sm" style="padding:2px 8px">Xóa hết</button>
    </div>
    <div class="badge-row" style="margin-top:6px">
      ${state.recParticipatedIds
      .map(
        (id) => `<span class="badge badge-teal mono">Đã tham gia: ${escapeHtml(id)}</span>`
      )
      .join("")}
      ${state.recHiddenIds
      .map((id) => `<span class="badge badge-orange mono">Đã ẩn: ${escapeHtml(id)}</span>`)
      .join("")}
    </div>
  `;
}

function applyCreditPresetToForm(presetId) {
  const presets = (state.recBootstrap && state.recBootstrap.credit_presets) || [];
  const p = presets.find((x) => x.id === presetId);
  if (!p) return;
  const g = p.current_by_group || {};
  $("#recPtsC1").value = g.C1 ?? 0;
  $("#recPtsC2").value = g.C2 ?? 0;
  $("#recPtsC3").value = g.C3 ?? 0;
  $("#recPtsC4").value = g.C4 ?? 0;
  $("#recPtsC5").value = g.C5 ?? 0;
  $("#recTargetTotal").value = p.target_total ?? 85;
  updateRecCurrentTotalBadge();
}

function applySchedulePresetToForm(presetId) {
  const presets = (state.recBootstrap && state.recBootstrap.schedule_presets) || [];
  const p = presets.find((x) => x.id === presetId);
  if (!p) return;
  state.recWeeklySlots = (p.weekly_slots || []).map((s) => ({ ...s }));
  state.recBusyIntervals = (p.busy_intervals || []).map((b) => ({ ...b }));
  const ew = (p.exam_weeks && p.exam_weeks[0]) || ["", ""];
  $("#recExamStart").value = ew[0] || "";
  $("#recExamEnd").value = ew[1] || "";
  $("#recScheduleSummaryBadge").textContent = presetId;
  renderRecSlotsList();
}

function applyWeightPresetToForm(presetId) {
  const map = (state.recBootstrap && state.recBootstrap.weight_presets) || {};
  const p = map[presetId];
  if (!p || !p.weights) return;
  $("#recW1").value = p.weights.w1_gain;
  $("#recW2").value = p.weights.w2_interest;
  $("#recW3").value = p.weights.w3_fit;
  $("#recW4").value = p.weights.w4_urgency;
  $("#recWeightSummaryBadge").textContent = presetId;
}

function applyRecPersona(personaId) {
  const personas = (state.recBootstrap && state.recBootstrap.personas) || [];
  const p = personas.find((x) => x.id === personaId);
  if (!p) return;
  state.recActivePersonaId = personaId;
  state.recParticipatedIds = Array.isArray(p.participated_event_ids)
    ? [...p.participated_event_ids]
    : [];
  state.recHiddenIds = [];

  document.querySelectorAll("#recPersonaBar .persona-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.personaId === personaId);
  });

  // Interest chips
  const selectedChips = new Set(p.interest_chips || []);
  document.querySelectorAll("#recChipsGrid .interest-toggle").forEach((lbl) => {
    const inp = lbl.querySelector("input");
    const checked = selectedChips.has(inp.value);
    inp.checked = checked;
    lbl.classList.toggle("checked", checked);
  });
  $("#recFreeText").value = p.free_text || "";

  // Constraints & DB user default_coordinate support
  $("#recRefNow").value = String(p.reference_now || "2026-10-01").slice(0, 10);
  const homeSelect = $("#recHomeCampus");
  const targetHome = p.home_campus || "cs1_nvc";
  if (homeSelect) {
    const hasOpt = Array.from(homeSelect.options).some((opt) => opt.value === targetHome);
    if (!hasOpt) {
      const opt = document.createElement("option");
      opt.value = targetHome;
      opt.textContent = `Tọa độ User DB (${targetHome})`;
      homeSelect.insertBefore(opt, homeSelect.firstChild);
    }
    homeSelect.value = targetHome;
  }
  $("#recCohort").value = p.cohort || "";
  $("#recMaxTravel").value = p.max_travel_min ?? 45;
  $("#recMaxBudget").value = p.max_budget_vnd ?? "";
  $("#recPrefStart").value = (p.pref_hours && p.pref_hours[0]) ?? 8;
  $("#recPrefEnd").value = (p.pref_hours && p.pref_hours[1]) ?? 21;
  $("#recStrictTravel").checked = Boolean(p.strict_max_travel);
  $("#recIncludeMandatory").checked = Boolean(p.include_mandatory_demo);

  // Credits (real DB user vs synthetic preset)
  if (p.is_db_user) {
    if ($("#recCreditPreset")) $("#recCreditPreset").value = "db_user";
    const g = p.current_by_group || {};
    $("#recPtsC1").value = g.C1 ?? 0;
    $("#recPtsC2").value = g.C2 ?? 0;
    $("#recPtsC3").value = g.C3 ?? 0;
    $("#recPtsC4").value = g.C4 ?? 0;
    $("#recPtsC5").value = g.C5 ?? 0;
    $("#recTargetTotal").value = p.target_total ?? 100;
    updateRecCurrentTotalBadge();
  } else {
    $("#recCreditPreset").value = p.credit_preset || "mid_semester";
    applyCreditPresetToForm(p.credit_preset || "mid_semester");
  }

  // Schedule
  $("#recSchedulePreset").value = p.schedule_preset || "light_schedule";
  applySchedulePresetToForm(p.schedule_preset || "light_schedule");

  // Weights (real DB user weights vs named preset)
  if (p.is_db_user && p.weights) {
    $("#recWeightPreset").value = "custom";
    $("#recW1").value = p.weights.w1_gain ?? 0.25;
    $("#recW2").value = p.weights.w2_interest ?? 0.25;
    $("#recW3").value = p.weights.w3_fit ?? 0.25;
    $("#recW4").value = p.weights.w4_urgency ?? 0.25;
    $("#recWeightSummaryBadge").textContent = `db:${p.username || p.id}`;
  } else {
    $("#recWeightPreset").value = p.weight_preset || "balanced";
    applyWeightPresetToForm(p.weight_preset || "balanced");
  }

  renderRecUserActionState();
}

function updateRecMmrSummaryBadge() {
  const badge = $("#recMmrSummaryBadge");
  if (!badge) return;
  const topN = Number($("#recMmrTopN")?.value || 5);
  const lam = Number($("#recMmrLambda")?.value ?? 0.7);
  badge.textContent = `Top-${topN} · λ=${lam.toFixed(2)}`;
  badge.className = "badge badge-teal mono";
}

function applyMmrDefaultsToForm(defaults) {
  const d = defaults || (state.recBootstrap && state.recBootstrap.mmr_defaults) || {};
  if ($("#recMmrTopN")) $("#recMmrTopN").value = d.top_n ?? 5;
  if ($("#recMmrLambda")) $("#recMmrLambda").value = d.lambda_param ?? 0.7;
  if ($("#recMmrAlpha")) $("#recMmrAlpha").value = d.alpha_semantic ?? 0.7;
  if ($("#recMmrCosineMode")) $("#recMmrCosineMode").value = d.cosine_rescale_mode || "pool_minmax";
  if ($("#recMmrExplore")) $("#recMmrExplore").checked = d.enable_exploration_slot !== false;
  if ($("#recMmrPinMandatory")) $("#recMmrPinMandatory").checked = d.pin_mandatory !== false;
  updateRecMmrSummaryBadge();
}

function buildRecPayloadFromForm({ includeMmr = false } = {}) {
  const chips = Array.from(document.querySelectorAll("#recChipsGrid input:checked")).map(
    (inp) => inp.value
  );
  const examS = $("#recExamStart").value.trim();
  const examE = $("#recExamEnd").value.trim();
  const examWeeks = examS && examE ? [[examS, examE]] : [];

  const weightPreset = $("#recWeightPreset").value;
  const customWeights = {
    w1_gain: Number($("#recW1").value || 0),
    w2_interest: Number($("#recW2").value || 0),
    w3_fit: Number($("#recW3").value || 0),
    w4_urgency: Number($("#recW4").value || 0),
  };

  const budgetRaw = $("#recMaxBudget").value.trim();
  const travelRaw = $("#recMaxTravel").value.trim();
  const personas = (state.recBootstrap && state.recBootstrap.personas) || [];
  const activePersona = personas.find((x) => x.id === state.recActivePersonaId) || null;
  const isDbUser = Boolean(activePersona && activePersona.is_db_user);

  const payload = {
    data_source: "database",
    use_db_user: isDbUser,
    persona_id: !isDbUser && activePersona ? activePersona.id : undefined,
    user_id: state.recActivePersonaId || (isDbUser ? "U001" : "demo_sv_01"),
    use_learned_profile: weightPreset !== "custom",
    cohort: $("#recCohort").value.trim() || null,
    interest_chips: chips,
    free_text: $("#recFreeText").value.trim(),
    home_campus: $("#recHomeCampus").value,
    home_address: isDbUser && activePersona.default_coordinate ? activePersona.default_coordinate : undefined,
    max_travel_min: travelRaw === "" ? null : Number(travelRaw),
    strict_max_travel: $("#recStrictTravel").checked,
    max_budget_vnd: budgetRaw === "" ? null : Number(budgetRaw),
    pref_hours: [Number($("#recPrefStart").value || 8), Number($("#recPrefEnd").value || 21)],
    participated_event_ids: [...state.recParticipatedIds],
    hidden_event_ids: [...state.recHiddenIds],
    reference_now: `${$("#recRefNow").value || "2026-10-01"}T08:00:00+07:00`,
    include_mandatory_demo: $("#recIncludeMandatory").checked,
    credit_preset: $("#recCreditPreset").value,
    current_by_group: {
      C1: Number($("#recPtsC1").value || 0),
      C2: Number($("#recPtsC2").value || 0),
      C3: Number($("#recPtsC3").value || 0),
      C4: Number($("#recPtsC4").value || 0),
      C5: Number($("#recPtsC5").value || 0),
    },
    target_total: Number($("#recTargetTotal").value || 85),
    target_by_group: isDbUser && activePersona.target_by_group ? activePersona.target_by_group : undefined,
    schedule_preset: $("#recSchedulePreset").value,
    schedule: {
      preset_id: $("#recSchedulePreset").value,
      weekly_slots: state.recWeeklySlots,
      busy_intervals: state.recBusyIntervals,
      exam_weeks: examWeeks,
      default_travel_buffer_min: 30,
    },
    weight_preset: weightPreset,
    custom_weights: customWeights,
    interest_calibration_mode: $("#recInterestMode").value,
    mmr: includeMmr
      ? {
        enabled: true,
        top_n: Math.max(1, Number($("#recMmrTopN")?.value || 5)),
        lambda_param: Number($("#recMmrLambda")?.value ?? 0.7),
        alpha_semantic: Number($("#recMmrAlpha")?.value ?? 0.7),
        cosine_rescale_mode: $("#recMmrCosineMode") ? $("#recMmrCosineMode").value : "pool_minmax",
        enable_exploration_slot: $("#recMmrExplore") ? $("#recMmrExplore").checked : true,
        pin_mandatory: $("#recMmrPinMandatory") ? $("#recMmrPinMandatory").checked : true,
      }
      : {
        enabled: false,
      },
  };
  return payload;
}

function renderExplainBannerHtml(res) {
  const banner = res && res.explanation && res.explanation.banner;
  if (!banner) return "";

  const pl = res.profile_learning || {};
  const currW = pl.current_weights || (res.profile_used && res.profile_used.weights) || {};
  const declW = pl.declared_weights || currW;
  const behaviorCount = Number(pl.behavior_count || 0);

  const pillsHtml = WEIGHT_DISPLAY_META.map((item) => {
    const currVal = Number(currW[item.key] ?? 0);
    const declVal = Number(declW[item.key] ?? currVal);
    const currPct = Math.round(currVal * 100);
    const declPct = Math.round(declVal * 100);
    const diff = currVal - declVal;
    let deltaHtml = "";
    if (Math.abs(diff) >= 0.01) {
      const arrow = diff > 0 ? "↑" : "↓";
      const cls = diff > 0 ? "up" : "down";
      deltaHtml = `<span class="explain-weight-delta ${cls} mono">(từ ${declPct}% ${arrow})</span>`;
    }
    return `
      <div class="explain-weight-pill">
        <span class="explain-weight-name">${escapeHtml(item.label)}</span>
        <strong class="mono">${currPct}%</strong>
        ${deltaHtml}
      </div>
    `;
  }).join("");

  const resetBtnHtml = banner.show_reset_button
    ? `<button type="button" class="btn btn-ghost btn-sm" data-reset-profile="1">Về lại mức ưu tiên ban đầu</button>`
    : "";

  const statusBadge =
    behaviorCount > 0
      ? `<span class="badge badge-teal mono">Đã học ${behaviorCount} tương tác</span>`
      : `<span class="badge badge-muted mono">Mặc định theo preset</span>`;

  return `
    <div class="card explain-banner-card">
      <div class="explain-banner-head">
        <div class="badge-row">
          <span class="badge badge-teal mono">P8 · Hồ sơ ưu tiên hiện tại</span>
          ${statusBadge}
        </div>
        ${resetBtnHtml}
      </div>
      <div class="explain-banner-text">${escapeHtml(banner.text || "")}</div>
      <div class="explain-weight-strip">${pillsHtml}</div>
    </div>
  `;
}

function formatExplainShortTag(code, facts = {}) {
  const rawCode = String(code || "");
  const f = facts || {};
  if (rawCode === "SEL_MANDATORY") {
    return `Bắt buộc (-${f.penalty_pts ?? 0}đ nếu vắng)`;
  }
  if (rawCode === "SEL_EXPLORATION.UNSEEN_GROUP") {
    return `Khám phá · Nhóm ${f.group_id || "mới"}`;
  }
  if (rawCode === "SEL_EXPLORATION.NOVEL_TOPIC") {
    return "Khám phá · Chủ đề mới";
  }

  const norm = rawCode.replace(/^(?:MATCH_PRIORITY|STRENGTH)\./, "");
  const map = {
    "GAIN.FILL_SHORTFALL": `Bù thiếu ${f.group_id || "ĐRL"} (+${f.points ?? 0}đ)`,
    "GAIN.POINTS": `+${f.points ?? 0} ĐRL (${f.group_id || "ĐRL"})`,
    "INTEREST.MATCH_CHIP": `Hợp gu: ${f.chip_label || "chủ đề"}`,
    "INTEREST.MATCH_SIMILAR_EVENT": `Gần HĐ đã ${f.similar_action || "lưu"}`,
    "INTEREST.MATCH_LEARNED": "Hợp thói quen gần đây",
    "INTEREST.MATCH_TEXT": "Khớp mô tả sở thích",
    "INTEREST.MATCH_PROFILE": "Hợp hồ sơ sở thích",
    "FIT.ONLINE": "Trực tuyến",
    "FIT.NEARBY": `Gần (~${f.travel ?? 0}p)`,
    "FIT.FREE_TIME": "Đúng giờ rảnh",
    "FIT.CONVENIENT": "Không trùng lịch",
    "URGENCY.VERY_SOON": `Sắp hết hạn (${f.days ?? 0} ngày)`,
    "URGENCY.UPCOMING": `Còn ${f.days ?? 0} ngày ĐK`,
    "TRADEOFF.GAIN.LOW_POINTS": `Đổi lại: +${f.points ?? 0}đ`,
    "TRADEOFF.INTEREST.OFF_TOPIC": "Đổi lại: khác gu ưu tiên",
    "TRADEOFF.FIT.EXAM_WEEK": "Đổi lại: trúng tuần thi",
    "TRADEOFF.FIT.LONG_TRAVEL": `Đổi lại: đi xa (~${f.travel ?? 0}p)`,
    "TRADEOFF.FIT.TIGHT_SLACK": `Đổi lại: sát giờ (${f.slack ?? 0}p)`,
    "TRADEOFF.FIT.OUTSIDE_PREF": "Đổi lại: ngoài giờ rảnh",
    "TRADEOFF.FIT.GENERAL": "Đổi lại: lịch chưa tối ưu",
    "TRADEOFF.URGENCY.FAR_DEADLINE": "Đổi lại: hạn còn xa",
    WARN_MANDATORY_PENALTY: `Trừ ${f.penalty_pts ?? 0}đ nếu vắng`,
    WARN_DEADLINE_SOON: `Sát hạn (${f.days ?? 0} ngày)`,
    WARN_GROUP_CAP_REACHED: `Nhóm ${f.group_id || "ĐRL"} chạm trần`,
    WARN_GROUP_CAP_NEAR: `Nhóm ${f.group_id || "ĐRL"} sắp trần`,
    WARN_EXAM_WEEK: "Trong tuần thi",
    WARN_POINTS_ESTIMATED: "Điểm ước tính",
    WARN_TIGHT_SLACK: `Sát giờ học (${f.slack ?? 0}p)`,
    WARN_LONG_TRAVEL: `Đi xa (~${f.travel ?? 0}p)`,
    WARN_MISSING_DEADLINE: "Chưa rõ hạn ĐK",
  };
  return map[norm] || "";
}

function renderEventExplanationHtml(ev) {
  const expl = ev && ev.explanation;
  if (!expl || !expl.primary) return "";

  const primaryCode = String(expl.primary.code || "");
  const isMand = primaryCode === "SEL_MANDATORY";
  const isExplore = primaryCode.startsWith("SEL_EXPLORATION");
  const secondary = Array.isArray(expl.secondary) ? expl.secondary : [];
  const tradeoff = expl.tradeoff || null;
  const warnings = Array.isArray(expl.warnings) ? expl.warnings : [];
  const reasonCodes = Array.isArray(expl.reason_codes) ? expl.reason_codes : [];

  const pLabel = formatExplainShortTag(primaryCode, expl.primary.facts) || "Lý do chính";
  let primaryTagCls = "rec-reason-tag is-primary";
  if (isMand) primaryTagCls += " is-mandatory";
  else if (isExplore) primaryTagCls += " is-exploration";

  const tags = [`<span class="${primaryTagCls}">✦ ${escapeHtml(pLabel)}</span>`];
  const seen = new Set([pLabel]);

  for (const s of secondary.slice(0, 2)) {
    const sLabel = formatExplainShortTag(s?.code, s?.facts);
    if (sLabel && !seen.has(sLabel)) {
      seen.add(sLabel);
      tags.push(`<span class="rec-reason-tag is-secondary">${escapeHtml(sLabel)}</span>`);
    }
  }

  if (warnings.length > 0) {
    const topWarn = warnings[0];
    const sev = String(topWarn?.severity || "low");
    const wLabel = formatExplainShortTag(topWarn?.code, topWarn?.facts) || "Lưu ý";
    const extraCount = warnings.length > 1 ? ` (+${warnings.length - 1})` : "";
    tags.push(`<span class="rec-reason-tag is-warn-${escapeHtml(sev)}">⚠ ${escapeHtml(wLabel)}${extraCount}</span>`);
  } else if (tradeoff && tradeoff.code) {
    const tdLabel = formatExplainShortTag(tradeoff.code, tradeoff.facts);
    if (tdLabel) {
      tags.push(`<span class="rec-reason-tag is-tradeoff">${escapeHtml(tdLabel)}</span>`);
    }
  }

  const primaryCls = isMand
    ? "explain-primary mandatory-explain"
    : isExplore
      ? "explain-primary exploration-explain"
      : "explain-primary";

  const secondaryHtml = secondary.length
    ? `
      <div class="explain-sec-row">
        <span class="explain-sec-label">Cộng thêm:</span>
        ${secondary.map((s) => `<span class="explain-sec-chip">${escapeHtml(s.text)}</span>`).join("")}
      </div>
    `
    : "";

  const tradeoffHtml =
    tradeoff && tradeoff.text
      ? `<div class="explain-tradeoff">${escapeHtml(tradeoff.text)}</div>`
      : "";

  const warningsHtml = warnings.length
    ? `
      <div class="explain-warn-row">
        ${warnings
      .map(
        (w) =>
          `<span class="explain-warn-chip warn-${escapeHtml(w.severity || "low")}">${escapeHtml(w.text)}</span>`
      )
      .join("")}
      </div>
    `
    : "";

  return `
    <div class="rec-reason-wrap" tabindex="0">
      <div class="rec-reason-tags">
        ${tags.join("")}
        <span class="rec-reason-hint" aria-hidden="true" title="Di chuột hoặc chọn để xem giải thích P8 chi tiết">ⓘ</span>
      </div>
      <div class="rec-reason-popover" role="tooltip">
        <div class="${primaryCls}">${escapeHtml(expl.primary.text || "")}</div>
        ${secondaryHtml}
        ${tradeoffHtml}
        ${warningsHtml}
      </div>
    </div>
  `;
}

function renderRecEventCard(ev, { cal, isMmrView }) {
  const c = ev.components || {};
  const wc = ev.weighted_contributions || {};
  const ce = ev.credit_estimate || {};
  const fa = ev.fit_assessment || {};
  const sub = fa.sub_scores || {};
  const gd = ev.gain_details || {};
  const st = ev.selection_trace || null;
  const isExplore = Boolean(isMmrView && (ev.is_exploration_slot || st?.slot_type === "exploration"));
  const barDenom = Math.max(1.0, Number(ev.score_total || 1.0));
  const pct = (v) => Math.max(0, Math.min(100, (Number(v || 0) / barDenom) * 100)).toFixed(1);

  const ptsBadge = ev.is_mandatory
    ? `<span class="badge badge-danger mono">BẮT BUỘC · ${escapeHtml(ev.rubric_item_id || "6.4")} (tránh trừ ${Math.abs(ev.mandatory_info?.penalty_if_missed || 20)}đ)</span>`
    : `<span class="badge badge-teal mono">${escapeHtml(ev.rubric_item_id || "?")} (${escapeHtml(ev.parent_group_id || "?")}) · +${ce.effective_points ?? 0}đ</span>`;

  let slotBadgesHtml = "";
  if (isMmrView && st) {
    if (st.slot_type === "exploration") {
      slotBadgesHtml += `<span class="badge badge-purple mono">KHÁM PHÁ · SEL_EXPLORATION</span>`;
    } else if (st.slot_type === "mandatory") {
      slotBadgesHtml += `<span class="badge badge-danger mono">GHIM BẮT BUỘC</span>`;
    } else {
      slotBadgesHtml += `<span class="badge badge-teal mono">MMR</span>`;
    }
    const delta = Number(st.rank_delta || 0);
    if (delta > 0) {
      slotBadgesHtml += `<span class="badge rank-shift-up mono">↑ +${delta} bậc (P6 #${st.p6_rank})</span>`;
    } else if (delta < 0) {
      slotBadgesHtml += `<span class="badge rank-shift-down mono">↓ ${delta} bậc (P6 #${st.p6_rank})</span>`;
    } else {
      slotBadgesHtml += `<span class="badge badge-muted mono">P6 #${st.p6_rank}</span>`;
    }
  }

  const modeLabel =
    ev.online_mode === "online"
      ? "Online · 0p"
      : `${ev.online_mode || "offline"} · ~${fa.estimated_travel_min ?? "?"}p`;

  const feeLabel =
    ev.fee_vnd === 0
      ? "Miễn phí"
      : ev.fee_vnd != null
        ? `${Number(ev.fee_vnd).toLocaleString("vi-VN")}đ`
        : "Không rõ phí";

  const deadlineLabel =
    ev.days_to_deadline != null ? `Còn ${fmtOptNum(ev.days_to_deadline, 1)} ngày` : "Không rõ hạn";

  const reasoning = ev.reasoning || {};
  const rCriteria = reasoning.criteria || [];
  const verdictClass = (v) => {
    if (v === "bắt buộc") return "verdict-danger";
    if (v === "cao") return "verdict-high";
    if (v === "khá") return "verdict-good";
    if (v === "trung bình" || v === "trung tính") return "verdict-mid";
    return "verdict-low";
  };

  const reasoningRowsHtml = rCriteria
    .map((rc) => {
      const barPct = Math.max(0, Math.min(100, Number(rc.raw_score || 0) * 100)).toFixed(0);
      const mathExpr =
        rc.weight !== null && rc.weight !== undefined
          ? `${fmtOptNum(rc.weight, 2)} × ${fmtOptNum(rc.raw_score, 3)} = +${fmtOptNum(rc.weighted_score, 3)}`
          : `+${fmtOptNum(rc.weighted_score, 3)} (trực tiếp)`;
      return `
        <div class="reasoning-row">
          <div class="reasoning-crit">
            <div class="reasoning-crit-head">
              <span class="comp-dot seg-${escapeHtml(rc.key)}"></span>
              <strong>${escapeHtml(rc.label)}</strong>
              <span class="verdict-tag ${verdictClass(rc.verdict)}">${escapeHtml(rc.verdict)}</span>
            </div>
            <div class="mini-bar-row">
              <div class="mini-bar-track"><div class="mini-bar-fill seg-${escapeHtml(rc.key)}" style="width:${barPct}%"></div></div>
              <span class="mono reasoning-math">${escapeHtml(mathExpr)} <span class="text-muted">(${fmtOptNum(rc.share_pct, 0)}%)</span></span>
            </div>
          </div>
          <div class="reasoning-text">${escapeHtml(rc.reason)}</div>
        </div>
      `;
    })
    .join("");

  const mmrTraceHtml =
    isMmrView && st && st.selection_reason
      ? `
        <div class="rec-mmr-trace-box ${st.slot_type === "exploration" ? "exploration-trace" : st.slot_type === "mandatory" ? "mandatory-trace" : ""}">
          <strong>P7 · ${st.slot_type === "exploration" ? "Khám phá" : st.slot_type === "mandatory" ? "Ghim bắt buộc" : "MMR"}:</strong>
          ${escapeHtml(st.selection_reason)}
        </div>
      `
      : "";

  const scoreSubLine =
    isMmrView && st
      ? st.mmr_score !== null && st.mmr_score !== undefined
        ? `<div class="mono text-muted" style="font-size:11px">MMR ${fmtOptNum(st.mmr_score, 3)} · Sim ${fmtOptNum(st.max_redundancy, 2)}</div>`
        : st.explore_score !== null && st.explore_score !== undefined
          ? `<div class="mono text-muted" style="font-size:11px">Exp ${fmtOptNum(st.explore_score, 3)} · Sim ${fmtOptNum(st.max_redundancy, 2)}</div>`
          : ""
      : "";

  const cardClasses = [
    "rec-card",
    ev.is_mandatory ? "mandatory-card" : "",
    isExplore ? "exploration-card" : "",
  ]
    .filter(Boolean)
    .join(" ");

  const explainDisclosureHtml = isMmrView ? renderEventExplanationHtml(ev) : "";

  const actionButtonsHtml = isMmrView
    ? `
        <div class="badge-row rec-behavior-actions" style="margin-top:4px">
          <button type="button" class="btn btn-ghost btn-sm" data-rec-action="save" data-event-id="${escapeHtml(ev.event_id)}">Lưu</button>
          <button type="button" class="btn btn-ghost btn-sm" data-rec-action="joined" data-event-id="${escapeHtml(ev.event_id)}">Đã tham gia</button>
          <details class="dismiss-menu">
            <summary class="btn btn-ghost btn-sm">Ẩn ▾</summary>
            <div class="dismiss-menu-list" role="menu">
              ${DISMISS_REASON_OPTIONS.map(
      (opt) => `
                  <button
                    type="button"
                    class="dismiss-option-btn"
                    role="menuitem"
                    data-rec-action="dismiss"
                    data-event-id="${escapeHtml(ev.event_id)}"
                    data-dismiss-reason="${escapeHtml(opt.code)}"
                  >${escapeHtml(opt.label)}</button>
                `
    ).join("")}
            </div>
          </details>
        </div>
      `
    : `
        <div class="badge-row" style="margin-top:4px">
          <button type="button" class="btn btn-ghost btn-sm" data-rec-join="${escapeHtml(ev.event_id)}">Đã tham gia</button>
          <button type="button" class="btn btn-ghost btn-sm" data-rec-hide="${escapeHtml(ev.event_id)}">Ẩn</button>
        </div>
      `;

  const matchedTags = Array.isArray(ev.matched_profile_tags)
    ? ev.matched_profile_tags
    : (ev.score_trace?.evidence?.interest?.matched_chips || []);
  const matchedTagsHtml = matchedTags.length
    ? `
      <div class="rec-profile-match-tags" title="Tag trong hồ sơ của bạn phù hợp với sự kiện này">
        ${matchedTags.slice(0, 3).map((t) => `<span class="rec-profile-match-pill ${t.kind === "format" ? "is-format" : "is-topic"}">✓ ${escapeHtml(t.label)}</span>`).join("")}
        ${matchedTags.length > 3 ? `<span class="rec-profile-match-pill is-more">+${matchedTags.length - 3}</span>` : ""}
      </div>
    `
    : "";

  return `
    <div class="${cardClasses}">
      <div class="rec-card-top">
        <div>
          <div class="badge-row" style="margin-bottom:6px">
            <span class="rec-rank-pill mono">#${ev.rank}</span>
            ${slotBadgesHtml}
            ${ptsBadge}
            ${fa.in_exam_week ? `<span class="badge badge-orange">Tuần thi</span>` : ""}
            <span class="badge badge-muted mono">${escapeHtml(ev.event_id)}</span>
          </div>
          <div style="font-size:15px;font-weight:700;color:var(--color-fg)">${escapeHtml(ev.title)}</div>
          <div class="rec-meta-line" style="margin-top:4px">
            <span>${fmtShortDateTime(ev.start_datetime)}</span>
            <span>• ${escapeHtml(modeLabel)}</span>
            <span>• ${escapeHtml(feeLabel)}</span>
            <span>• ${escapeHtml(deadlineLabel)}</span>
          </div>
          ${ev.description ? `<p class="rec-event-desc">${escapeHtml(ev.description)}</p>` : ""}
        </div>
        <div class="rec-card-top-right">
          <div class="rec-score-box">
            <div class="kpi-label">P6 Score</div>
            <div class="rec-score-total mono">${fmtOptNum(ev.score_total, 3)}</div>
            ${scoreSubLine}
          </div>
          ${matchedTagsHtml}
        </div>
      </div>

      ${explainDisclosureHtml}

      ${mmrTraceHtml}

      ${!isMmrView && reasoning.headline
      ? `<div class="rec-reasoning-headline ${ev.is_mandatory ? "mandatory-headline" : ""}">${escapeHtml(reasoning.headline)}</div>`
      : ""
    }

      <div class="score-bar-track" title="Đóng góp theo trọng số: Gain / Interest / Fit / Urgency / Penalty">
        <div class="seg-gain" style="width:${pct(wc.gain)}%"></div>
        <div class="seg-interest" style="width:${pct(wc.interest)}%"></div>
        <div class="seg-fit" style="width:${pct(wc.fit)}%"></div>
        <div class="seg-urgency" style="width:${pct(wc.urgency)}%"></div>
        <div class="seg-penalty" style="width:${pct(wc.penalty)}%"></div>
      </div>

      <div class="component-pills">
        <div class="comp-pill">
          <div class="comp-pill-label"><span class="comp-dot seg-gain"></span>Gain</div>
          <div class="comp-pill-val mono">${fmtOptNum(c.gain, 3)} <span class="text-muted" style="font-size:10.5px">(+${fmtOptNum(wc.gain, 3)})</span></div>
        </div>
        <div class="comp-pill">
          <div class="comp-pill-label"><span class="comp-dot seg-interest"></span>Interest</div>
          <div class="comp-pill-val mono">${fmtOptNum(c.interest, 3)} <span class="text-muted" style="font-size:10.5px">(+${fmtOptNum(wc.interest, 3)})</span></div>
        </div>
        <div class="comp-pill">
          <div class="comp-pill-label"><span class="comp-dot seg-fit"></span>Fit</div>
          <div class="comp-pill-val mono">${fmtOptNum(c.fit, 3)} <span class="text-muted" style="font-size:10.5px">(+${fmtOptNum(wc.fit, 3)})</span></div>
        </div>
        <div class="comp-pill">
          <div class="comp-pill-label"><span class="comp-dot seg-urgency"></span>Urgency</div>
          <div class="comp-pill-val mono">${fmtOptNum(c.urgency, 3)} <span class="text-muted" style="font-size:10.5px">(+${fmtOptNum(wc.urgency, 3)})</span></div>
        </div>
        <div class="comp-pill">
          <div class="comp-pill-label"><span class="comp-dot seg-penalty"></span>Penalty</div>
          <div class="comp-pill-val mono">${Number(c.penalty) > 0 ? "+" : ""}${fmtOptNum(c.penalty, 3)}</div>
        </div>
      </div>

      <div class="rec-card-actions">
        <details style="flex:1 1 100%" ${!isMmrView && ev.rank === 1 ? "open" : ""}>
          <summary class="helper-text" style="cursor:pointer;font-weight:600">Chi tiết tính toán &amp; Giải thích tiêu chí (Reasoning · Kiểm chứng trọng số)</summary>
          <div class="reasoning-panel">
            ${reasoningRowsHtml}
            ${reasoning.formula_check
      ? `<div class="formula-audit-bar mono"><strong>Kiểm chứng tổng:</strong> ${escapeHtml(reasoning.formula_check)}</div>`
      : ""
    }
            <div class="raw-params-strip mono">
              <span><strong>M6 (${escapeHtml(gd.engine ? "CreditCalculator" : "M6")}):</strong> P_eff=${ce.effective_points}, P_use=${gd.p_use ?? 0}${gd.db_min_credit !== undefined && gd.db_min_credit !== null ? `, min_credit=${gd.db_min_credit}` : ""}, m_gap=${fmtOptNum(gd.m_gap, 3)}, src=${escapeHtml(ce.source)}</span>
              <span><strong>E5:</strong> cos=${fmtOptNum(ev.interest_cos_raw, 4)} trong [${fmtOptNum(cal.c_min, 3)}, ${fmtOptNum(cal.c_max, 3)}]</span>
              <span><strong>M4:</strong> f_tr=${fmtOptNum(sub.f_travel, 2)}, f_sl=${fmtOptNum(sub.f_slack, 2)}, f_pr=${fmtOptNum(sub.f_pref, 2)}, f_ex=${fmtOptNum(sub.f_exam, 2)}</span>
              ${st && st.most_similar_selected_id
      ? `<span><strong>P7 Sim:</strong> max_red=${fmtOptNum(st.max_redundancy, 3)} vs ${escapeHtml(st.most_similar_selected_id)} (cos=${fmtOptNum(st.raw_cosine_with_most_similar, 3)}, sem=${fmtOptNum(st.semantic_sim_with_most_similar, 3)}, rub=${fmtOptNum(st.rubric_sim_with_most_similar, 2)})</span>`
      : ""
    }
              <span><strong>Địa điểm:</strong> ${escapeHtml(ev.location || "Chưa rõ")}</span>
              ${ev.rec_embedding_text
      ? `<span style="flex:1 1 100%;word-break:break-word"><strong>4-Field Event Text:</strong> ${escapeHtml(ev.rec_embedding_text)}</span>`
      : ""
    }
            </div>
          </div>
        </details>
        ${actionButtonsHtml}
      </div>
    </div>
  `;
}

function renderMmrProfileSummary() {
  const box = $("#mmrProfileSummary");
  if (!box) return;
  const res = state.recLastResult || state.mmrLastResult;
  if (!res) {
    box.innerHTML = `Chưa có dữ liệu Scoring P6. Hãy chạy Scoring hoặc bấm <strong>Chạy Chọn lọc MMR (P7)</strong>.`;
    return;
  }
  const sum = res.pipeline_summary || {};
  const w = (res.profile_used && res.profile_used.weights) || {};
  const m6 = res.module6_state || res.demo_module6_state || {};
  const m6Name = res.module6_provider || m6.provider || "CreditCalculator";
  box.innerHTML = `
    <div class="badge-row" style="margin-bottom:6px">
      <span class="badge badge-teal mono">drl_database.db · ${sum.eligible_after_p5 ?? 0} ứng viên P6</span>
      <span class="badge badge-muted mono">Mốc: ${fmtShortDateTime(sum.reference_now)}</span>
    </div>
    <div class="mono" style="font-size:11.5px">
      ĐRL (${escapeHtml(m6Name)}): <strong>${m6.current_total ?? 0}/${m6.target_total ?? 85}đ</strong> ·
      w=(${fmtOptNum(w.w1_gain, 2)}, ${fmtOptNum(w.w2_interest, 2)}, ${fmtOptNum(w.w3_fit, 2)}, ${fmtOptNum(w.w4_urgency, 2)})
    </div>
  `;
}

function renderRecommendationResults() {
  const res = state.recLastResult;
  const pane = $("#recResultPane");
  if (!res) {
    pane.innerHTML = `<div class="card empty-state">Bấm <strong>Chạy Scoring (P5–P6)</strong> để xem bảng xếp hạng chưa MMR.</div>`;
    return;
  }

  const sum = res.pipeline_summary || {};
  const cal = res.interest_calibration || {};
  const m6 = res.module6_state || res.demo_module6_state || {};
  const m6Name = res.module6_provider || m6.provider || "CreditCalculator";
  const m6RuleVer = res.module6_rule_version || m6.rule_version || "drl2025-mvp-v1";
  const ranked = res.ranked_events || [];
  const dropped = res.dropped_events || [];
  const reasonCounts = sum.drop_reason_counts || {};
  const embFields = (cal.event_embedding_fields || ["title", "description", "topic", "format"]).join(" + ");

  const kpiHtml = `
    <div class="card">
      <div class="card-title-row">
        <h2 class="card-title">Danh sách Scoring P6 · Chưa áp dụng MMR (P4 → M4 / CreditCalculator M6 → P5 → P6)</h2>
        <div class="badge-row">
          <span class="mono text-muted" style="font-size:12px">${escapeHtml(res.elapsed_ms)} ms · mốc ${fmtShortDateTime(sum.reference_now)}</span>
          <button type="button" class="btn btn-primary btn-sm" data-open-mmr="1">Mở Bộ chọn MMR (P7) →</button>
          <button type="button" class="btn btn-ghost btn-sm" data-open-planner="1">Lập kế hoạch tuần (P7) →</button>
        </div>
      </div>
      <div class="badge-row" style="margin-top:8px">
        <span class="badge badge-teal mono">Nguồn: drl_database.db (${sum.total_batch_events ?? 0} sự kiện)</span>
        <span class="badge badge-muted mono">Event vec (${escapeHtml((cal.event_embedding_prefix || "passage: ").trim())}): ${escapeHtml(embFields)}</span>
        <span class="badge badge-muted mono">Module 6: ${escapeHtml(m6Name)} (${escapeHtml(m6RuleVer)})</span>
      </div>
      <div class="rec-kpi-grid" style="margin-top:12px">
        <div class="kpi-box">
          <div class="kpi-label">Đầu vào PREDICTED (DB)</div>
          <div class="kpi-val mono text-teal">${sum.predicted_events_entered_p5} <span class="text-muted" style="font-size:12px">/ ${sum.total_batch_events}</span></div>
          <div class="helper-text" style="font-size:11px">Bỏ ${sum.excluded_not_predicted} chưa PREDICTED</div>
        </div>
        <div class="kpi-box">
          <div class="kpi-label">Đạt P5 (Xếp hạng P6)</div>
          <div class="kpi-val mono text-teal">${sum.eligible_after_p5}</div>
          <div class="helper-text" style="font-size:11px">Bị lọc cứng P5: ${sum.dropped_by_p5}</div>
        </div>
        <div class="kpi-box">
          <div class="kpi-label">Interest [c_min .. c_max]</div>
          <div class="kpi-val mono" style="font-size:13.5px">[${fmtOptNum(cal.c_min, 3)}, ${fmtOptNum(cal.c_max, 3)}]</div>
          <div class="helper-text" style="font-size:11px">${cal.sample_count} sample · ${escapeHtml(cal.mode)}</div>
        </div>
        <div class="kpi-box">
          <div class="kpi-label">ĐRL hiện tại (${escapeHtml(m6Name)})</div>
          <div class="kpi-val mono">${m6.current_total ?? 0} / ${m6.target_total ?? 85}đ</div>
          <div class="helper-text" style="font-size:11px">Dư C1:${m6.remaining_cap_by_group?.C1 ?? 0} · C3:${m6.remaining_cap_by_group?.C3 ?? 0} · C4:${m6.remaining_cap_by_group?.C4 ?? 0}</div>
        </div>
      </div>

      <div class="rec-subtabs" style="margin-top:14px">
        <div class="status-filter-pills">
          <button type="button" class="filter-pill ${state.recSubTab === "ranked" ? "active" : ""}" data-rec-subtab="ranked">
            Xếp hạng Scoring P6 · Chưa MMR (${ranked.length})
          </button>
          <button type="button" class="filter-pill ${state.recSubTab === "dropped" ? "active" : ""}" data-rec-subtab="dropped">
            Bị lọc cứng P5 · Vì sao bị loại? (${dropped.length})
          </button>
        </div>
        <span class="mono text-muted" style="font-size:11.5px">
          w=(${fmtOptNum(res.profile_used?.weights?.w1_gain, 2)}, ${fmtOptNum(res.profile_used?.weights?.w2_interest, 2)}, ${fmtOptNum(res.profile_used?.weights?.w3_fit, 2)}, ${fmtOptNum(res.profile_used?.weights?.w4_urgency, 2)})
        </span>
      </div>
    </div>
  `;

  let bodyHtml = "";
  if (state.recSubTab === "ranked") {
    if (!ranked.length) {
      bodyHtml =
        Number(sum.total_batch_events || 0) === 0
          ? `<div class="card empty-state"><strong>Database <code>drl_database.db</code> hiện đang trống (0 sự kiện trong bảng <code>events</code>).</strong></div>`
          : `<div class="card empty-state">Không có sự kiện nào vượt qua bộ lọc cứng P5. Hãy xem tab <strong>Bị lọc cứng P5</strong> hoặc nới lỏng ràng buộc (mốc ngày, ngân sách, trần C1, lịch học).</div>`;
    } else {
      bodyHtml = ranked.map((ev) => renderRecEventCard(ev, { cal, isMmrView: false })).join("");
    }
  } else {
    const reasonKeys = Object.keys(reasonCounts).sort((a, b) => reasonCounts[b] - reasonCounts[a]);
    const filteredDrops =
      state.recDropReasonFilter === "ALL"
        ? dropped
        : dropped.filter((d) =>
          (d.reasons || []).some((r) => r.code === state.recDropReasonFilter)
        );

    const pillsHtml = `
      <div class="card" style="padding:12px 16px">
        <div class="status-filter-pills">
          <button type="button" class="filter-pill ${state.recDropReasonFilter === "ALL" ? "active" : ""}" data-drop-filter="ALL">
            Tất cả (${dropped.length})
          </button>
          ${reasonKeys
        .map(
          (code) => `
                <button type="button" class="filter-pill mono ${state.recDropReasonFilter === code ? "active" : ""}" data-drop-filter="${escapeHtml(code)}">
                  ${escapeHtml(code)} (${reasonCounts[code]})
                </button>
              `
        )
        .join("")}
        </div>
      </div>
    `;

    const listHtml = filteredDrops.length
      ? filteredDrops
        .map(
          (d) => `
              <div class="dropped-card">
                <div class="card-title-row">
                  <div>
                    <span class="mono text-muted" style="font-size:11.5px">${escapeHtml(d.event_id)} · ${escapeHtml(d.rubric_item_id || "?")} (${escapeHtml(d.parent_group_id || "?")})</span>
                    <div style="font-weight:700;font-size:13.5px">${escapeHtml(d.title)}</div>
                  </div>
                  <div class="badge-row">
                    ${(d.reasons || [])
              .map((r) => `<span class="badge badge-danger mono">${escapeHtml(r.code)}</span>`)
              .join("")}
                  </div>
                </div>
                ${d.description
              ? `<p class="dropped-event-desc">${escapeHtml(d.description)}</p>`
              : ""
            }
                <ul class="drop-reason-list">
                  ${(d.reasons || []).map((r) => `<li>${escapeHtml(r.message)}</li>`).join("")}
                </ul>
                ${Array.isArray(d.why_not) && d.why_not.length
              ? `<div class="whynot-suggestions">${d.why_not
                .map(
                  (w) =>
                    `<div class="whynot-suggestion"><strong>${escapeHtml(w.label)}:</strong> ${escapeHtml(w.suggestion)}</div>`
                )
                .join("")}</div>`
              : ""
            }
              </div>
            `
        )
        .join("")
      : `<div class="card empty-state">Không có sự kiện bị lọc khớp mã lý do này.</div>`;

    bodyHtml = pillsHtml + listHtml;
  }

  pane.innerHTML = kpiHtml + bodyHtml;
  renderMmrProfileSummary();
  renderPlannerProfileSummary();
}

function renderMmrResults() {
  const res = state.mmrLastResult;
  const pane = $("#mmrResultPane");
  if (!pane) return;
  if (!res) {
    pane.innerHTML = `<div class="card empty-state">Bấm <strong>Chạy Chọn lọc MMR (P7)</strong> để đa dạng hóa danh sách từ bảng Scoring P6.</div>`;
    return;
  }

  const sum = res.pipeline_summary || {};
  const cal = res.interest_calibration || {};
  const mmr = res.mmr_selection || null;
  const mmrCfg = (mmr && mmr.config) || {};
  const mmrMetrics = (mmr && mmr.metrics) || {};
  const simCal = (mmr && mmr.similarity_calibration) || {};
  const selected = res.selected_events || [];
  const ranked = res.ranked_events || [];

  const ildGain = Number(mmrMetrics.ild_gain || 0);
  const ildGainTxt = `${ildGain >= 0 ? "+" : ""}${fmtOptNum(ildGain, 3)}`;
  const mmrGroupsTxt = (mmrMetrics.mmr_groups || []).join(", ") || "—";
  const p6GroupsTxt = (mmrMetrics.p6_topn_groups || []).join(", ") || "—";
  const simRangeTxt =
    simCal.raw_cos_min != null && simCal.raw_cos_max != null
      ? `[${fmtOptNum(simCal.raw_cos_min, 3)}, ${fmtOptNum(simCal.raw_cos_max, 3)}]`
      : "—";

  const mmrBannerHtml = mmr
    ? `
      <div class="rec-mmr-banner" style="margin-top:10px">
        <div>
          <div class="kpi-label">P7 · Chọn danh sách MMR</div>
          <div class="kpi-val mono text-teal" style="font-size:13.5px">
            Top-${selected.length} (λ=${fmtOptNum(mmrCfg.lambda_param, 2)}, α=${fmtOptNum(mmrCfg.alpha_semantic, 2)})
          </div>
          <div class="helper-text" style="font-size:11px">
            Ghim: ${mmr.mandatory_count} · MMR: ${mmr.relevance_count} · Khám phá: ${mmr.exploration_count}
          </div>
        </div>
        <div>
          <div class="kpi-label">Đa dạng ILD (MMR vs P6)</div>
          <div class="kpi-val mono" style="font-size:13.5px">
            ${fmtOptNum(mmrMetrics.mmr_ild, 3)} <span class="text-muted" style="font-size:11.5px">vs ${fmtOptNum(mmrMetrics.p6_topn_ild, 3)}</span>
          </div>
          <div class="helper-text mono" style="font-size:11px;color:${ildGain >= 0 ? "var(--color-primary-hover)" : "#9A3412"}">
            ΔILD = ${ildGainTxt} · Sem ILD = ${fmtOptNum(mmrMetrics.mmr_semantic_ild, 3)}
          </div>
        </div>
        <div>
          <div class="kpi-label">Phủ nhóm ĐRL (MMR vs P6)</div>
          <div class="kpi-val mono" style="font-size:13.5px">
            ${mmrMetrics.mmr_group_coverage ?? 0} nhóm <span class="text-muted" style="font-size:11.5px">vs ${mmrMetrics.p6_topn_group_coverage ?? 0}</span>
          </div>
          <div class="helper-text mono" style="font-size:11px">
            [${escapeHtml(mmrGroupsTxt)}] vs [${escapeHtml(p6GroupsTxt)}]
          </div>
        </div>
        <div>
          <div class="kpi-label">Cosine cặp E5 (${escapeHtml(simCal.mode_applied || "raw")})</div>
          <div class="kpi-val mono" style="font-size:13.5px">${simRangeTxt}</div>
          <div class="helper-text mono" style="font-size:11px">
            Avg P6: ${fmtOptNum(mmrMetrics.mmr_avg_score, 3)} vs ${fmtOptNum(mmrMetrics.p6_topn_avg_score, 3)}
          </div>
        </div>
      </div>
    `
    : "";

  const compareRowsCount = Math.min(selected.length, ranked.length);
  const compareTableHtml =
    compareRowsCount > 0
      ? `
        <details style="margin-top:12px" open>
          <summary class="helper-text" style="cursor:pointer;font-weight:700">So sánh nhanh Top-${compareRowsCount}: Scoring gốc P6 (chưa MMR) vs Sau MMR (P7)</summary>
          <table class="mmr-compare-table">
            <thead>
              <tr>
                <th style="width:48px">#</th>
                <th>Scoring gốc P6 (chưa MMR)</th>
                <th>Sau chọn lọc MMR (P7)</th>
              </tr>
            </thead>
            <tbody>
              ${Array.from({ length: compareRowsCount }, (_, i) => {
        const rawEv = ranked[i];
        const mmrEv = selected[i];
        const st = mmrEv.selection_trace || {};
        const changed = rawEv.event_id !== mmrEv.event_id;
        const isExp = st.slot_type === "exploration";
        const rowClass = isExp ? "explore-row" : changed ? "changed-row" : "";
        const shiftTxt =
          Number(st.rank_delta || 0) > 0
            ? `↑+${st.rank_delta}`
            : Number(st.rank_delta || 0) < 0
              ? `↓${st.rank_delta}`
              : "=";
        return `
                  <tr class="${rowClass}">
                    <td class="mono"><strong>#${i + 1}</strong></td>
                    <td>
                      <span class="badge badge-muted mono">${escapeHtml(rawEv.rubric_item_id || "?")} (${escapeHtml(rawEv.parent_group_id || "?")})</span>
                      <span class="mono text-muted" style="font-size:11px">${fmtOptNum(rawEv.score_total, 3)}</span>
                      <div style="margin-top:3px;font-weight:600">${escapeHtml(rawEv.title)}</div>
                    </td>
                    <td>
                      <span class="badge ${isExp ? "badge-purple" : "badge-teal"} mono">${escapeHtml(isExp ? "KHÁM PHÁ" : st.slot_type === "mandatory" ? "GHIM" : "MMR")} · ${escapeHtml(mmrEv.rubric_item_id || "?")} (${escapeHtml(mmrEv.parent_group_id || "?")})</span>
                      <span class="mono text-muted" style="font-size:11px">${fmtOptNum(mmrEv.score_total, 3)} · ${escapeHtml(shiftTxt)} (P6 #${st.p6_rank ?? i + 1})</span>
                      <div style="margin-top:3px;font-weight:600">${escapeHtml(mmrEv.title)}</div>
                    </td>
                  </tr>
                `;
      }).join("")}
            </tbody>
          </table>
        </details>
      `
      : "";

  const headerHtml = `
    <div class="card">
      <div class="card-title-row">
        <h2 class="card-title">Kết quả Bộ chọn MMR (P7 · Đa dạng hóa Top-N)</h2>
        <span class="mono text-muted" style="font-size:12px">${escapeHtml(res.elapsed_ms)} ms · ${selected.length} / ${sum.eligible_after_p5 ?? 0} ứng viên P6</span>
      </div>
      ${mmrBannerHtml}
      ${compareTableHtml}
      <div class="rec-subtabs" style="margin-top:14px">
        <div class="status-filter-pills">
          <button type="button" class="filter-pill ${state.mmrSubTab === "selected" ? "active" : ""}" data-mmr-subtab="selected">
            Danh sách sau MMR · Top-${selected.length}
          </button>
          <button type="button" class="filter-pill ${state.mmrSubTab === "ranked" ? "active" : ""}" data-mmr-subtab="ranked">
            Scoring gốc P6 · Chưa MMR (${ranked.length})
          </button>
        </div>
        <button type="button" class="btn btn-ghost btn-sm" data-back-scoring="1">← Về trang Scoring (Tab 3)</button>
      </div>
    </div>
  `;

  const isMmrView = state.mmrSubTab === "selected";
  const bannerHtml = isMmrView ? renderExplainBannerHtml(res) : "";
  const list = isMmrView ? selected : ranked;
  const bodyHtml = list.length
    ? list.map((ev) => renderRecEventCard(ev, { cal, isMmrView })).join("")
    : `<div class="card empty-state">Không có sự kiện đủ điều kiện P5 để chọn lọc MMR. Hãy điều chỉnh ràng buộc ở Tab 3 (Scoring).</div>`;

  pane.innerHTML = headerHtml + bannerHtml + bodyHtml;
  renderMmrProfileSummary();
}

/* =========================================================================
   TAB 5: P7 WEEKLY SCHEDULE PLANNER (3-STAGE CP-SAT / GREEDY FALLBACK)
   ========================================================================= */

const PLANNER_TIER_META = {
  mandatory: { label: "Bắt buộc (6.4)", badgeClass: "badge-danger", cardClass: "tier-mandatory" },
  pinned: { label: "Đã xác nhận (DB)", badgeClass: "badge-purple", cardClass: "tier-pinned" },
  core: { label: "Core Plan", badgeClass: "badge-teal", cardClass: "tier-core" },
  optional: { label: "Optional (+)", badgeClass: "badge-orange", cardClass: "tier-optional" },
};

const PLANNER_TRACK_LABELS = {
  fixed_schedule: "Lịch cố định (theo giờ)",
  online_flexible: "Online linh hoạt",
  long_campaign: "Chiến dịch ≥ 3 ngày",
  date_only_unscheduled: "Chưa rõ giờ (All-day)",
};

const PLANNER_WARNING_TEXT = {
  target_capped_by_remaining_total:
    "Mục tiêu tuần vượt trần 100đ quy chế nên đã tự kẹp về R_total.",
  partial_target_shortfall:
    "Chưa đủ hoạt động hợp lệ trong tuần để đạt mục tiêu.",
  conflicts_with_personal_calendar:
    "Trùng lịch cá nhân (giữ lại vì đã đăng ký hoặc bắt buộc).",
  missing_exact_time: "Thiếu giờ cụ thể (00:00), tách sang dải All-day / linh hoạt.",
  long_campaign_unblocked: "Chiến dịch ≥ 3 ngày không khóa cứng lịch giờ.",
  online_no_fixed_time: "Online không cố định giờ, tách ra khu vực linh hoạt.",
  fee_unknown: "Chưa rõ lệ phí tham gia.",
};

function fmtVnd(amount, feeUnknown = false) {
  const val = Number(amount || 0);
  if (feeUnknown) return "Chưa rõ phí";
  if (val <= 0) return "Miễn phí (0đ)";
  return `${val.toLocaleString("vi-VN")}đ`;
}

function fmtGridDateHeader(isoDay) {
  const parts = String(isoDay || "").split("-");
  if (parts.length !== 3) return isoDay;
  const d = new Date(Date.UTC(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2])));
  const dowMap = ["CN", "T2", "T3", "T4", "T5", "T6", "T7"];
  const dow = dowMap[d.getUTCDay()] || "";
  return { dow, dateLabel: `${parts[2]}/${parts[1]}` };
}

function updatePlannerSummaryBadge() {
  const badge = $("#plannerSummaryBadge");
  if (!badge) return;
  const solverVal = $("#plannerSolverBackend") ? $("#plannerSolverBackend").value : "cpsat";
  const modeVal = $("#plannerMode") ? $("#plannerMode").value : "balanced";
  const kVal = $("#plannerMaxK") ? $("#plannerMaxK").value || "4" : "4";
  const kOptVal = $("#plannerMaxOptK") ? $("#plannerMaxOptK").value || "2" : "2";
  const solverLbl = solverVal === "greedy" ? "Greedy" : "CP-SAT";
  badge.textContent = `${solverLbl} · ${modeVal} · K=${kVal} (+${kOptVal})`;
}

function applyPlannerDefaultsToForm(defaults) {
  const d = defaults || (state.recBootstrap && state.recBootstrap.planner_defaults) || {};
  if ($("#plannerWeekStart")) $("#plannerWeekStart").value = "2026-11-16";
  if ($("#plannerWeeklyTarget")) $("#plannerWeeklyTarget").value = "";
  if ($("#plannerMode")) $("#plannerMode").value = d.default_mode || "balanced";
  if ($("#plannerMaxK")) $("#plannerMaxK").value = d.default_max_events_k ?? 4;
  if ($("#plannerMaxOptK")) $("#plannerMaxOptK").value = d.default_k_opt ?? 2;
  if ($("#plannerMaxBudget")) $("#plannerMaxBudget").value = "";
  if ($("#plannerHurdleTheta")) {
    $("#plannerHurdleTheta").value =
      d.optional_hurdle_theta !== undefined ? Number(d.optional_hurdle_theta).toFixed(2) : "0.60";
  }
  const hasOrtools =
    state.recBootstrap && state.recBootstrap.planner_has_ortools !== undefined
      ? Boolean(state.recBootstrap.planner_has_ortools)
      : true;
  if ($("#plannerSolverBackend")) {
    $("#plannerSolverBackend").value =
      d.prefer_cpsat === false || !hasOrtools ? "greedy" : "cpsat";
  }
  const ortBadge = $("#plannerOrtStatusBadge");
  if (ortBadge) {
    ortBadge.textContent = hasOrtools ? "OR-Tools ✓" : "Fallback only";
    ortBadge.className = `badge ${hasOrtools ? "badge-teal" : "badge-orange"} mono`;
  }
  updatePlannerSummaryBadge();
}

function renderPlannerProfileSummary() {
  const box = $("#plannerProfileSummary");
  if (!box) return;
  const res = state.plannerLastResult || state.recLastResult || state.mmrLastResult;
  const userId = state.recActivePersonaId || "demo_sv_01";
  const refDate = ($("#recRefNow") && $("#recRefNow").value) || "2026-10-01";
  const homeCampus = ($("#recHomeCampus") && $("#recHomeCampus").value) || "cs1_nvc";
  const p5BudgetRaw = ($("#recMaxBudget") && $("#recMaxBudget").value.trim()) || "";
  const p5BudgetTxt = p5BudgetRaw === "" ? "Không giới hạn" : `${Number(p5BudgetRaw).toLocaleString("vi-VN")}đ`;
  const cPts =
    Number($("#recPtsC1")?.value || 0) +
    Number($("#recPtsC2")?.value || 0) +
    Number($("#recPtsC3")?.value || 0) +
    Number($("#recPtsC4")?.value || 0) +
    Number($("#recPtsC5")?.value || 0);
  const tgtTotal = Number($("#recTargetTotal")?.value || 85);

  if (!res) {
    box.innerHTML = `
      <div class="badge-row" style="margin-bottom:5px">
        <span class="badge badge-teal mono">user: ${escapeHtml(userId)}</span>
        <span class="badge badge-muted mono">Mốc ref_now: ${escapeHtml(refDate)}</span>
      </div>
      <div class="mono" style="font-size:11.5px">
        ĐRL (M6): <strong>${cPts}/${tgtTotal}đ</strong> · Cơ sở: <strong>${escapeHtml(homeCampus)}</strong> · Lọc lẻ P5: <strong>${escapeHtml(p5BudgetTxt)}</strong>
      </div>
    `;
    return;
  }

  const sum = res.pipeline_summary || {};
  const m6 = res.demo_module6_state || {};
  const confirmedCount = Array.isArray(sum.confirmed_event_ids) ? sum.confirmed_event_ids.length : 0;
  const interestedCount = Array.isArray(sum.interested_event_ids) ? sum.interested_event_ids.length : 0;
  box.innerHTML = `
    <div class="badge-row" style="margin-bottom:5px">
      <span class="badge badge-teal mono">user: ${escapeHtml(userId)}</span>
      <span class="badge badge-muted mono">Đạt P5: ${sum.eligible_after_p5 ?? 0} SK</span>
      <span class="badge badge-muted mono">Mốc: ${fmtShortDateTime(sum.reference_now || `${refDate}T08:00:00+07:00`)}</span>
      ${confirmedCount > 0
      ? `<span class="badge badge-purple mono">DB xác nhận (C): ${confirmedCount}</span>`
      : ""
    }
      ${interestedCount > 0
      ? `<span class="badge badge-orange mono">Quan tâm (I_user): ${interestedCount}</span>`
      : ""
    }
    </div>
    <div class="mono" style="font-size:11.5px">
      ĐRL (Demo M6): <strong>${m6.current_total ?? cPts}/${m6.target_total ?? tgtTotal}đ</strong> ·
      Cơ sở: <strong>${escapeHtml(homeCampus)}</strong> ·
      Lọc lẻ P5: <strong>${escapeHtml(p5BudgetTxt)}</strong>
    </div>
  `;
}

function buildPlannerPayloadFromForm() {
  const payload = buildRecPayloadFromForm({ includeMmr: false });
  delete payload.mmr;
  const weekStart = $("#plannerWeekStart") ? $("#plannerWeekStart").value.trim() : "";
  const wtRaw = $("#plannerWeeklyTarget") ? $("#plannerWeeklyTarget").value.trim() : "";
  const maxKRaw = $("#plannerMaxK") ? $("#plannerMaxK").value.trim() : "4";
  const maxOptKRaw = $("#plannerMaxOptK") ? $("#plannerMaxOptK").value.trim() : "2";
  const budgetRaw = $("#plannerMaxBudget") ? $("#plannerMaxBudget").value.trim() : "";
  const solverVal = $("#plannerSolverBackend") ? $("#plannerSolverBackend").value : "cpsat";
  const thetaRaw = $("#plannerHurdleTheta") ? $("#plannerHurdleTheta").value.trim() : "0.60";

  payload.planner = {
    week_start: weekStart || null,
    weekly_target: wtRaw === "" ? null : Number(wtRaw),
    mode: $("#plannerMode") ? $("#plannerMode").value : "balanced",
    max_events_k: maxKRaw === "" ? 4 : Number(maxKRaw),
    max_optional_k: maxOptKRaw === "" ? 2 : Number(maxOptKRaw),
    max_budget_vnd: budgetRaw === "" ? null : Number(budgetRaw),
    prefer_cpsat: solverVal !== "greedy",
    optional_hurdle_theta: thetaRaw === "" ? 0.6 : Number(thetaRaw),
  };
  return payload;
}

async function runPlannerQuery() {
  const btn = $("#btnPlannerRun");
  if (btn) btn.disabled = true;
  try {
    const payload = buildPlannerPayloadFromForm();
    const res = await fetch("/api/recommendation/plan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      state.plannerLastError = {
        status: res.status,
        error: data.error || `HTTP ${res.status}`,
        violations: Array.isArray(data.violations) ? data.violations : [],
      };
      renderPlannerResults();
      showToast(`Planner lỗi: ${state.plannerLastError.error}`);
      return;
    }
    state.plannerLastError = null;
    state.plannerLastResult = data;
    state.plannerNeedsRefresh = false;
    renderPlannerResults();
  } catch (err) {
    state.plannerLastError = {
      status: 0,
      error: err.message,
      violations: [],
    };
    renderPlannerResults();
    showToast(`Lỗi chạy Planner: ${err.message}`);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function renderPlannerEventCard(item, { isOptional = false } = {}) {
  const tierMeta = PLANNER_TIER_META[item.tier] || PLANNER_TIER_META.core;
  const trackLabel = PLANNER_TRACK_LABELS[item.display_track] || item.display_track || "Lịch cố định";
  const timeTxt =
    item.display_track === "date_only_unscheduled"
      ? `${item.start_datetime ? fmtShortDateTime(item.start_datetime) : "Trong tuần"} (Chưa rõ giờ)`
      : item.start_datetime
      ? `${fmtShortDateTime(item.start_datetime)} → ${fmtShortDateTime(item.end_datetime)}`
      : item.is_online_flexible
        ? "Linh hoạt trong tuần (không khóa giờ)"
        : "Không khóa giờ";

  const warnPills = (item.warnings || [])
    .map((w) => {
      const txt = PLANNER_WARNING_TEXT[w] || w;
      return `<span class="badge badge-orange mono" title="${escapeHtml(txt)}">${escapeHtml(w)}</span>`;
    })
    .join("");

  return `
    <div class="rec-card planner-event-card ${tierMeta.cardClass}">
      <div class="rec-card-top">
        <div>
          <div class="badge-row" style="margin-bottom:5px">
            <span class="badge ${tierMeta.badgeClass} mono">${escapeHtml(tierMeta.label)}</span>
            <span class="badge badge-teal mono">${escapeHtml(item.rubric_item_id || "?")} · ${escapeHtml(item.parent_group_id || "?")}</span>
            <span class="badge badge-muted mono">${escapeHtml(trackLabel)}</span>
            ${item.is_interested ? `<span class="badge badge-orange mono">★ Quan tâm (I_user)</span>` : ""}
            ${item.online_mode === "online"
      ? `<span class="badge badge-teal mono">Online</span>`
      : ""
    }
          </div>
          <h3 class="card-subtitle" style="font-size:14.5px">${escapeHtml(item.title)}</h3>
          <div class="rec-meta-line" style="margin-top:4px">
            <span class="mono">ID: ${escapeHtml(item.event_id)}</span>
            <span>📅 ${escapeHtml(timeTxt)}</span>
            <span>⏱ ${item.duration_min ?? 0}p · 🚶 ${item.estimated_travel_min ?? 0}p</span>
            <span>💰 ${escapeHtml(fmtVnd(item.fee_vnd, item.fee_unknown))}</span>
          </div>
          ${item.conflicts_with_personal_calendar
      ? `<div class="mono" style="margin-top:4px;font-size:11.5px;color:#B91C1C;">⚠ Trùng lịch cá nhân: ${escapeHtml(item.personal_conflict_detail || "Busy")}</div>`
      : ""
    }
        </div>
        <div class="rec-score-box">
          <div class="rec-score-total mono">+${fmtOptNum(item.marginal_effective_points, 2)}đ</div>
          <div class="helper-text mono" style="font-size:11px">p_i = ${fmtOptNum(item.expected_points, 2)}đ</div>
        </div>
      </div>

      <div class="planner-item-metrics mono">
        <span>Int: <strong>${fmtOptNum(item.interest, 3)}</strong></span>
        <span>Fit: <strong>${fmtOptNum(item.fit, 3)}</strong></span>
        <span>Urg: <strong>${fmtOptNum(item.urgency, 3)}</strong></span>
        <span>cost: <strong>${fmtOptNum(item.mode_cost, 3)}</strong></span>
        ${isOptional && item.optional_net_utility !== null && item.optional_net_utility !== undefined
      ? `<span>net_opt: <strong class="text-teal">${Number(item.optional_net_utility) >= 0 ? "+" : ""}${fmtOptNum(item.optional_net_utility, 3)}</strong></span>`
      : ""
    }
      </div>
      ${warnPills ? `<div class="badge-row">${warnPills}</div>` : ""}
    </div>
  `;
}

function _protoParseIsoParts(iso) {
  const m = String(iso || "").trim().match(/^(\d{4}-\d{2}-\d{2})(?:T(\d{2}):(\d{2}))?/);
  if (!m) return null;
  const date = m[1];
  const hasTime = m[2] !== undefined && m[3] !== undefined;
  return {
    date,
    hasTime,
    min: hasTime ? Number(m[2]) * 60 + Number(m[3]) : null,
    hm: hasTime ? `${m[2]}:${m[3]}` : "",
  };
}

function _protoAddDaysYmd(ymd, deltaDays) {
  const parts = String(ymd || "").split("-").map((n) => parseInt(n, 10));
  if (parts.length !== 3) return ymd;
  const d = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2] + deltaDays));
  const yyyy = d.getUTCFullYear();
  const mm = String(d.getUTCMonth() + 1).padStart(2, "0");
  const dd = String(d.getUTCDate()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd}`;
}

function _protoLayoutDayOverlapColumns(items) {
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
    const used = new Set(active.map((a) => a.col));
    let col = 0;
    while (used.has(col)) col += 1;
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

const PROTO_FLEX_DONE_KEY = "proto_plan_done_flex_tasks_v1";

function _protoLoadDoneFlexTasks() {
  try {
    const raw = localStorage.getItem(PROTO_FLEX_DONE_KEY);
    const arr = raw ? JSON.parse(raw) : [];
    return new Set(Array.isArray(arr) ? arr.map((x) => String(x)) : []);
  } catch (_) {
    return new Set();
  }
}

function _protoSaveDoneFlexTasks(doneSet) {
  try {
    localStorage.setItem(PROTO_FLEX_DONE_KEY, JSON.stringify(Array.from(doneSet)));
  } catch (_) {}
}

function toggleProtoFlexTaskDone(eventId) {
  const key = String(eventId || "").trim();
  if (!key) return;
  const doneSet = _protoLoadDoneFlexTasks();
  if (doneSet.has(key)) {
    doneSet.delete(key);
  } else {
    doneSet.add(key);
  }
  _protoSaveDoneFlexTasks(doneSet);
  renderPlannerResults();
}

function toggleProtoPersonalLayer() {
  state.plannerShowPersonal = state.plannerShowPersonal === false;
  renderPlannerResults();
}

function _protoResolveFlexTaskDayIndices(ev, weekDays) {
  if (ev.display_track === "online_flexible") {
    return weekDays.map((_, i) => i);
  }
  const s = _protoParseIsoParts(ev.start_datetime);
  const e = _protoParseIsoParts(ev.end_datetime);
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

function buildPrototypeLegendPanelHtml(pr) {
  const showPersonal = state.plannerShowPersonal !== false;
  const doneFlexSet = _protoLoadDoneFlexTasks();
  const personalEvents = Array.isArray(pr.personal_events) ? pr.personal_events : [];
  const timedPlanEvents = Array.isArray(pr.timed_plan_events) ? pr.timed_plan_events : [];
  const flexEvents = Array.isArray(pr.flexible_events) ? pr.flexible_events : [];

  const personal = showPersonal ? personalEvents : [];
  const hasPersonalBusy = personal.some((pe) => !pe.is_exam && (pe.is_all_day || pe.busy_status !== "free"));
  const hasPersonalFree = personal.some((pe) => !pe.is_exam && !pe.is_all_day && pe.busy_status === "free");
  const hasPersonalExam = personal.some((pe) => Boolean(pe.is_exam));

  const activeDrl = [
    ...timedPlanEvents,
    ...flexEvents.filter((ev) => !doneFlexSet.has(String(ev.event_id || ""))),
  ];
  const hasPinned = activeDrl.some((ev) => ev.tier === "pinned");
  const hasMandatory = activeDrl.some((ev) => ev.tier === "mandatory");
  const hasCore = activeDrl.some((ev) => !ev.tier || ev.tier === "core");
  const hasOptional = activeDrl.some((ev) => ev.tier === "optional");
  const hasDoneTask = flexEvents.some((ev) => doneFlexSet.has(String(ev.event_id || "")));
  const hasConflict = timedPlanEvents.some((ev) => Boolean(ev.conflicts_with_personal_calendar));

  const items = [];
  if (hasPersonalBusy) items.push(`<div class="proto-cal-legend-item"><span class="proto-legend-swatch is-personal-busy"></span><span>Lịch cá nhân (Bận)</span></div>`);
  if (hasPersonalFree) items.push(`<div class="proto-cal-legend-item"><span class="proto-legend-swatch is-personal-free"></span><span>Lịch cá nhân (Rảnh)</span></div>`);
  if (hasPersonalExam) items.push(`<div class="proto-cal-legend-item"><span class="proto-legend-swatch is-personal-exam"></span><span>Lịch thi</span></div>`);
  if (hasPinned) items.push(`<div class="proto-cal-legend-item"><span class="proto-legend-swatch is-pinned"></span><span>Đã đăng ký trước</span></div>`);
  if (hasMandatory) items.push(`<div class="proto-cal-legend-item"><span class="proto-legend-swatch is-mandatory"></span><span>Bắt buộc (6.4)</span></div>`);
  if (hasCore) items.push(`<div class="proto-cal-legend-item"><span class="proto-legend-swatch is-core"></span><span>Đề xuất chính (Core)</span></div>`);
  if (hasOptional) items.push(`<div class="proto-cal-legend-item"><span class="proto-legend-swatch is-optional"></span><span>Tùy chọn (Optional)</span></div>`);
  if (hasDoneTask) items.push(`<div class="proto-cal-legend-item"><span class="proto-legend-swatch is-done">✓</span><span>Task linh hoạt đã xong</span></div>`);
  if (hasConflict) items.push(`<div class="proto-cal-legend-item"><span class="proto-legend-swatch is-conflict">⚠</span><span>Trùng lịch cá nhân</span></div>`);

  if (!items.length && !personalEvents.length) return "";

  return `
    <aside class="proto-cal-legend-panel" aria-label="Chú thích màu lịch">
      ${items.length ? `
        <div class="proto-cal-legend-title">Chú thích</div>
        <div class="proto-cal-legend-list">${items.join("")}</div>
      ` : ""}
      ${personalEvents.length > 0 ? `
        ${items.length ? `<div class="proto-cal-legend-divider"></div>` : ""}
        <label class="proto-cal-toggle-label">
          <input type="checkbox" ${showPersonal ? "checked" : ""} onchange="toggleProtoPersonalLayer()" />
          <span>Hiện lịch cá nhân (${personalEvents.length})</span>
        </label>
      ` : ""}
    </aside>
  `;
}

function buildPrototypeCalendarTimelineHtml(pr) {
  const weekStart = pr.week_start || "";
  if (!weekStart) return "";
  const weekDays = [];
  for (let i = 0; i < 7; i += 1) weekDays.push(_protoAddDaysYmd(weekStart, i));
  const dayIndex = new Map(weekDays.map((d, idx) => [d, idx]));
  const showPersonal = state.plannerShowPersonal !== false;
  const doneFlexSet = _protoLoadDoneFlexTasks();

  const timedEvents = Array.isArray(pr.timed_plan_events) ? pr.timed_plan_events : [];
  const personalEvents = Array.isArray(pr.personal_events) ? pr.personal_events : [];
  const flexEvents = Array.isArray(pr.flexible_events) ? pr.flexible_events : [];

  const allDayByDay = weekDays.map(() => []);
  const timedByDay = weekDays.map(() => []);
  let minHour = 7;
  let maxHour = 22;

  if (showPersonal) {
    personalEvents.forEach((pe) => {
      const s = _protoParseIsoParts(pe.start_datetime);
      const e = _protoParseIsoParts(pe.end_datetime);
      if (!s) return;
      if (pe.is_all_day || !s.hasTime) {
        const endDate = e?.date || s.date;
        weekDays.forEach((d, idx) => {
          if (d >= s.date && (e ? d < endDate || d === s.date : d === s.date)) {
            allDayByDay[idx].push({ kind: "personal", title: pe.title || "All-day" });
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
        kind: "personal",
        pe,
        startMin,
        endMin,
        timeLabel: `${s.hm}${e?.hm ? `–${e.hm}` : ""}`,
      });
    });
  }

  flexEvents.forEach((ev) => {
    const eidStr = String(ev.event_id || "");
    const isDone = doneFlexSet.has(eidStr);
    const indices = _protoResolveFlexTaskDayIndices(ev, weekDays);
    indices.forEach((idx) => {
      allDayByDay[idx].push({
        kind: "flex_task",
        ev,
        eidStr,
        isDone,
        title: ev.title || ev.event_id,
      });
    });
  });

  timedEvents.forEach((ev) => {
    const s = _protoParseIsoParts(ev.start_datetime);
    const e = _protoParseIsoParts(ev.end_datetime);
    if (!s || !s.hasTime) return;
    const idx = dayIndex.get(s.date);
    if (idx === undefined) return;
    const startMin = Math.max(0, s.min);
    const rawEnd = e && e.date === s.date && e.hasTime ? e.min : startMin + (ev.duration_min || 90);
    const endMin = Math.min(24 * 60, Math.max(startMin + 30, rawEnd));
    minHour = Math.min(minHour, Math.floor(startMin / 60));
    maxHour = Math.max(maxHour, Math.ceil(endMin / 60));
    timedByDay[idx].push({
      kind: "drl",
      ev,
      startMin,
      endMin,
      timeLabel: `${s.hm}${e?.hm ? `–${e.hm}` : ""}`,
    });
  });

  const hasAllDay = allDayByDay.some((arr) => arr.length > 0);
  const pxPerHour = 58;
  const totalHours = Math.max(1, maxHour - minHour);
  const bodyHeight = totalHours * pxPerHour + 16;
  const startOriginMin = minHour * 60;

  const hourLabelsHtml = [];
  for (let h = minHour; h < maxHour; h += 1) {
    const topPx = (h - minHour) * pxPerHour + 6;
    hourLabelsHtml.push(`<div class="proto-cal-hour-label mono" style="top:${topPx}px">${String(h).padStart(2, "0")}:00</div>`);
  }

  const dayColsHtml = timedByDay.map((items) => {
    const laidOut = _protoLayoutDayOverlapColumns(items);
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
      const style = `top:${topPx.toFixed(1)}px;min-height:${naturalHeight.toFixed(1)}px;max-height:${maxAvailPx.toFixed(1)}px;height:auto;left:calc(${leftPct.toFixed(2)}% + 2px);width:calc(${widthPct.toFixed(2)}% - 4px);`;

      if (item.kind === "personal") {
        const pe = item.pe;
        const cls = pe.is_exam ? "is-personal-exam" : pe.busy_status === "free" ? "is-personal-free" : "is-personal-busy";
        const tip = `[${pe.source}] ${pe.title} (${item.timeLabel}) · blocks=${pe.blocks_schedule}`;
        return `
          <div class="proto-cal-block ${cls}" style="${style}" title="${escapeHtml(tip)}">
            <div class="proto-cal-block-top mono"><span>${escapeHtml(item.timeLabel)}</span><span>${pe.is_exam ? "THI" : pe.busy_status === "free" ? "Free" : "Busy"}</span></div>
            <div class="proto-cal-block-title">${escapeHtml(pe.title || "Lịch cá nhân")}</div>
          </div>
        `;
      }

      const ev = item.ev;
      const tier = ev.tier || "core";
      const conflictCls = ev.conflicts_with_personal_calendar ? " is-conflict" : "";
      const tip = `${ev.event_id} · ${ev.title} (${item.timeLabel})${ev.conflicts_with_personal_calendar ? ` · ⚠ ${ev.personal_conflict_detail || ""}` : ""}`;
      return `
        <div class="proto-cal-block tier-${escapeHtml(tier)}${conflictCls}" style="${style}" title="${escapeHtml(tip)}">
          <div class="proto-cal-block-top mono">
            <span>${escapeHtml(ev.parent_group_id || "?")} +${fmtOptNum(ev.marginal_effective_points, 1)}đ</span>
            <span>${ev.conflicts_with_personal_calendar ? "⚠" : ev.is_interested ? "★" : ""}</span>
          </div>
          <div class="proto-cal-block-title">${escapeHtml(ev.title || ev.event_id)}</div>
        </div>
      `;
    }).join("");
    return `<div class="proto-cal-day-col" style="height:${bodyHeight}px">${blocksHtml}</div>`;
  }).join("");

  return `
    <div class="proto-cal-wrap">
      <div class="proto-cal-inner">
        <div class="proto-cal-head">
          <div class="proto-cal-head-cell is-axis">Giờ</div>
          ${weekDays.map((d) => {
            const hdr = fmtGridDateHeader(d);
            return `<div class="proto-cal-head-cell"><div>${escapeHtml(hdr.dow)}</div><div class="mono text-muted" style="font-size:11px">${escapeHtml(hdr.dateLabel)}</div></div>`;
          }).join("")}
        </div>
        ${hasAllDay ? `
          <div class="proto-cal-allday">
            <div class="proto-cal-allday-axis mono">Task / Ngày</div>
            ${allDayByDay.map((arr) => `
              <div class="proto-cal-allday-cell">
                ${arr.map((it) => {
                  if (it.kind === "flex_task") {
                    const tier = it.ev?.tier || "core";
                    const doneCls = it.isDone ? " is-task-done" : "";
                    return `
                      <label class="proto-cal-task-chip tier-${escapeHtml(tier)}${doneCls}" title="${escapeHtml(it.title)}">
                        <input type="checkbox" class="proto-cal-task-cb" ${it.isDone ? "checked" : ""}
                          onchange="toggleProtoFlexTaskDone('${escapeHtml(it.eidStr)}')" />
                        <span class="proto-cal-task-title">${escapeHtml(it.title)}</span>
                      </label>
                    `;
                  }
                  return `<div class="proto-cal-allday-chip" title="${escapeHtml(it.title)}">${escapeHtml(it.title)}</div>`;
                }).join("")}
              </div>
            `).join("")}
          </div>
        ` : ""}
        <div class="proto-cal-body">
          <div class="proto-cal-hours" style="height:${bodyHeight}px">${hourLabelsHtml.join("")}</div>
          ${dayColsHtml}
        </div>
      </div>
    </div>
  `;
}

function renderPlannerResults() {
  const pane = $("#plannerResultPane");
  if (!pane) return;

  const errorBannerHtml = state.plannerLastError
    ? `
      <div class="card planner-error-box">
        <div class="card-title-row">
          <h2 class="card-title" style="color:#991B1B">Lỗi kiểm tra đầu vào (HTTP ${escapeHtml(state.plannerLastError.status || 400)})</h2>
          <span class="badge badge-danger mono">PlannerValidationError</span>
        </div>
        <div style="margin-top:6px;font-weight:600;color:#7F1D1D">${escapeHtml(state.plannerLastError.error)}</div>
        ${state.plannerLastError.violations.length
      ? `<ul class="drop-reason-list" style="margin-top:8px">
                ${state.plannerLastError.violations
        .map(
          (v) =>
            `<li><code class="mono">${escapeHtml(v.code || "violation")}</code>: ${escapeHtml(v.message || JSON.stringify(v))}</li>`
        )
        .join("")}
               </ul>`
      : ""
    }
      </div>
    `
    : "";

  const res = state.plannerLastResult;
  if (!res || !res.planner_result) {
    pane.innerHTML =
      errorBannerHtml ||
      `<div class="card empty-state">Bấm <strong>Chạy Lập kế hoạch tuần (P7)</strong> để xem lịch tuần theo giờ thực + lớp lịch cá nhân (v2.0).</div>`;
    renderPlannerProfileSummary();
    return;
  }

  const pr = res.planner_result;
  const sum = res.pipeline_summary || {};
  const m6 = res.demo_module6_state || {};
  const ca = pr.constraints_applied || {};
  const mc = pr.metrics_core || {};
  const mt = pr.metrics_total || {};
  const si = pr.solver_info || {};
  const coreEvents = pr.core_events || [];
  const optionalEvents = pr.optional_events || [];
  const flexibleEvents = pr.flexible_events || [];
  const timedPlanEvents = pr.timed_plan_events || [];
  const personalEvents = pr.personal_events || [];
  const excludedEvents = pr.excluded_from_week || [];
  const droppedEvents = res.dropped_events || [];

  const statusMeta =
    pr.status === "optimal"
      ? { text: "Đạt mục tiêu (optimal)", cls: "badge-teal" }
      : pr.status === "partial_target"
        ? { text: "Chưa đủ mục tiêu (partial_target)", cls: "badge-orange" }
        : { text: "Không có sự kiện trong tuần (empty_pool)", cls: "badge-muted" };

  const backendLabel = si.backend === "cp_sat" ? "CP-SAT (OR-Tools)" : `Fallback (${si.backend || "greedy"})`;
  const budgetCapTxt =
    ca.max_budget_vnd !== null && ca.max_budget_vnd !== undefined
      ? fmtVnd(ca.max_budget_vnd, false)
      : "Không giới hạn";

  const remCaps = ca.remaining_cap_by_group || {};
  const groupCaps = m6.group_caps || { C1: 30, C2: 20, C3: 25, C4: 25, C5: 30 };
  const gainedTotalByGroup = mt.points_gained_by_group || {};
  const projTotalByGroup = mt.projected_by_group || {};

  const groupStripHtml = ["C1", "C2", "C3", "C4", "C5"]
    .map((grp) => {
      const gained = Number(gainedTotalByGroup[grp] || 0);
      const proj = Number(projTotalByGroup[grp] || 0);
      const cap = Number(groupCaps[grp] || 25);
      const rem = Number(remCaps[grp] ?? Math.max(0, cap - proj));
      return `
        <div class="planner-group-pill">
          <div class="mono" style="font-weight:700;color:var(--color-fg-teal)">${grp}</div>
          <div class="mono" style="font-size:12px"><strong>${fmtOptNum(proj, 1)}</strong> / ${fmtOptNum(cap, 0)}</div>
          <div class="mono text-muted" style="font-size:11px">+${fmtOptNum(gained, 1)}đ (dư ${fmtOptNum(rem, 1)})</div>
        </div>
      `;
    })
    .join("");

  const globalWarningsHtml =
    Array.isArray(pr.warnings) && pr.warnings.length
      ? `
        <div class="planner-warning-strip">
          ${pr.warnings
        .map(
          (w) =>
            `<span class="badge badge-orange mono" title="${escapeHtml(PLANNER_WARNING_TEXT[w] || w)}">⚠ ${escapeHtml(PLANNER_WARNING_TEXT[w] || w)}</span>`
        )
        .join("")}
        </div>
      `
      : "";

  const kpiCardHtml = `
    <div class="card">
      <div class="card-title-row">
        <div>
          <h2 class="card-title">Kế hoạch tuần ${escapeHtml(pr.week_start)} → ${escapeHtml(pr.week_end)}</h2>
          <div class="helper-text mono" style="font-size:11.5px">
            mode: <strong>${escapeHtml(pr.mode)}</strong> · target_source: ${escapeHtml(pr.target_source)} ·
            trong tuần: ${si.candidate_count ?? sum.in_week_candidates ?? 0}/${sum.eligible_after_p5 ?? 0} SK đạt P5
          </div>
        </div>
        <div class="badge-row">
          <span class="badge ${statusMeta.cls} mono">${escapeHtml(statusMeta.text)}</span>
          <span class="badge ${si.backend === "cp_sat" ? "badge-teal" : "badge-orange"} mono">
            ${escapeHtml(backendLabel)} · ${fmtOptNum(si.solve_ms, 2)} ms
          </span>
        </div>
      </div>

      <div class="badge-row" style="margin-top:8px">
        <span class="badge badge-muted mono">Step1: ${escapeHtml(si.status_step1 || "—")} (G*=${fmtOptNum(pr.max_achievable_points, 2)})</span>
        <span class="badge badge-muted mono">Step2: ${escapeHtml(si.status_step2 || "—")}</span>
        <span class="badge badge-muted mono">Step3: ${escapeHtml(si.status_step3 || "—")}</span>
        ${pr.target_capped_by_total
      ? `<span class="badge badge-orange mono">Target kẹp trần 100: ${fmtOptNum(pr.raw_target_points, 1)} → ${fmtOptNum(pr.target_points, 1)}</span>`
      : ""
    }
      </div>

      <div class="planner-kpi-grid" style="margin-top:12px">
        <div class="kpi-box">
          <div class="kpi-label">Điểm Core Plan</div>
          <div class="kpi-val mono text-teal">+${fmtOptNum(mc.total_points_gained, 2)} <span class="text-muted" style="font-size:12px">/ ${fmtOptNum(pr.target_points, 1)}đ</span></div>
          <div class="helper-text mono" style="font-size:11px">
            Dự kiến: ${fmtOptNum(mc.projected_total_score, 1)}/100đ · G*=${fmtOptNum(pr.max_achievable_points, 1)}
          </div>
        </div>
        <div class="kpi-box">
          <div class="kpi-label">Tổng (Core + Optional)</div>
          <div class="kpi-val mono text-teal">+${fmtOptNum(mt.total_points_gained, 2)}đ</div>
          <div class="helper-text mono" style="font-size:11px">
            Dự kiến: ${fmtOptNum(mt.projected_total_score, 1)}/100đ ${pr.shortfall_points > 0 ? `· Thiếu ${fmtOptNum(pr.shortfall_points, 1)}đ` : ""}
          </div>
        </div>
        <div class="kpi-box">
          <div class="kpi-label">Số hoạt động (K / +K_opt)</div>
          <div class="kpi-val mono">${mc.event_count ?? 0} <span class="text-muted" style="font-size:12px">+ ${optionalEvents.length} opt</span></div>
          <div class="helper-text mono" style="font-size:11px">
            Theo giờ: ${mt.timed_event_count ?? timedPlanEvents.length} · Linh hoạt: ${mt.flexible_event_count ?? flexibleEvents.length} · Lịch cá nhân: ${personalEvents.length}
          </div>
        </div>
        <div class="kpi-box">
          <div class="kpi-label">Chi phí &amp; Thời gian tuần</div>
          <div class="kpi-val mono" style="font-size:14px">${escapeHtml(fmtVnd(mt.total_fee_vnd, false))}</div>
          <div class="helper-text mono" style="font-size:11px">
            Trần B: ${escapeHtml(budgetCapTxt)} · ${mt.total_duration_min ?? 0}p (+${mt.total_travel_min ?? 0}p đi)
          </div>
        </div>
      </div>

      <div class="planner-group-strip" style="margin-top:10px">${groupStripHtml}</div>
      ${globalWarningsHtml}
    </div>
  `;

  const calendarHtml = buildPrototypeCalendarTimelineHtml(pr);
  const protoLegendHtml = calendarHtml ? buildPrototypeLegendPanelHtml(pr) : "";
  const gridCardHtml = calendarHtml
    ? `
      <div class="card">
        <div class="card-title-row" style="margin-bottom:10px">
          <div>
            <h3 class="card-title" style="font-size:15px">Lịch tuần theo giờ thực (<code class="mono">timed_plan_events</code> + <code class="mono">personal_events</code>)</h3>
            <div class="helper-text">Hiển thị khung giờ thực tế, lớp lịch cá nhân và task linh hoạt theo từng ngày.</div>
          </div>
        </div>
        <div class="proto-cal-layout${protoLegendHtml ? "" : " no-legend"}">
          ${calendarHtml}
          ${protoLegendHtml}
        </div>
      </div>
    `
    : "";

  const doneFlexSet = _protoLoadDoneFlexTasks();
  const flexibleHtml = `
    <div class="card">
      <div class="card-title-row" style="margin-bottom:8px">
        <div>
          <h3 class="card-title" style="font-size:15px">Task linh hoạt trong tuần (<code class="mono">flexible_events</code> · ${flexibleEvents.length})</h3>
          <div class="helper-text">Tích hoàn thành trên bất kỳ ngày nào sẽ làm xám toàn bộ task đó.</div>
        </div>
      </div>
      ${flexibleEvents.length
      ? `<div class="planner-flex-grid">
              ${flexibleEvents
        .map((it) => {
          const tMeta = PLANNER_TIER_META[it.tier] || PLANNER_TIER_META.core;
          const trackLbl = PLANNER_TRACK_LABELS[it.display_track] || it.display_track;
          const eidStr = String(it.event_id || "");
          const isDone = doneFlexSet.has(eidStr);
          return `
                    <div class="planner-flex-card ${tMeta.cardClass}${isDone ? " is-task-done" : ""}">
                      <div class="badge-row" style="margin-bottom:5px">
                        <label style="display:inline-flex;align-items:center;gap:5px;cursor:pointer;">
                          <input type="checkbox" class="proto-cal-task-cb" ${isDone ? "checked" : ""}
                            onchange="toggleProtoFlexTaskDone('${escapeHtml(eidStr)}')" />
                          <span class="badge ${tMeta.badgeClass} mono">${escapeHtml(tMeta.label)}</span>
                        </label>
                        <span class="badge badge-muted mono">${escapeHtml(trackLbl)}</span>
                        <span class="badge badge-teal mono">${escapeHtml(it.parent_group_id || "?")} +${fmtOptNum(it.marginal_effective_points, 1)}đ</span>
                      </div>
                      <div class="planner-flex-title" style="font-weight:700;font-size:13.5px">${escapeHtml(it.title)}</div>
                      <div class="rec-meta-line mono" style="margin-top:4px">
                        <span>${escapeHtml(it.event_id)}</span>
                        <span>${fmtShortDateTime(it.start_datetime)} → ${fmtShortDateTime(it.end_datetime)}</span>
                        <span>${escapeHtml(fmtVnd(it.fee_vnd, it.fee_unknown))}</span>
                      </div>
                      ${it.warnings && it.warnings.length
              ? `<div class="badge-row" style="margin-top:5px">${it.warnings
                .map((w) => `<span class="badge badge-orange mono">${escapeHtml(w)}</span>`)
                .join("")}</div>`
              : ""
            }
                    </div>
                  `;
        })
        .join("")}
            </div>`
      : `<div class="helper-text">Không có sự kiện online linh hoạt hoặc chiến dịch ≥ 3 ngày nào được chọn trong tuần này.</div>`
    }
    </div>
  `;

  const subTabsHtml = `
    <div class="card" style="padding:12px 16px">
      <div class="rec-subtabs">
        <div class="status-filter-pills">
          <button type="button" class="filter-pill ${state.plannerSubTab === "core" ? "active" : ""}" data-planner-subtab="core">
            Core Plan (${coreEvents.length})
          </button>
          <button type="button" class="filter-pill ${state.plannerSubTab === "optional" ? "active" : ""}" data-planner-subtab="optional">
            Optional (${optionalEvents.length})
          </button>
          <button type="button" class="filter-pill ${state.plannerSubTab === "personal" ? "active" : ""}" data-planner-subtab="personal">
            Lịch cá nhân (${personalEvents.length})
          </button>
          <button type="button" class="filter-pill ${state.plannerSubTab === "excluded" ? "active" : ""}" data-planner-subtab="excluded">
            Ngoài khung tuần (${excludedEvents.length})
          </button>
          <button type="button" class="filter-pill ${state.plannerSubTab === "dropped" ? "active" : ""}" data-planner-subtab="dropped">
            Bị lọc P5 (${droppedEvents.length})
          </button>
        </div>
        <button type="button" class="btn btn-ghost btn-sm" data-planner-back-scoring="1">← Chỉnh ở Tab 3</button>
      </div>
    </div>
  `;

  let detailHtml = "";
  if (state.plannerSubTab === "core") {
    detailHtml = coreEvents.length
      ? coreEvents.map((it) => renderPlannerEventCard(it, { isOptional: false })).join("")
      : `<div class="card empty-state">Không có sự kiện nào trong Core Plan.</div>`;
  } else if (state.plannerSubTab === "optional") {
    detailHtml = optionalEvents.length
      ? optionalEvents.map((it) => renderPlannerEventCard(it, { isOptional: true })).join("")
      : `<div class="card empty-state">${pr.is_target_feasible
        ? "Không có sự kiện Optional nào vượt ngưỡng hurdle θ = 0.60 (hoặc đã kín lịch / hết ngân sách)."
        : "Nhánh partial_target dừng sau Core Plan nên không gợi ý Optional."
      }</div>`;
  } else if (state.plannerSubTab === "personal") {
    detailHtml = personalEvents.length
      ? personalEvents
        .map(
          (pe) => `
              <div class="dropped-card">
                <div class="card-title-row">
                  <strong>${escapeHtml(pe.title || pe.event_id)}</strong>
                  <div class="badge-row">
                    <span class="badge ${pe.is_exam ? "badge-danger" : pe.busy_status === "free" ? "badge-muted" : "badge-orange"} mono">${escapeHtml(pe.is_exam ? "Thi" : pe.busy_status)}</span>
                    <span class="badge badge-muted mono">${escapeHtml(pe.source)}</span>
                    <span class="badge ${pe.blocks_schedule ? "badge-teal" : "badge-muted"} mono">${pe.blocks_schedule ? "Chặn lịch" : "Không chặn"}</span>
                    ${pe.is_all_day ? `<span class="badge badge-muted mono">All-day</span>` : ""}
                  </div>
                </div>
                <div class="rec-meta-line mono">
                  <span>${escapeHtml(pe.start_datetime)} → ${escapeHtml(pe.end_datetime)}</span>
                  ${pe.location ? `<span>📍 ${escapeHtml(pe.location)}</span>` : ""}
                </div>
              </div>
            `
        )
        .join("")
      : `<div class="card empty-state">Không có sự kiện lịch cá nhân nào trong tuần này.</div>`;
  } else if (state.plannerSubTab === "excluded") {
    detailHtml = excludedEvents.length
      ? excludedEvents
        .map(
          (ex) => `
              <div class="dropped-card">
                <div class="card-title-row">
                  <strong>${escapeHtml(ex.title || ex.event_id)}</strong>
                  <span class="badge badge-muted mono">${escapeHtml(ex.reason_code || "excluded")}</span>
                </div>
                <div class="rec-meta-line mono">
                  <span>ID: ${escapeHtml(ex.event_id)}</span>
                  <span>${escapeHtml(ex.detail || "")}</span>
                </div>
              </div>
            `
        )
        .join("")
      : `<div class="card empty-state">Tất cả sự kiện đạt P5 đều nằm trong khung tuần này.</div>`;
  } else {
    detailHtml = droppedEvents.length
      ? droppedEvents
        .map(
          (d) => `
              <div class="dropped-card">
                <div class="card-title-row">
                  <strong>${escapeHtml(d.title || d.event_id)}</strong>
                  <span class="badge badge-danger mono">${escapeHtml((d.reasons || []).map((r) => r.code).join(", "))}</span>
                </div>
                <div class="rec-meta-line mono">
                  <span>${escapeHtml(d.event_id)}</span>
                  <span>Start: ${fmtShortDateTime(d.start_datetime)}</span>
                  <span>Phí: ${escapeHtml(fmtVnd(d.fee_vnd, d.fee_vnd === null || d.fee_vnd === undefined))}</span>
                </div>
                <ul class="drop-reason-list">
                  ${(d.reasons || []).map((r) => `<li>${escapeHtml(r.message)}</li>`).join("")}
                </ul>
              </div>
            `
        )
        .join("")
      : `<div class="card empty-state">Không có sự kiện nào bị loại ở P5.</div>`;
  }

  pane.innerHTML = errorBannerHtml + kpiCardHtml + gridCardHtml + flexibleHtml + subTabsHtml + detailHtml;
  renderPlannerProfileSummary();
}

async function runRecommendationQuery() {
  const btn = $("#btnRecRun");
  if (btn) btn.disabled = true;
  try {
    const payload = buildRecPayloadFromForm({ includeMmr: false });
    const res = await apiPost("/api/recommendation/run", payload);
    state.recLastResult = res;
    state.mmrNeedsRefresh = true;
    state.plannerNeedsRefresh = true;
    renderRecommendationResults();
  } catch (err) {
    showToast(`Lỗi chạy Scoring: ${err.message}`);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function runMmrQuery() {
  const btn = $("#btnMmrRun");
  if (btn) btn.disabled = true;
  try {
    const payload = buildRecPayloadFromForm({ includeMmr: true });
    const res = await apiPost("/api/recommendation/mmr", payload);
    state.mmrLastResult = res;
    state.recLastResult = res;
    state.mmrNeedsRefresh = false;
    renderMmrResults();
    renderRecommendationResults();
  } catch (err) {
    showToast(`Lỗi chạy MMR: ${err.message}`);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function initRecommendationControls(recBoot) {
  state.recBootstrap = recBoot;

  const stats = recBoot.pool_stats || {};
  const dbBadge = $("#recDbCountBadge");
  if (dbBadge) {
    dbBadge.textContent = `${recBoot.db_path || "drl_database.db"} · ${stats.db_active_events_count ?? 0} sự kiện · ${stats.predicted_count ?? 0} PREDICTED`;
  }
  const embHint = $("#recEmbeddingHint");
  if (embHint && Array.isArray(recBoot.rec_embedding_fields)) {
    embHint.textContent = `Event vector (passage): ${recBoot.rec_embedding_fields.join(" + ")}`;
  }

  // Personas
  $("#recPersonaBar").innerHTML = (recBoot.personas || [])
    .map(
      (p) => `
        <button type="button" class="persona-btn" data-persona-id="${escapeHtml(p.id)}" title="${escapeHtml(p.description || "")}">
          ${escapeHtml(p.label)}
        </button>
      `
    )
    .join("");

  // Interest chips
  $("#recChipsGrid").innerHTML = (recBoot.interest_chips || [])
    .map(
      (c) => `
        <label class="interest-toggle">
          <input type="checkbox" value="${escapeHtml(c.id)}" />
          <span>${escapeHtml(c.label)}</span>
        </label>
      `
    )
    .join("");

  // Reference now quick presets
  $("#recRefNowPresets").innerHTML = (recBoot.reference_now_presets || [])
    .map(
      (p) => `
        <button type="button" class="chip-btn mono" data-ref-now="${escapeHtml(p.value.slice(0, 10))}">
          ${escapeHtml(p.label)}
        </button>
      `
    )
    .join("");

  // Credit presets (+ DB user option when present)
  const dbUserOpt =
    recBoot.db_users && recBoot.db_users.length
      ? `<option value="db_user">Từ bảng users &amp; rubric (drl_database.db)</option>`
      : "";
  $("#recCreditPreset").innerHTML =
    dbUserOpt +
    (recBoot.credit_presets || [])
      .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.label)}</option>`)
      .join("");

  // Schedule presets
  $("#recSchedulePreset").innerHTML = (recBoot.schedule_presets || [])
    .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.label)}</option>`)
    .join("");

  // Weight presets (+ custom)
  const wEntries = Object.entries(recBoot.weight_presets || {});
  $("#recWeightPreset").innerHTML =
    wEntries
      .map(([k, v]) => `<option value="${escapeHtml(k)}">${escapeHtml(v.label || k)}</option>`)
      .join("") + `<option value="custom">Tùy chỉnh tay / DB User (custom)</option>`;

  applyRecPersona(recBoot.default_user_id || "balanced_cs1");
  applyMmrDefaultsToForm(recBoot.mmr_defaults);
  applyPlannerDefaultsToForm(recBoot.planner_defaults);
  renderPlannerProfileSummary();
}

/* =========================================================================
   TAB 5: BENCHMARK 3x3 DASHBOARD (READ-ONLY)
   ========================================================================= */

function fmtPct(val, digits = 2) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
  return `${(Number(val) * 100).toFixed(digits)}%`;
}

function benchStatusBadgeClass(st) {
  if (st === "VALID_ISOLATED_BENCHMARK" || st === "PASS") return "badge-teal";
  if (st === "NEEDS_REVIEW") return "badge-orange";
  if (st === "CRITICAL_INTEGRITY_FAILURE" || st === "INVALID_BENCHMARK" || st === "FAIL") return "badge-danger";
  return "badge-muted";
}

async function loadBenchmarkTab(runId = null) {
  const pane = $("#benchContentPane");
  if (pane && !state.benchmarkDetail) {
    pane.innerHTML = `<div class="card empty-state">Đang tải dữ liệu Benchmark 3×3...</div>`;
  }
  try {
    const url = runId ? `/api/benchmark/run?run_id=${encodeURIComponent(runId)}` : "/api/benchmark/run";
    const data = await apiGet(url);
    state.benchmarkRuns = data.available_runs || [];
    state.benchmarkSelectedRunId = data.run_id || null;
    state.benchmarkDetail = data;

    const sel = $("#benchRunSelect");
    if (sel) {
      if (!state.benchmarkRuns.length) {
        sel.innerHTML = `<option value="">Chưa có benchmark run nào</option>`;
      } else {
        sel.innerHTML = state.benchmarkRuns
          .map(
            (r) =>
              `<option value="${escapeHtml(r.run_id)}" ${r.run_id === state.benchmarkSelectedRunId ? "selected" : ""}>${escapeHtml(r.run_id)} · ${escapeHtml(r.selected_config_id || "?")} · ${escapeHtml(r.final_status || "?")}</option>`
          )
          .join("");
      }
    }
    renderBenchmarkTab();
  } catch (err) {
    if (pane) {
      pane.innerHTML = `<div class="card empty-state">Không tải được dữ liệu Benchmark 3×3: ${escapeHtml(err.message)}</div>`;
    }
  }
}

function renderConfusionMatrixHtml(cm, title) {
  if (!cm || !cm.rows || !cm.rows.length) {
    return `<p class="helper-text">Chưa có ma trận nhầm lẫn cho mục này.</p>`;
  }
  return `
    <div style="margin-top:12px">
      <h3 class="card-subtitle">${escapeHtml(title)}</h3>
      <div class="cm-wrap">
        <table class="cm-table">
          <thead>
            <tr>
              <th>Gold \\ Pred</th>
              ${cm.cols.map((c) => `<th>${escapeHtml(c === "__ABSTAIN__" ? "ABSTAIN" : c)}</th>`).join("")}
            </tr>
          </thead>
          <tbody>
            ${cm.rows
      .map((rLabel, ri) => {
        const rowVals = cm.values[ri] || [];
        return `
                  <tr>
                    <th>${escapeHtml(rLabel)}</th>
                    ${cm.cols
            .map((cLabel, ci) => {
              const v = Number(rowVals[ci] ?? 0);
              let cls = "";
              if (v > 0) {
                if (cLabel === rLabel) cls = "cm-diag";
                else if (cLabel === "__ABSTAIN__") cls = "cm-abstain";
                else cls = "cm-offdiag";
              }
              return `<td class="${cls}">${v || ""}</td>`;
            })
            .join("")}
                  </tr>
                `;
      })
      .join("")}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

function renderBenchmarkTab() {
  const pane = $("#benchContentPane");
  const badgesEl = $("#benchStatusBadges");
  const d = state.benchmarkDetail;
  if (!pane) return;

  if (!d || d.empty) {
    if (badgesEl) badgesEl.innerHTML = "";
    pane.innerHTML = `<div class="card empty-state">Chưa tìm thấy run nào trong <code>outputs/benchmark_3x3_v2/runs/</code>.</div>`;
    return;
  }

  const selCfg = d.selected_configuration || {};
  const integrity = d.integrity_after || {};
  const splitLock = d.split_lock || {};
  const manifest = d.run_manifest || {};
  const testLog = d.locked_test_access || {};
  const devList = d.dev_metrics || [];
  const testRow = d.test_metrics || {};
  const selId = selCfg.config_id || testRow.config_id || "E11";
  const devSelRow = devList.find((r) => r.config_id === selId) || devList[0] || {};
  const pCounts = splitLock.partition_counts || {};
  const famCounts = splitLock.partition_family_counts || {};

  if (badgesEl) {
    badgesEl.innerHTML = `
      <span class="badge ${benchStatusBadgeClass(d.final_status)} mono">Final: ${escapeHtml(d.final_status)}</span>
      <span class="badge ${benchStatusBadgeClass(integrity.status)} mono">Integrity: ${escapeHtml(integrity.status || "?")} (${integrity.matched_files ?? "?"}/${integrity.total_checked_files ?? "?"})</span>
      <span class="badge ${d.leakage_passed ? "badge-teal" : "badge-danger"} mono">Leakage: ${d.leakage_passed ? "PASS" : "FAIL"}</span>
      <span class="badge badge-teal mono">Selected (Dev-only): ${escapeHtml(selId)} (${escapeHtml(selCfg.sample_variant || "V1")}/${escapeHtml(selCfg.rubric_variant || "V1")})</span>
      <span class="badge badge-muted mono">Locked Test: ${escapeHtml(testLog.status || "NOT_RUN")}</span>
    `;
  }

  // Transparent warning banners
  const alerts = [];
  if (integrity.status && integrity.status !== "PASS") {
    const misNames = (integrity.mismatches || []).map((m) => `${m.path} (${m.reason})`).join(", ");
    const gitNames = (integrity.unexpected_git_changes || []).join(", ");
    alerts.push(`
      <div class="bench-alert bench-alert-danger">
        <strong>CRITICAL_INTEGRITY_FAILURE (${integrity.matched_files}/${integrity.total_checked_files} tệp khớp baseline):</strong>
        ${misNames ? `Tệp sai khác: <code class="mono">${escapeHtml(misNames)}</code>.` : ""}
        ${gitNames ? `<div class="mono" style="font-size:11.5px;margin-top:4px">Git deltas: ${escapeHtml(gitNames)}</div>` : ""}
      </div>
    `);
  }
  if (d.all_variants_identical) {
    alerts.push(`
      <div class="bench-alert bench-alert-warn">
        <strong>Lưu ý dữ liệu hiện tại (V1 == V2 == V3):</strong> Bộ mẫu <code>activities_sample.csv</code> hiện chỉ có trường tiêu đề (<code>description = 0%</code>, <code>format = 0%</code>), nên cả 9 cấu hình Dev (<code>E11..E33</code>) cho kết quả giống hệt nhau. Quy tắc parsimony trên Dev đã chọn <code>${escapeHtml(selId)}</code>. Khung đánh giá sẽ tự tách biệt V1/V2/V3 khi cung cấp CSV có mô tả và hình thức.
      </div>
    `);
  }

  // Split + KPI strip
  const summaryHtml = `
    <div class="card">
      <div class="card-title-row">
        <h2 class="card-title">Tổng quan Split &amp; Hiệu năng (${escapeHtml(selId)} · Locked Test vs Dev)</h2>
        <span class="mono text-muted" style="font-size:12px">
          Seed=${escapeHtml(splitLock.random_seed ?? 42)} · Cohort=${escapeHtml(splitLock.total_primary_records ?? 0)} (+${escapeHtml(d.cohort_excluded_count ?? 0)} loại) · Families=${escapeHtml(splitLock.total_event_families ?? 0)}
        </span>
      </div>
      <div class="badge-row" style="margin-top:8px">
        <span class="badge badge-teal mono">Train: ${escapeHtml(pCounts.train ?? 0)} rec / ${escapeHtml(famCounts.train ?? 0)} fam</span>
        <span class="badge badge-orange mono">Dev: ${escapeHtml(pCounts.dev ?? 0)} rec / ${escapeHtml(famCounts.dev ?? 0)} fam</span>
        <span class="badge badge-purple mono">Locked Test: ${escapeHtml(pCounts.test ?? 0)} rec / ${escapeHtml(famCounts.test ?? 0)} fam</span>
        <span class="badge badge-muted mono">Model: ${escapeHtml((manifest.model_info || {}).model_name || "e5-small")}</span>
      </div>

      <div class="bench-kpi-grid" style="margin-top:12px">
        <div class="bench-kpi-card">
          <div class="kpi-label">Selective Precision (Test)</div>
          <div class="kpi-val mono text-teal">${fmtPct(testRow.selective_precision)}</div>
          <div class="helper-text mono">Dev: ${fmtPct(devSelRow.selective_precision)} · (${testRow.correct_auto_count ?? 0}/${testRow.predicted_count ?? 0})</div>
        </div>
        <div class="bench-kpi-card">
          <div class="kpi-label">Auto Coverage (Test)</div>
          <div class="kpi-val mono">${fmtPct(testRow.auto_coverage)}</div>
          <div class="helper-text mono">Dev: ${fmtPct(devSelRow.auto_coverage)} · NEEDS_REVIEW: ${fmtPct(testRow.needs_review_rate)}</div>
        </div>
        <div class="bench-kpi-card">
          <div class="kpi-label">Correct / Wrong Auto Rate</div>
          <div class="kpi-val mono">${fmtPct(testRow.correct_auto_rate)} / <span style="color:var(--color-danger)">${fmtPct(testRow.wrong_auto_rate)}</span></div>
          <div class="helper-text mono">Dev: ${fmtPct(devSelRow.correct_auto_rate)} / ${fmtPct(devSelRow.wrong_auto_rate)}</div>
        </div>
        <div class="bench-kpi-card">
          <div class="kpi-label">Macro F1 E2E (gồm abstain)</div>
          <div class="kpi-val mono">${fmtOptNum(testRow.macro_f1_end_to_end, 4)}</div>
          <div class="helper-text mono">Dev: ${fmtOptNum(devSelRow.macro_f1_end_to_end, 4)} · Micro: ${fmtOptNum(testRow.micro_f1_end_to_end, 4)}</div>
        </div>
        <div class="bench-kpi-card">
          <div class="kpi-label">Stage 1 Top-2 Group Recall</div>
          <div class="kpi-val mono text-teal">${fmtPct(testRow.stage1_fused_top2_group_recall)}</div>
          <div class="helper-text mono">Dev: ${fmtPct(devSelRow.stage1_fused_top2_group_recall)} · Top-1: ${fmtPct(testRow.stage1_fused_top1_group_acc)}</div>
        </div>
        <div class="bench-kpi-card">
          <div class="kpi-label">Stage 2 Top-1 Candidate Acc</div>
          <div class="kpi-val mono">${fmtPct(testRow.top1_candidate_accuracy)}</div>
          <div class="helper-text mono">Dev: ${fmtPct(devSelRow.top1_candidate_accuracy)} · Recall@5: ${fmtPct(testRow.stage2_fused_top5_recall)}</div>
        </div>
        <div class="bench-kpi-card">
          <div class="kpi-label">Sample vs Rubric Top-1</div>
          <div class="kpi-val mono">${fmtPct(testRow.stage2_sample_top1_acc)} vs ${fmtPct(testRow.stage2_rubric_top1_acc)}</div>
          <div class="helper-text mono">Branch Disagreement: ${fmtPct(testRow.branch_disagreement_rate)}</div>
        </div>
        <div class="bench-kpi-card">
          <div class="kpi-label">Group Acc (Selective / E2E)</div>
          <div class="kpi-val mono">${fmtPct(testRow.group_accuracy_selective)} / ${fmtPct(testRow.group_accuracy_end_to_end)}</div>
          <div class="helper-text mono">Negative samples: 0 (NO_MATCH=N/A)</div>
        </div>
      </div>

      <div class="bench-subtabs" style="margin-top:14px">
        <div class="status-filter-pills">
          <button type="button" class="filter-pill ${state.benchmarkSubTab === "matrix" ? "active" : ""}" data-bench-subtab="matrix">Ma trận Dev 3×3 &amp; Locked Test</button>
          <button type="button" class="filter-pill ${state.benchmarkSubTab === "criteria" ? "active" : ""}" data-bench-subtab="criteria">Theo Tiêu chí &amp; Confusion Matrix</button>
          <button type="button" class="filter-pill ${state.benchmarkSubTab === "errors" ? "active" : ""}" data-bench-subtab="errors">Phân tích lỗi Test (${(d.error_analysis || {}).total_error_and_abstained ?? 0})</button>
          <button type="button" class="filter-pill ${state.benchmarkSubTab === "audit" ? "active" : ""}" data-bench-subtab="audit">Toàn vẹn &amp; Báo cáo Audit</button>
        </div>
      </div>
    </div>
  `;

  // Sub-tab body
  let bodyHtml = "";

  if (state.benchmarkSubTab === "matrix") {
    const devByPair = {};
    devList.forEach((r) => {
      devByPair[`${r.sample_variant}|${r.rubric_variant}`] = r;
    });
    const variants = ["V1", "V2", "V3"];
    const varLabels = { V1: "V1: Title", V2: "V2: Title+Desc", V3: "V3: Title+Desc+Fmt" };

    bodyHtml = `
      <div class="card">
        <h2 class="card-title">Lưới 3×3 trên tập Dev (136 sự kiện)</h2>
        <p class="helper-text">Hàng = Vector truy vấn Nhánh Sample · Cột = Vector truy vấn Nhánh Rubric. Viền xanh là cấu hình được chọn từ Dev (<code>${escapeHtml(selId)}</code>).</p>
        <div class="cm-wrap">
          <table class="bench-matrix-3x3">
            <thead>
              <tr>
                <th>Sample \\ Rubric</th>
                ${variants.map((rv) => `<th>R-${escapeHtml(varLabels[rv])}</th>`).join("")}
              </tr>
            </thead>
            <tbody>
              ${variants
        .map(
          (sv) => `
                  <tr>
                    <th>S-${escapeHtml(varLabels[sv])}</th>
                    ${variants
              .map((rv) => {
                const cell = devByPair[`${sv}|${rv}`];
                if (!cell) return `<td class="bench-matrix-cell">—</td>`;
                const isSel = cell.config_id === selId;
                return `
                          <td class="bench-matrix-cell ${isSel ? "selected" : ""}">
                            <div class="bench-cell-head">
                              <strong class="mono">${escapeHtml(cell.config_id)}</strong>
                              ${isSel ? `<span class="badge badge-teal mono">SELECTED</span>` : ""}
                            </div>
                            <div class="bench-cell-metrics mono">
                              Sel Prec: <strong>${fmtPct(cell.selective_precision, 1)}</strong><br/>
                              Auto Cov: ${fmtPct(cell.auto_coverage, 1)} (${cell.predicted_count}/${cell.total_records})<br/>
                              Corr / Wrong: ${fmtPct(cell.correct_auto_rate, 1)} / ${fmtPct(cell.wrong_auto_rate, 1)}<br/>
                              Macro F1: ${fmtOptNum(cell.macro_f1_end_to_end, 4)}
                            </div>
                          </td>
                        `;
              })
              .join("")}
                  </tr>
                `
        )
        .join("")}
            </tbody>
          </table>
        </div>

        <h3 class="card-subtitle" style="margin-top:16px">Bảng chi tiết 9 cấu hình Dev</h3>
        <div class="cm-wrap">
          <table class="dual-table">
            <thead>
              <tr>
                <th>Config</th>
                <th>Sample</th>
                <th>Rubric</th>
                <th>PREDICTED</th>
                <th>Selective Prec.</th>
                <th>Auto Coverage</th>
                <th>Correct Auto</th>
                <th>Wrong Auto</th>
                <th>Macro F1 (E2E)</th>
                <th>Stage1 Top-2</th>
                <th>Top-1 Cand Acc</th>
              </tr>
            </thead>
            <tbody>
              ${devList
        .map(
          (r) => `
                  <tr class="${r.config_id === selId ? "selected-row" : ""}">
                    <td class="mono"><strong>${escapeHtml(r.config_id)}</strong></td>
                    <td class="mono">S-${escapeHtml(r.sample_variant)}</td>
                    <td class="mono">R-${escapeHtml(r.rubric_variant)}</td>
                    <td class="mono">${r.predicted_count}/${r.total_records}</td>
                    <td class="mono"><strong>${fmtPct(r.selective_precision)}</strong></td>
                    <td class="mono">${fmtPct(r.auto_coverage)}</td>
                    <td class="mono">${fmtPct(r.correct_auto_rate)}</td>
                    <td class="mono">${fmtPct(r.wrong_auto_rate)}</td>
                    <td class="mono">${fmtOptNum(r.macro_f1_end_to_end, 4)}</td>
                    <td class="mono">${fmtPct(r.stage1_fused_top2_group_recall)}</td>
                    <td class="mono">${fmtPct(r.top1_candidate_accuracy)}</td>
                  </tr>
                `
        )
        .join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;
  } else if (state.benchmarkSubTab === "criteria") {
    const isTestPart = state.benchmarkCriteriaPartition === "test";
    const rows = isTestPart ? d.per_criterion_test || [] : d.per_criterion_dev_selected || [];
    bodyHtml = `
      <div class="card">
        <div class="card-title-row">
          <h2 class="card-title">Hiệu năng theo Tiêu chí (${isTestPart ? "Locked Test" : "Dev"} · ${escapeHtml(selId)})</h2>
          <div class="status-filter-pills">
            <button type="button" class="filter-pill ${isTestPart ? "active" : ""}" data-bench-crit-part="test">Locked Test (${(d.per_criterion_test || []).length})</button>
            <button type="button" class="filter-pill ${!isTestPart ? "active" : ""}" data-bench-crit-part="dev">Dev (${escapeHtml(selId)})</button>
          </div>
        </div>
        <div class="cm-wrap" style="margin-top:10px">
          <table class="dual-table">
            <thead>
              <tr>
                <th>Mã mục</th>
                <th>Support</th>
                <th>Predicted</th>
                <th>Correct Auto</th>
                <th>Wrong Auto</th>
                <th>NEEDS_REVIEW</th>
                <th>Auto Coverage</th>
                <th>Selective Prec.</th>
                <th>E2E F1</th>
                <th>Top-1 Cand Recall</th>
              </tr>
            </thead>
            <tbody>
              ${rows
        .map(
          (r) => `
                  <tr>
                    <td class="mono"><strong>${escapeHtml(r.criterion_ref)}</strong></td>
                    <td class="mono">${r.support ?? 0}</td>
                    <td class="mono">${r.predicted_count ?? 0}</td>
                    <td class="mono text-teal"><strong>${r.correct_auto_count ?? 0}</strong></td>
                    <td class="mono" style="color:${Number(r.wrong_auto_count) > 0 ? "var(--color-danger)" : "inherit"}">${r.wrong_auto_count ?? 0}</td>
                    <td class="mono">${r.needs_review_count ?? 0}</td>
                    <td class="mono">${fmtPct(r.auto_coverage, 1)}</td>
                    <td class="mono">${r.selective_precision !== null && r.selective_precision !== undefined ? fmtPct(r.selective_precision, 1) : "—"}</td>
                    <td class="mono">${fmtOptNum(r.f1_e2e, 4)}</td>
                    <td class="mono">${fmtPct(r.top1_candidate_recall, 1)}</td>
                  </tr>
                `
        )
        .join("")}
            </tbody>
          </table>
        </div>
        ${renderConfusionMatrixHtml(d.confusion_matrix_test_group, `Ma trận nhầm lẫn cấp Nhóm (Locked Test · ${selId})`)}
        ${renderConfusionMatrixHtml(d.confusion_matrix_test_criterion, `Ma trận nhầm lẫn cấp Tiêu chí (Locked Test · ${selId})`)}
      </div>
    `;
  } else if (state.benchmarkSubTab === "errors") {
    const ea = d.error_analysis || {};
    const totalEa = Math.max(1, Number(ea.total_error_and_abstained || 0));
    const catCounts = ea.category_counts || {};
    const stageCounts = ea.failure_stage_counts || {};
    const confs = ea.top_wrong_auto_confusions || [];
    const searchLow = (state.benchmarkErrorSearch || "").trim().toLowerCase();
    const cases = (ea.cases || []).filter((c) => {
      if (state.benchmarkErrorFilter !== "ALL" && c.error_category !== state.benchmarkErrorFilter) return false;
      if (searchLow) {
        const hay = `${c.record_id} ${c.title} ${c.gold_criterion_ref} ${c.predicted_criterion_ref || ""} ${c.top_candidate_criterion_ref || ""}`.toLowerCase();
        if (!hay.includes(searchLow)) return false;
      }
      return true;
    });

    bodyHtml = `
      <div class="card">
        <div class="card-title-row">
          <h2 class="card-title">Phân tích Lỗi &amp; Abstention (Locked Test · ${escapeHtml(selId)})</h2>
          <span class="mono text-muted" style="font-size:12px">Wrong Auto: ${ea.wrong_auto_count ?? 0} · Tổng chưa đúng tự động: ${ea.total_error_and_abstained ?? 0}</span>
        </div>

        <div class="split-layout" style="margin-top:12px;grid-template-columns:repeat(2,minmax(0,1fr))">
          <div>
            <h3 class="card-subtitle">Phân bố Loại lỗi &amp; Nguồn gây lỗi</h3>
            ${Object.entries(catCounts)
        .map(
          ([k, v]) => `
                <div class="bench-bar-row">
                  <span class="mono" style="width:220px">${escapeHtml(k)}</span>
                  <div class="bench-bar-track"><div class="bench-bar-fill" style="width:${((v / totalEa) * 100).toFixed(1)}%"></div></div>
                  <span class="mono" style="width:65px;text-align:right">${v} (${((v / totalEa) * 100).toFixed(1)}%)</span>
                </div>
              `
        )
        .join("")}
            <hr style="border:none;border-top:1px solid #E2E8F0;margin:10px 0"/>
            ${Object.entries(stageCounts)
        .map(
          ([k, v]) => `
                <div class="bench-bar-row">
                  <span class="mono" style="width:220px">${escapeHtml(k)}</span>
                  <div class="bench-bar-track"><div class="bench-bar-fill" style="width:${((v / totalEa) * 100).toFixed(1)}%;background:var(--color-accent)"></div></div>
                  <span class="mono" style="width:65px;text-align:right">${v} (${((v / totalEa) * 100).toFixed(1)}%)</span>
                </div>
              `
        )
        .join("")}
          </div>

          <div>
            <h3 class="card-subtitle">Top cặp nhầm lẫn tự động (Gold → Predicted)</h3>
            ${confs.length
        ? `<table class="dual-table" style="margin-top:8px">
                    <thead><tr><th>Gold</th><th>Predicted</th><th>Số lần</th></tr></thead>
                    <tbody>
                      ${confs.map((p) => `<tr><td class="mono"><strong>${escapeHtml(p.gold)}</strong></td><td class="mono">${escapeHtml(p.predicted)}</td><td class="mono">${p.count}</td></tr>`).join("")}
                    </tbody>
                  </table>`
        : `<p class="helper-text" style="margin-top:8px">Không có dự đoán tự động sai nào.</p>`
      }
          </div>
        </div>

        <div class="events-toolbar-actions" style="margin-top:16px">
          <div class="status-filter-pills">
            <button type="button" class="filter-pill ${state.benchmarkErrorFilter === "ALL" ? "active" : ""}" data-bench-err-filter="ALL">Tất cả (${(ea.cases || []).length})</button>
            <button type="button" class="filter-pill ${state.benchmarkErrorFilter === "WRONG_AUTO_PREDICTION" ? "active" : ""}" data-bench-err-filter="WRONG_AUTO_PREDICTION">WRONG_AUTO (${ea.wrong_auto_count ?? 0})</button>
            <button type="button" class="filter-pill ${state.benchmarkErrorFilter === "ABSTAIN_NEEDS_REVIEW" ? "active" : ""}" data-bench-err-filter="ABSTAIN_NEEDS_REVIEW">NEEDS_REVIEW (${catCounts.ABSTAIN_NEEDS_REVIEW ?? 0})</button>
          </div>
          <input id="benchErrorSearch" type="search" class="input-text search-input" value="${escapeHtml(state.benchmarkErrorSearch)}" placeholder="Tìm theo tên sự kiện, mã mục..." />
        </div>

        <div class="cm-wrap" style="margin-top:10px">
          <table class="dual-table">
            <thead>
              <tr>
                <th>Sự kiện</th>
                <th>Gold</th>
                <th>Status / Pred</th>
                <th>Top-1 (S / R)</th>
                <th>Giai đoạn lỗi &amp; Lý do</th>
              </tr>
            </thead>
            <tbody>
              ${cases
        .slice(0, 80)
        .map(
          (c) => `
                  <tr>
                    <td>
                      <div><strong>${escapeHtml(c.title)}</strong></div>
                      <div class="mono text-muted" style="font-size:11px">${escapeHtml(c.record_id)}</div>
                    </td>
                    <td class="mono"><strong>${escapeHtml(c.gold_criterion_ref)}</strong> (${escapeHtml(c.gold_group_ref)})</td>
                    <td>
                      <span class="badge ${statusBadgeClass(c.status)} mono">${escapeHtml(c.status)}</span>
                      <div class="mono" style="margin-top:3px;font-size:11.5px">
                        ${c.predicted_criterion_ref ? `Pred: <strong>${escapeHtml(c.predicted_criterion_ref)}</strong>` : `Top1: <strong>${escapeHtml(c.top_candidate_criterion_ref || "—")}</strong>`}
                      </div>
                    </td>
                    <td class="mono" style="font-size:11.5px">S: ${escapeHtml(c.stage2_sample_top1 || "—")}<br/>R: ${escapeHtml(c.stage2_rubric_top1 || "—")}</td>
                    <td style="font-size:11.5px">
                      <div class="mono"><strong>${escapeHtml(c.failure_stage)}</strong></div>
                      <div class="text-muted">${(c.review_reasons || []).map((r) => escapeHtml(r)).join("; ")}</div>
                    </td>
                  </tr>
                `
        )
        .join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;
  } else {
    const docs = d.markdown_docs || {};
    const docList = [
      ["benchmark_report.md (Báo cáo tổng hợp)", docs.benchmark_report, true],
      ["configuration_selection.md (Chọn cấu hình trên Dev)", docs.configuration_selection, false],
      ["leakage_audit.md (Kiểm tra rò rỉ chéo phân hoạch)", docs.leakage_audit, false],
      ["split_summary.md (Thống kê chia Train/Dev/Test)", docs.split_summary, false],
      ["query_representation_audit.md (Kiểm tra V1/V2/V3)", docs.query_audit, false],
      ["pipeline_reuse_inventory.md (Kiểm kê tái sử dụng pipeline)", docs.pipeline_reuse_inventory, false],
    ];

    bodyHtml = `
      <div class="card">
        <h2 class="card-title">Toàn vẹn Hệ thống, Provenance &amp; Báo cáo Audit</h2>
        <div class="kpi-strip" style="margin-top:10px">
          <div class="kpi-box">
            <div class="kpi-label">Git Commit / Branch</div>
            <div class="kpi-val mono" style="font-size:12.5px">${escapeHtml((manifest.git_commit || "").slice(0, 12))} (${escapeHtml(manifest.git_branch || "?")})</div>
          </div>
          <div class="kpi-box">
            <div class="kpi-label">Tệp bảo vệ khớp hash</div>
            <div class="kpi-val mono">${escapeHtml(integrity.matched_files ?? "?")} / ${escapeHtml(integrity.total_checked_files ?? "?")}</div>
          </div>
          <div class="kpi-box">
            <div class="kpi-label">Sample CSV SHA-256</div>
            <div class="kpi-val mono" style="font-size:11.5px">${escapeHtml(((manifest.input_hashes || {}).sample_dataset || "").slice(0, 16))}…</div>
          </div>
        </div>
        <div style="margin-top:12px;display:flex;flex-direction:column;gap:10px">
          ${docList
        .filter(([, txt]) => Boolean(txt))
        .map(
          ([title, txt, isOpen]) => `
              <details class="collapsible-box" ${isOpen ? "open" : ""}>
                <summary class="collapsible-summary"><span>${escapeHtml(title)}</span></summary>
                <div class="collapsible-body"><pre class="bench-md-pre">${escapeHtml(txt)}</pre></div>
              </details>
            `
        )
        .join("")}
        </div>
      </div>
    `;
  }

  pane.innerHTML = alerts.join("") + summaryHtml + bodyHtml;
}

/* =========================================================================
   EVENT LISTENERS & INIT
   ========================================================================= */

function setupListeners() {
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const target = btn.dataset.tab;
      switchTab(target);
      if (target === "mmr" && (state.mmrNeedsRefresh || !state.mmrLastResult)) {
        await runMmrQuery();
      } else if (target === "benchmark" && !state.benchmarkDetail) {
        await loadBenchmarkTab();
      } else if (target === "planner") {
        renderPlannerProfileSummary();
        if (state.plannerNeedsRefresh || !state.plannerLastResult) {
          await runPlannerQuery();
        }
      }
    });
  });

  // Clear cached post_id if user edits title, description or format in Tab 1
  ["#clsTitle", "#clsDesc", "#clsFormat"].forEach((sel) => {
    const el = $(sel);
    if (el) {
      el.addEventListener("input", () => {
        $("#clsPostId").value = "";
      });
    }
  });

  $("#classifyForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const useCache = Boolean($("#clsPostId").value);
    await runLiveClassify({ useCachedQuery: useCache });
  });

  document.querySelectorAll(".quick-samples .chip-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const sample = QUICK_SAMPLES[btn.dataset.sample];
      if (!sample) return;
      $("#clsPostId").value = "";
      $("#clsTitle").value = sample.title;
      $("#clsDesc").value = sample.description;
      if ($("#clsFormat")) $("#clsFormat").value = sample.format || "";
      $("#clsOrg").value = sample.organizer;
      $("#clsRole").value = sample.role;
      await runLiveClassify({ useCachedQuery: false });
    });
  });

  $("#btnResetParams").addEventListener("click", () => {
    syncDefaultParams();
    showToast("Đã đặt lại tham số mặc định từ classification_config.yaml");
  });

  $("#batchStatusPills").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-batch-filter]");
    if (!btn) return;
    state.batchStatusFilter = btn.dataset.batchFilter;
    renderBatchBrowser();
  });

  $("#batchSearchInput").addEventListener("input", (e) => {
    state.batchSearchQuery = e.target.value;
    renderBatchBrowser();
  });

  $("#batchEventsList").addEventListener("click", async (e) => {
    const item = e.target.closest("button[data-batch-post-id]");
    if (!item) return;
    await selectBatchEvent(item.dataset.batchPostId);
  });

  $("#batchDetailPane").addEventListener("click", async (e) => {
    const btn = e.target.closest("#btnOpenInClassify");
    if (!btn || !state.selectedBatchEventDetail) return;
    const { event: ev, result } = state.selectedBatchEventDetail;
    $("#clsPostId").value = ev.post_id || "";
    $("#clsTitle").value = ev.title || "";
    $("#clsDesc").value = ev.description || "";
    if ($("#clsFormat")) {
      $("#clsFormat").value = Array.isArray(ev.format) ? ev.format.join(", ") : ev.format || "";
    }
    $("#clsOrg").value = ev.organizer || "";
    $("#clsRole").value = "participant";
    syncDefaultParams();
    switchTab("classify");
    $("#classifyResultPane").innerHTML = renderClassificationResult(result);
    showToast(`Đã chuyển ${ev.post_id} sang form thử nghiệm`);
  });

  $("#btnRerunPipeline").addEventListener("click", async () => {
    const btn = $("#btnRerunPipeline");
    btn.disabled = true;
    btn.textContent = "Đang chạy DB...";
    try {
      const res = await apiPost("/api/dual-branch/run", {
        sample_branch: $("#batchSampleVec") ? $("#batchSampleVec").value : undefined,
        rubric_branch: $("#batchRubricVec") ? $("#batchRubricVec").value : undefined,
      });
      state.dualBranchSummary = res.dual_branch_events.summary;
      state.dualBranchEvents = res.dual_branch_events.events;
      renderBatchBrowser();
      if (state.selectedBatchPostId) {
        await selectBatchEvent(state.selectedBatchPostId);
      }
      const recBoot = await apiGet("/api/recommendation/bootstrap");
      state.recBootstrap = recBoot;
      const stats = recBoot.pool_stats || {};
      if ($("#recDbCountBadge")) {
        $("#recDbCountBadge").textContent = `${recBoot.db_path || "drl_database.db"} · ${stats.db_active_events_count ?? 0} sự kiện · ${stats.predicted_count ?? 0} PREDICTED`;
      }
      await runRecommendationQuery();
      showToast(
        `DB Pipeline hoàn tất: ${res.status_counts.PREDICTED} PREDICTED, ${res.status_counts.NEEDS_REVIEW} NEEDS_REVIEW`
      );
    } catch (err) {
      showToast(`Lỗi chạy pipeline: ${err.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = "Chạy lại Pipeline (DB)";
    }
  });

  // --- Tab 3: Scoring (P5-P6) Listeners ---
  $("#recPersonaBar").addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-persona-id]");
    if (!btn) return;
    applyRecPersona(btn.dataset.personaId);
    await runRecommendationQuery();
  });

  $("#recChipsGrid").addEventListener("change", (e) => {
    const inp = e.target.closest("input[type='checkbox']");
    if (!inp) return;
    inp.closest(".interest-toggle").classList.toggle("checked", inp.checked);
  });

  $("#recRefNowPresets").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-ref-now]");
    if (!btn) return;
    $("#recRefNow").value = btn.dataset.refNow;
  });

  $("#recCreditPreset").addEventListener("change", (e) => {
    if (e.target.value === "db_user") {
      applyRecPersona(state.recBootstrap?.default_user_id || state.recActivePersonaId);
    } else {
      applyCreditPresetToForm(e.target.value);
    }
  });

  ["#recPtsC1", "#recPtsC2", "#recPtsC3", "#recPtsC4", "#recPtsC5", "#recTargetTotal"].forEach(
    (sel) => {
      $(sel).addEventListener("input", updateRecCurrentTotalBadge);
    }
  );

  $("#recSchedulePreset").addEventListener("change", (e) => {
    applySchedulePresetToForm(e.target.value);
  });

  $("#btnRecAddSlot").addEventListener("click", () => {
    const dow = Number($("#recNewSlotDay").value || 0);
    const s = Number($("#recNewSlotStart").value || 13);
    const e = Number($("#recNewSlotEnd").value || 17);
    if (e <= s) {
      showToast("Giờ kết thúc phải lớn hơn giờ bắt đầu.");
      return;
    }
    state.recWeeklySlots.push({
      day_of_week: dow,
      start_hour: s,
      end_hour: e,
      label: "Lịch bận tùy chỉnh",
      location: $("#recHomeCampus").value,
      is_exam: false,
    });
    renderRecSlotsList();
  });

  $("#recSlotsList").addEventListener("click", (e) => {
    const rmSlot = e.target.closest("button[data-remove-slot]");
    if (rmSlot) {
      state.recWeeklySlots.splice(Number(rmSlot.dataset.removeSlot), 1);
      renderRecSlotsList();
      return;
    }
    const rmBusy = e.target.closest("button[data-remove-busy]");
    if (rmBusy) {
      state.recBusyIntervals.splice(Number(rmBusy.dataset.removeBusy), 1);
      renderRecSlotsList();
    }
  });

  $("#recWeightPreset").addEventListener("change", (e) => {
    if (e.target.value !== "custom") {
      applyWeightPresetToForm(e.target.value);
    } else {
      $("#recWeightSummaryBadge").textContent = "custom";
    }
  });

  ["#recW1", "#recW2", "#recW3", "#recW4"].forEach((sel) => {
    $(sel).addEventListener("input", () => {
      $("#recWeightPreset").value = "custom";
      $("#recWeightSummaryBadge").textContent = "custom";
    });
  });

  ["#recMmrTopN", "#recMmrLambda", "#recMmrAlpha"].forEach((sel) => {
    const el = $(sel);
    if (el) {
      el.addEventListener("input", updateRecMmrSummaryBadge);
      el.addEventListener("change", updateRecMmrSummaryBadge);
    }
  });

  $("#recForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await runRecommendationQuery();
  });

  $("#btnRecReset").addEventListener("click", async () => {
    applyRecPersona((state.recBootstrap && state.recBootstrap.default_user_id) || "balanced_cs1");
    await runRecommendationQuery();
    showToast("Đã đặt lại cấu hình theo User DB mặc định");
  });

  // --- Tab 4: Dedicated MMR Selector (P7) Listeners ---
  if ($("#mmrForm")) {
    $("#mmrForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      await runMmrQuery();
    });
  }

  if ($("#btnMmrReset")) {
    $("#btnMmrReset").addEventListener("click", async () => {
      applyMmrDefaultsToForm();
      await runMmrQuery();
      showToast("Đã đặt lại tham số MMR mặc định");
    });
  }

  if ($("#btnBackToScoring")) {
    $("#btnBackToScoring").addEventListener("click", () => {
      switchTab("recommend");
    });
  }

  $("#recUserActionState").addEventListener("click", async (e) => {
    if (!e.target.closest("#btnRecClearActions")) return;
    state.recParticipatedIds = [];
    state.recHiddenIds = [];
    renderRecUserActionState();
    await runRecommendationQuery();
  });

  $("#recResultPane").addEventListener("click", async (e) => {
    if (e.target.closest("button[data-open-mmr]")) {
      switchTab("mmr");
      await runMmrQuery();
      return;
    }
    if (e.target.closest("button[data-open-planner]")) {
      switchTab("planner");
      renderPlannerProfileSummary();
      await runPlannerQuery();
      return;
    }
    const subBtn = e.target.closest("button[data-rec-subtab]");
    if (subBtn) {
      state.recSubTab = subBtn.dataset.recSubtab;
      renderRecommendationResults();
      return;
    }
    const dropFilterBtn = e.target.closest("button[data-drop-filter]");
    if (dropFilterBtn) {
      state.recDropReasonFilter = dropFilterBtn.dataset.dropFilter;
      renderRecommendationResults();
      return;
    }
    const joinBtn = e.target.closest("button[data-rec-join]");
    if (joinBtn) {
      const eid = joinBtn.dataset.recJoin;
      if (!state.recParticipatedIds.includes(eid)) state.recParticipatedIds.push(eid);
      renderRecUserActionState();
      await runRecommendationQuery();
      showToast(`Đã đánh dấu tham gia ${eid} → kiểm tra tại tab Bị lọc cứng P5`);
      return;
    }
    const hideBtn = e.target.closest("button[data-rec-hide]");
    if (hideBtn) {
      const eid = hideBtn.dataset.recHide;
      if (!state.recHiddenIds.includes(eid)) state.recHiddenIds.push(eid);
      renderRecUserActionState();
      await runRecommendationQuery();
      showToast(`Đã ẩn ${eid} → P5 xử lý (sự kiện bắt buộc vẫn được giữ lại)`);
    }
  });

  if ($("#mmrResultPane")) {
    $("#mmrResultPane").addEventListener("click", async (e) => {
      if (e.target.closest("button[data-back-scoring]")) {
        switchTab("recommend");
        return;
      }
      const subBtn = e.target.closest("button[data-mmr-subtab]");
      if (subBtn) {
        state.mmrSubTab = subBtn.dataset.mmrSubtab;
        renderMmrResults();
        return;
      }
      if (e.target.closest("button[data-reset-profile]")) {
        const userId = getCurrentRecUserId();
        try {
          await apiPost("/api/recommendation/profile/reset", { user_id: userId });
          state.recHiddenIds = [];
          renderRecUserActionState();
          await runMmrQuery();
          showToast("Đã đưa mức ưu tiên về lựa chọn ban đầu");
        } catch (err) {
          showToast(`Lỗi đặt lại ưu tiên: ${err.message}`);
        }
        return;
      }
      const actionBtn = e.target.closest("button[data-rec-action]");
      if (actionBtn) {
        const eid = actionBtn.dataset.eventId;
        const action = actionBtn.dataset.recAction;
        const dismissReason = actionBtn.dataset.dismissReason || null;
        const menu = actionBtn.closest("details.dismiss-menu");
        if (menu) menu.open = false;

        const mmrRes = state.mmrLastResult || {};
        const pool = [...(mmrRes.selected_events || []), ...(mmrRes.ranked_events || [])];
        const ev = pool.find((item) => String(item.event_id) === String(eid));
        const userId = getCurrentRecUserId();

        try {
          const bRes = await apiPost("/api/recommendation/behavior", {
            user_id: userId,
            event_id: eid,
            action,
            dismiss_reason: action === "dismiss" ? dismissReason : null,
            score_components: ev ? ev.components : null,
            event_title: ev ? ev.title : null,
          });
          await runMmrQuery();
          if (action === "save") {
            showToast(
              bRes.weights_changed
                ? `Đã lưu ${eid} · Đã cập nhật trọng số ưu tiên`
                : `Đã lưu ${eid}`
            );
          } else if (action === "joined") {
            showToast(
              bRes.weights_changed
                ? `Đã đánh dấu tham gia ${eid} · Đã cập nhật trọng số & loại khỏi MMR`
                : `Đã đánh dấu tham gia ${eid} → đã loại khỏi MMR`
            );
          } else {
            const reasonObj = DISMISS_REASON_OPTIONS.find((x) => x.code === (dismissReason || ""));
            const reasonTxt = reasonObj ? reasonObj.label : "Không nêu lý do";
            showToast(
              bRes.weights_changed
                ? `Đã ẩn ${eid} (${reasonTxt}) · Trọng số ưu tiên đã cập nhật`
                : `Đã ẩn ${eid} (${reasonTxt}) → đã cập nhật MMR`
            );
          }
        } catch (err) {
          showToast(`Lỗi ghi nhận hành vi: ${err.message}`);
        }
        return;
      }
      const joinBtn = e.target.closest("button[data-rec-join]");
      if (joinBtn) {
        const eid = joinBtn.dataset.recJoin;
        if (!state.recParticipatedIds.includes(eid)) state.recParticipatedIds.push(eid);
        renderRecUserActionState();
        await runMmrQuery();
        showToast(`Đã đánh dấu tham gia ${eid} → đã loại khỏi ứng viên MMR`);
        return;
      }
      const hideBtn = e.target.closest("button[data-rec-hide]");
      if (hideBtn) {
        const eid = hideBtn.dataset.recHide;
        if (!state.recHiddenIds.includes(eid)) state.recHiddenIds.push(eid);
        renderRecUserActionState();
        await runMmrQuery();
        showToast(`Đã ẩn ${eid} → đã cập nhật danh sách MMR`);
      }
    });
  }

  // --- Tab 5: Benchmark 3x3 Listeners ---
  if ($("#benchRunSelect")) {
    $("#benchRunSelect").addEventListener("change", async (e) => {
      await loadBenchmarkTab(e.target.value);
    });
  }
  if ($("#btnBenchRefresh")) {
    $("#btnBenchRefresh").addEventListener("click", async () => {
      await loadBenchmarkTab(state.benchmarkSelectedRunId);
      showToast("Đã tải lại kết quả Benchmark 3×3");
    });
  }
  if ($("#benchContentPane")) {
    $("#benchContentPane").addEventListener("click", (e) => {
      const subBtn = e.target.closest("button[data-bench-subtab]");
      if (subBtn) {
        state.benchmarkSubTab = subBtn.dataset.benchSubtab;
        renderBenchmarkTab();
        return;
      }
      const partBtn = e.target.closest("button[data-bench-crit-part]");
      if (partBtn) {
        state.benchmarkCriteriaPartition = partBtn.dataset.benchCritPart;
        renderBenchmarkTab();
        return;
      }
      const errBtn = e.target.closest("button[data-bench-err-filter]");
      if (errBtn) {
        state.benchmarkErrorFilter = errBtn.dataset.benchErrFilter;
        renderBenchmarkTab();
      }
    });
    $("#benchContentPane").addEventListener("input", (e) => {
      if (e.target && e.target.id === "benchErrorSearch") {
        state.benchmarkErrorSearch = e.target.value;
        const pos = e.target.selectionStart;
        renderBenchmarkTab();
        const freshInput = $("#benchErrorSearch");
        if (freshInput) {
          freshInput.focus();
          if (pos !== null) freshInput.setSelectionRange(pos, pos);
        }
      }
    });
  }

  // --- Tab 5: Weekly Schedule Planner (P7) Listeners ---
  ["#plannerMode", "#plannerMaxK", "#plannerMaxOptK", "#plannerSolverBackend"].forEach((sel) => {
    const el = $(sel);
    if (el) {
      el.addEventListener("input", updatePlannerSummaryBadge);
      el.addEventListener("change", updatePlannerSummaryBadge);
    }
  });

  if ($("#plannerWeekPresets")) {
    $("#plannerWeekPresets").addEventListener("click", async (e) => {
      const btn = e.target.closest("button[data-week-start]");
      if (!btn) return;
      if ($("#plannerWeekStart")) {
        $("#plannerWeekStart").value = btn.dataset.weekStart || "";
      }
      await runPlannerQuery();
    });
  }

  if ($("#plannerForm")) {
    $("#plannerForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      await runPlannerQuery();
    });
  }

  if ($("#btnPlannerReset")) {
    $("#btnPlannerReset").addEventListener("click", async () => {
      applyPlannerDefaultsToForm();
      await runPlannerQuery();
      showToast("Đã đặt lại tham số Planner mặc định");
    });
  }

  if ($("#btnPlannerBackToScoring")) {
    $("#btnPlannerBackToScoring").addEventListener("click", () => {
      switchTab("recommend");
    });
  }

  if ($("#plannerResultPane")) {
    $("#plannerResultPane").addEventListener("click", (e) => {
      if (e.target.closest("button[data-planner-back-scoring]")) {
        switchTab("recommend");
        return;
      }
      const subBtn = e.target.closest("button[data-planner-subtab]");
      if (subBtn) {
        state.plannerSubTab = subBtn.dataset.plannerSubtab;
        renderPlannerResults();
      }
    });
  }
}

async function init() {
  setupListeners();
  const [data, recBoot] = await Promise.all([
    apiGet("/api/bootstrap"),
    apiGet("/api/recommendation/bootstrap"),
  ]);
  state.bootstrap = data;
  state.dualBranchSummary = data.dual_branch_summary || null;
  state.dualBranchEvents = (data.dual_branch_events && data.dual_branch_events.events) || [];

  const st = data.embedder_status;
  if (st) {
    $("#modelStatusPill").textContent = `${st.active_model} · ${st.dimension}d`;
  }
  const rPill = $("#rubricStatusPill");
  if (rPill && state.dualBranchSummary) {
    const sm = state.dualBranchSummary;
    rPill.textContent = `Rubric: ${sm.rubric_version || "v1"} (${sm.rubric_total_prototypes ?? "?"} protos)`;
    rPill.title = sm.rubric_source || "";
  }

  syncDefaultParams();
  renderBatchBrowser();
  initRecommendationControls(recBoot);

  await runLiveClassify({ useCachedQuery: false });
  if (state.dualBranchEvents.length) {
    await selectBatchEvent(state.dualBranchEvents[0].post_id);
  }
  await runRecommendationQuery();
}

init().catch((err) => {
  console.error(err);
  $("#classifyResultPane").innerHTML = `<div class="card empty-state">Không kết nối được backend: ${escapeHtml(err.message)}</div>`;
});
