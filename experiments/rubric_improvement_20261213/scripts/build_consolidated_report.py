import re
from pathlib import Path

EXP = Path(r"c:\Users\Dell\Desktop\HOCTAP\HCMUS\CT\VA DRL\No-Le-DRL\experiments\rubric_improvement_20261213")
OUT = EXP / "CONSOLIDATED_REPORT.md"

SECTIONS = [
    ("phan-1-tom-tat-nghien-cuu", "Phần 1. Tóm tắt Nghiên cứu Tổng quan (Final Research Summary)", "final_research_summary.md"),
    ("phan-2-kiem-toan-du-lieu", "Phần 2. Kiểm toán Nguồn Dữ liệu & Kiến trúc Hiện tại (Data Inventory)", "data_inventory.md"),
    ("phan-3-kiem-toan-chong-ro-ri", "Phần 3. Kiểm toán Chia tập & Chống Rò rỉ Dữ liệu (Leakage Audit)", "leakage_audit.md"),
    ("phan-4-bao-cao-cai-tien-rubric", "Phần 4. Báo cáo Cải tiến Rubric v2 -> v3.1 (Rubric Improvement Report)", "rubric_improvement_report.md"),
    ("phan-5-nhat-ky-thay-doi", "Phần 5. Nhật ký Thay đổi Chi tiết CHG-01..CHG-08 (Rubric Change Log)", "rubric_change_log.md"),
    ("phan-6-kiem-dinh-va-dong-bang", "Phần 6. Báo cáo Kiểm định Cấu trúc, Nguồn gốc & Đóng băng (Rubric Validation)", "rubric_validation_report.md"),
    ("phan-7-so-sanh-mo-hinh", "Phần 7. Báo cáo So sánh Mô hình flat-kNN, 2-branch-kNN & Ma trận 3x3 (Model Comparison)", "model_comparison_report.md"),
    ("phan-8-danh-gia-chat-luong-rubric", "Phần 8. Đánh giá Chất lượng Rubric & Scorecard 0–4 (Rubric Quality Assessment)", "rubric_quality_assessment.md"),
    ("phan-9-quyet-dinh-nghiem-thu", "Phần 9. Quyết định Nghiệm thu Cuối cùng (Final Rubric Acceptance Decision)", "rubric_acceptance_decision.md"),
]

def demote_headings(md_text: str) -> str:
    """Shift Markdown headings down by 2 levels (# -> ###) while ignoring code blocks."""
    out_lines = []
    in_code = False
    for line in md_text.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            out_lines.append(line)
            continue
        if not in_code:
            m = re.match(r"^(#{1,4})(\s+.*)$", line)
            if m:
                new_level = min(6, len(m.group(1)) + 2)
                line = "#" * new_level + m.group(2)
        out_lines.append(line)
    return "\n".join(out_lines).strip()

header = """# BÁO CÁO TỔNG HỢP: CẢI TIẾN RUBRIC, ĐÁNH GIÁ CHẤT LƯỢNG VÀ THỰC NGHIỆM MÔ HÌNH CHỐNG RÒ RỈ (HCMUS ĐRL)

- **Mã thí nghiệm:** `rubric_improvement_20261213`
- **Ngày tổng hợp:** `2026-12-13`
- **Phiên bản Rubric đóng băng:** `khtn-drl-rubric-v3.1-improved-leakage-safe` (`125` anchor train-only có truy vết nguồn gốc)
- **Git Commit gốc:** `3c8335c84fe9c0652538b3d1312bad4062bcf37c` | **Random Seed:** `42`
- **Quyết định nghiệm thu cuối cùng:** **`D. Insufficient evidence — Chưa đủ bằng chứng để kết luận`**

---

## Tóm tắt Điều hành & Đề xuất Phương án

### 1. Kết luận cốt lõi (tách bạch Chất lượng Rubric vs. Hiệu quả Mô hình)
- **Chất lượng bản thân Rubric (`v3.1` vs `rubric_v2`):** Cải thiện rõ rệt về mặt ngữ nghĩa, ranh giới tiêu chí và khả năng khớp độc lập (`B3` Rubric-only tăng trên cả 4 tập đánh giá: `+24.71 pp` trên C1 Dev `11.76% -> 36.47%`; `+26.32 pp` trên C1 Locked Test `0.00% -> 26.32%`; `+12.06 pp` trên C2 Dev `16.35% -> 28.42%`; `+13.43 pp` trên C2 Holdout `14.18% -> 27.61%`).
- **Hiệu quả khi ghép vào `2-branch-kNN`:** Kết hợp `v3.1` với chính sách `zero_fill` cải thiện mạnh trên Dev CV và C2 Holdout (`+9.12` đến `+15.29 pp` so với `B0`, xóa sổ `63–76` lỗi dương tính giả `3.9/3.10` về `0`). Tuy nhiên, trên **Locked Test thực tế độc lập (`N = 19`)**, `E13_B1_HierZF_V3` (`52.63%`, Top-3 `84.21%`, selective precision `100% [4/4]`) và `E13_B4_FlatZF_V3_a65` (`42.11%`, `ECE = 0.3073`) **chưa vượt được** `E13_A0_flat_knn_V1` (`57.89%`) và `E13_B0_Hier_V2` (`57.89%`).
- **Thang điểm chất lượng (0–4):** Policy fidelity **`2/4`** *(Hard Gate chưa hoàn tất do `QĐ 1028/2020` hết hạn & `Q-001..Q-017` chờ CTSV)* | Semantic clarity **`3/4`** | Coverage **`2/4`** | Anchor reliability **`3/4`** *(Hard Gate đạt)* | Empirical validity **`2/4`**.

### 2. Đề xuất phương án phù hợp
1. **Ngắn hạn (an toàn ngay cho MVP):**
   - Không triển khai ghép phẳng `min_max` (`B4_FlatZF`) và không chốt nhãn tự động 100%.
   - Nếu giữ `2-branch-kNN (Hierarchical)`: bật ngay **`zero_fill`** thay `reweight_available_branch`, dùng cấu hình bất đối xứng **`E13`** (Sample dùng `title V1`, Rubric dùng `V3_san`), và chỉ `PREDICTED` khi hai nhánh đồng thuận (`85–100%` precision), còn lại đẩy sang `NEEDS_REVIEW`.
   - Nếu ưu tiên Top-1 đơn giản nhất hiện tại: giữ **`flat-kNN (A0)` dùng `V1 title`** làm dự đoán chính và dùng Rubric `v3.1` để gợi ý Top-3 / cảnh báo mâu thuẫn.
2. **Vòng phát triển tiếp theo (để đạt mức chấp nhận `A` hoặc `B`):**
   - Bổ sung quy chế ĐRL hiện hành thay `QĐ 1028/2020` và xin CTSV chốt `Q-001..Q-017` + tình trạng `3.6/3.11/6.4`.
   - Thu thập thêm `>= 100` bài đăng đầy đủ mô tả có kiểm chứng chéo (`>= 2` người duyệt) cho các tiêu chí thưa để Locked Test đạt `>= 5` family/tiêu chí.
   - Xây dựng chỉ mục Sample đa góc nhìn (`V1 + V3_san`) và thay chuẩn hóa `min_max` phẳng bằng chuẩn hóa có hiệu chỉnh xác suất (temperature/softmax scaling hoặc gating theo độ tin cậy nhánh Sample).

---

## Mục lục Báo cáo Chi tiết

"""

toc_lines = []
for anchor, title, fname in SECTIONS:
    toc_lines.append(f"- [{title}](#{anchor}) *(nguồn: `{fname}`)*")

parts = [header + "\n".join(toc_lines) + "\n\n---\n"]

for anchor, title, fname in SECTIONS:
    src_path = EXP / fname
    text = src_path.read_text(encoding="utf-8")
    body = demote_headings(text)
    parts.append(f'<a id="{anchor}"></a>\n\n## {title}\n\n> *Tài liệu nguồn: `{fname}`*\n\n{body}\n\n---\n')

final_md = "\n".join(parts)
OUT.write_text(final_md, encoding="utf-8")
print(f"Wrote {OUT} ({OUT.stat().st_size} bytes, {len(final_md.splitlines())} lines)")
