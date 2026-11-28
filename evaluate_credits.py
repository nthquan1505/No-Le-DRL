import collections
import contextlib
import io
import json
from pathlib import Path

from credits import (
    CreditCalculationModule,
    CreditCalculatorProtocolAdapter,
    DRL_KHTN_RULES,
    EventNormalized,
    LedgerEntry,
    UserLedger,
)

BASE_DIR = Path(__file__).resolve().parent
BENCHMARK_FILE = BASE_DIR / "benchmark_credits.json"
SCRAPE_FILE = BASE_DIR / "scrape_1311.json"
REPORT_FILE = BASE_DIR / "eval_report.json"


def run_evaluation():
    benchmark = json.loads(BENCHMARK_FILE.read_text(encoding="utf-8"))
    engine = CreditCalculationModule(DRL_KHTN_RULES)
    adapter = CreditCalculatorProtocolAdapter(DRL_KHTN_RULES)

    # 1. Đánh giá Single Event + Role + Level Mapping
    ev_results = []
    ev_abs_errors = []
    ev_passed = 0
    for tc in benchmark["single_event_cases"]:
        inp = tc["input"]
        actual = engine.calculate_event_credit(
            inp["event"],
            role=inp.get("role"),
            level=inp.get("level"),
            explicit_points=inp.get("explicit_points"),
        )
        exp = tc["expected"]
        passed = (
            actual["category_id"] == exp["category_id"]
            and actual["sub_code"] == exp["sub_code"]
            and actual["points"] == exp["points"]
            and actual["is_credit_eligible"] == exp["is_credit_eligible"]
        )
        if passed:
            ev_passed += 1
        ev_abs_errors.append(abs(actual["points"] - exp["points"]))
        ev_results.append({
            "id": tc["id"],
            "name": tc["name"],
            "passed": passed,
            "expected": exp,
            "actual": {
                "category_id": actual["category_id"],
                "sub_code": actual["sub_code"],
                "points": actual["points"],
                "is_credit_eligible": actual["is_credit_eligible"],
                "role": actual["role"],
                "level": actual["level"],
            },
        })

    # 2. Đánh giá Full Ledger (Max-Cap 2 lớp & Xếp loại Điều 7)
    ld_results = []
    ld_abs_errors = []
    ld_score_exact = 0
    ld_rank_exact = 0
    ld_passed = 0
    for tc in benchmark["ledger_cases"]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            actual = engine.calculate_earned_points(tc["events"])
        exp = tc["expected"]
        score_ok = actual["total_earned_points"] == exp["total_earned_points"]
        subtotal_ok = actual["subtotal_points"] == exp["subtotal_points"]
        rank_ok = actual["classification"] == exp["classification"]
        alert_ok = len(actual["max_cap_alerts"]) == exp["alert_count"]
        passed = score_ok and subtotal_ok and rank_ok and alert_ok

        if score_ok:
            ld_score_exact += 1
        if rank_ok:
            ld_rank_exact += 1
        if passed:
            ld_passed += 1
        ld_abs_errors.append(abs(actual["total_earned_points"] - exp["total_earned_points"]))

        ld_results.append({
            "id": tc["id"],
            "name": tc["name"],
            "passed": passed,
            "expected": exp,
            "actual": {
                "subtotal_points": actual["subtotal_points"],
                "total_earned_points": actual["total_earned_points"],
                "classification": actual["classification"],
                "alert_count": len(actual["max_cap_alerts"]),
            },
        })

    # 3. Kiểm tra Protocol Adapter (tương thích module6/interface.py của nhánh module-3)
    sample_ledger = UserLedger(
        entries=[
            LedgerEntry(rubric_item_id="3.1", points=10.0),
            LedgerEntry(rubric_item_id="3.2", points=5.0),
        ],
        target_total=80.0,
    )
    eval_res = adapter.evaluate_ledger(sample_ledger)
    shortfall = adapter.compute_group_shortfall(sample_ledger)
    # C3 đã có 10 (base) + 10 + 5 = 25/25đ -> thêm sự kiện Mục 3 phải bị effective_points = 0
    est_capped = adapter.estimate_event_credit(
        EventNormalized(event_id="test_c3", title="Giải chạy bộ", categories=["Sports"]),
        rubric_item_id="3.2",
        ledger=sample_ledger,
        role="btc",
        inferred_level="truong",
    )
    adapter_checks = {
        "evaluate_ledger_total_65": eval_res.total_score == 65.0,
        "c3_remaining_cap_0": shortfall.remaining_cap_by_group.get("C3") == 0.0,
        "estimate_btc_truong_expected_10": est_capped.expected_points == 10.0,
        "estimate_effective_capped_to_0": est_capped.effective_points == 0.0 and est_capped.capped_by == "group_cap:C3",
    }
    adapter_all_passed = all(adapter_checks.values())

    # 4. Đánh giá Coverage trên 108 sự kiện thực tế từ scrape_1311.json
    scrape_stats = {"available": False, "total_events": 0, "mapped_events": 0, "unmapped_events": 0, "coverage_rate_pct": 0.0}
    if SCRAPE_FILE.exists():
        mapped_scraped = engine.load_and_map_scraped_events(SCRAPE_FILE)
        total_s = len(mapped_scraped)
        unmapped_s = [x["title"] for x in mapped_scraped if x["category_id"] == "Unmapped"]
        cat_dist = dict(collections.Counter(x["category_id"] for x in mapped_scraped))
        scrape_stats = {
            "available": True,
            "total_events": total_s,
            "mapped_events": total_s - len(unmapped_s),
            "unmapped_events": len(unmapped_s),
            "coverage_rate_pct": round(((total_s - len(unmapped_s)) / total_s) * 100, 2) if total_s else 0.0,
            "distribution_by_category": cat_dist,
        }

    total_cases = len(ev_results) + len(ld_results)
    total_passed = ev_passed + ld_passed

    report = {
        "rule_version": DRL_KHTN_RULES["rule_version"],
        "summary": {
            "total_benchmark_cases": total_cases,
            "total_passed": total_passed,
            "overall_pass_rate_pct": round((total_passed / total_cases) * 100, 2) if total_cases else 0.0,
            "single_event_role_accuracy_pct": round((ev_passed / len(ev_results)) * 100, 2) if ev_results else 0.0,
            "single_event_mae_points": round(sum(ev_abs_errors) / len(ev_abs_errors), 4) if ev_abs_errors else 0.0,
            "ledger_score_exact_match_pct": round((ld_score_exact / len(ld_results)) * 100, 2) if ld_results else 0.0,
            "ledger_rank_accuracy_pct": round((ld_rank_exact / len(ld_results)) * 100, 2) if ld_results else 0.0,
            "ledger_mae_points": round(sum(ld_abs_errors) / len(ld_abs_errors), 4) if ld_abs_errors else 0.0,
            "protocol_adapter_passed": adapter_all_passed,
            "scrape_coverage_rate_pct": scrape_stats["coverage_rate_pct"],
        },
        "protocol_adapter_checks": adapter_checks,
        "scrape_1311_evaluation": scrape_stats,
        "single_event_results": ev_results,
        "ledger_results": ld_results,
    }

    REPORT_FILE.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    s = report["summary"]
    print("=" * 72)
    print("📊 EVALUATION PACK REPORT — MODULE 6 (CREDIT CALCULATION & EVALUATION)")
    print("=" * 72)
    print(f"  • Tổng benchmark cases       : {s['total_passed']}/{s['total_benchmark_cases']} ({s['overall_pass_rate_pct']}%)")
    print(f"  • Event + Role Accuracy      : {s['single_event_role_accuracy_pct']}% (MAE = {s['single_event_mae_points']}đ)")
    print(f"  • Ledger Score Exact Match   : {s['ledger_score_exact_match_pct']}% (MAE = {s['ledger_mae_points']}đ)")
    print(f"  • Classification Accuracy    : {s['ledger_rank_accuracy_pct']}%")
    print(f"  • CreditCalculatorProtocol   : {'PASS' if s['protocol_adapter_passed'] else 'FAIL'}")
    print(f"  • Scrape 1311 Coverage       : {scrape_stats['mapped_events']}/{scrape_stats['total_events']} ({s['scrape_coverage_rate_pct']}%)")
    print(f"  • Đã xuất báo cáo chi tiết   : {REPORT_FILE.name}")
    print("=" * 72)
    return report


if __name__ == "__main__":
    run_evaluation()
