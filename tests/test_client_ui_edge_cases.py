"""Regression checks for client UI edge cases in src/frontend/client.js & client.html."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from configs.model_config import PROJECT_ROOT

CLIENT_JS_PATH = PROJECT_ROOT / "src" / "frontend" / "client.js"
CLIENT_HTML_PATH = PROJECT_ROOT / "src" / "frontend" / "client.html"
JSC_BIN = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")


def _extract_js_block(source: str, signature: str) -> str:
    start = source.index(signature)
    brace_start = source.index("{", start)
    depth = 0
    for idx in range(brace_start, len(source)):
        ch = source[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start : idx + 1]
    raise AssertionError(f"Unclosed block for {signature}")


def test_reset_profile_learning_declares_modal_body_before_finally() -> None:
    js = CLIENT_JS_PATH.read_text(encoding="utf-8")
    block = _extract_js_block(js, "async function resetProfileLearningFromSettings()")
    assert re.search(r"(?:const|let|var)\s+modalBody\b", block), (
        "resetProfileLearningFromSettings() must declare modalBody before referencing it in finally"
    )
    assert "setContainerLoading(modalBody, true" in block
    assert "setContainerLoading(modalBody, false" in block


def test_evidence_upload_targets_existing_evidence_file_list_id() -> None:
    js = CLIENT_JS_PATH.read_text(encoding="utf-8")
    html = CLIENT_HTML_PATH.read_text(encoding="utf-8")
    block = _extract_js_block(js, "async function onEvidenceFilesSelected(fileList)")
    assert "evidenceFileList" in block
    assert "evidenceListBox" not in block
    assert 'id="evidenceFileList"' in html


def test_detail_modal_cta_supports_interested_without_url_and_blocks_missed_evidence() -> None:
    js = CLIENT_JS_PATH.read_text(encoding="utf-8")
    open_block = _extract_js_block(js, "function openEventDetailModal(eventId)")
    action_block = _extract_js_block(js, "async function onDetailPrimaryAction()")

    assert "else if (subNorm === 'interested')" in open_block
    assert "subNorm === 'missed'" in open_block
    assert "ev.registration_url ? 'Mở form đăng ký ↗' : 'Đăng ký tham gia'" in open_block

    assert "if (subNorm === 'interested')" in action_block
    assert "if (subNorm === 'missed')" in action_block
    assert "if (ev.registration_url && regTrust && !confirmExternalUrlNavigation(regTrust))" in action_block


def test_summary_notification_marks_read_with_keepalive_before_redirect() -> None:
    js = CLIENT_JS_PATH.read_text(encoding="utf-8")
    block = _extract_js_block(js, "function onClickSummaryNotification(notificationId)")
    read_pos = block.index("/api/client/notifications/read")
    href_pos = block.index("window.location.href = '/client/summary'")
    assert read_pos < href_pos
    assert "keepalive: true" in block


def test_client_js_passes_jsc_syntax_check_if_available() -> None:
    jsc = str(JSC_BIN) if JSC_BIN.exists() else shutil.which("jsc")
    if not jsc:
        return
    proc = subprocess.run(
        [jsc, "-e", f'checkSyntax({str(CLIENT_JS_PATH)!r}); print("JS_OK");'],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    assert "JS_OK" in proc.stdout
