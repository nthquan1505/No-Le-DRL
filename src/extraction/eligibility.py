"""Canonical school & faculty eligibility vocabulary, normalizers, and matching (`src/extraction/eligibility.py`).

Shared by Extraction (`EXT`), Database Adapter (`db_event_adapter`), Recommendation (`P5`),
and Backend Controllers so `"FIT"`, `"CNTT"`, and `"Khoa Công nghệ Thông tin"` match uniformly.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional, Sequence, Tuple


def _norm_ascii(text: str) -> str:
    raw = (text or "").lower().replace("đ", "d")
    decomposed = unicodedata.normalize("NFD", raw)
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", stripped).strip()


ALLOWED_SCHOOLS: Dict[str, str] = {
    "HCMUS": "Trường Đại học Khoa học Tự nhiên, ĐHQG-HCM",
    "UIT": "Trường Đại học Công nghệ Thông tin, ĐHQG-HCM",
    "HCMUT": "Trường Đại học Bách khoa, ĐHQG-HCM",
    "USSH": "Trường Đại học Khoa học Xã hội và Nhân văn, ĐHQG-HCM",
    "UEL": "Trường Đại học Kinh tế - Luật, ĐHQG-HCM",
    "IU": "Trường Đại học Quốc tế, ĐHQG-HCM",
    "UHS": "Trường Đại học Khoa học Sức khỏe, ĐHQG-HCM",
    "AGU": "Trường Đại học An Giang, ĐHQG-HCM",
    "VNU-HCM": "Đại học Quốc gia TP.HCM (toàn khối ĐHQG-HCM)",
}

VNU_HCM_MEMBER_SCHOOLS = frozenset(
    {"HCMUS", "UIT", "HCMUT", "USSH", "UEL", "IU", "UHS", "AGU"}
)

ALLOWED_FACULTIES: Dict[str, str] = {
    "Khoa Công nghệ Thông tin": "Faculty of Information Technology (FIT / CNTT / ITUS)",
    "Khoa Toán - Tin học": "Faculty of Mathematics and Computer Science (Toán - Tin / FMI)",
    "Khoa Vật lý - Vật lý Kỹ thuật": "Faculty of Physics and Engineering Physics (VL-VLKT)",
    "Khoa Hóa học": "Faculty of Chemistry (Hóa học / CHEM)",
    "Khoa Sinh học - Công nghệ Sinh học": "Faculty of Biology and Biotechnology (SH-CNSH / FBB)",
    "Khoa Điện tử - Viễn thông": "Faculty of Electronics and Telecommunications (ĐTVT / FETEL)",
    "Khoa Khoa học và Công nghệ Vật liệu": "Faculty of Materials Science and Technology (KH&CN Vật liệu / MST)",
    "Khoa Địa chất": "Faculty of Geology (Địa chất / GEO)",
    "Khoa Môi trường": "Faculty of Environment (Môi trường / ENV)",
    "Khoa Khoa học Liên ngành": "Faculty of Interdisciplinary Sciences (KHLN)",
}

_SCHOOL_ALIAS_TUPLES: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    (
        "HCMUS",
        (
            "hcmus",
            "khtn",
            "dh khtn",
            "dhkhtn",
            "khoa hoc tu nhien",
            "truong dai hoc khoa hoc tu nhien",
            "dai hoc khoa hoc tu nhien",
            "itus",
        ),
    ),
    (
        "UIT",
        (
            "uit",
            "dh cntt",
            "truong dai hoc cong nghe thong tin",
            "dai hoc cong nghe thong tin",
        ),
    ),
    (
        "HCMUT",
        (
            "hcmut",
            "bach khoa",
            "dhbk",
            "truong dai hoc bach khoa",
            "dai hoc bach khoa",
        ),
    ),
    (
        "USSH",
        (
            "ussh",
            "dh khxh",
            "khxh&nv",
            "khoa hoc xa hoi va nhan van",
        ),
    ),
    (
        "UEL",
        (
            "uel",
            "kinh te - luat",
            "kinh te luat",
            "truong dai hoc kinh te luat",
            "dai hoc kinh te - luat",
        ),
    ),
    (
        "IU",
        (
            "hcmiu",
            "truong dai hoc quoc te",
            "dai hoc quoc te",
        ),
    ),
    (
        "UHS",
        (
            "uhs",
            "khoa hoc suc khoe",
            "truong dai hoc khoa hoc suc khoe",
        ),
    ),
    (
        "AGU",
        (
            "agu",
            "dai hoc an giang",
            "truong dai hoc an giang",
        ),
    ),
    (
        "VNU-HCM",
        (
            "vnu-hcm",
            "vnuhcm",
            "vnu hcm",
            "dhqg-hcm",
            "dhqg hcm",
            "dhqg",
            "dai hoc quoc gia tp.hcm",
            "dai hoc quoc gia tphcm",
            "dai hoc quoc gia thanh pho ho chi minh",
            "dai hoc quoc gia",
        ),
    ),
)

_FACULTY_ALIAS_TUPLES: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    (
        "Khoa Công nghệ Thông tin",
        (
            "khoa cong nghe thong tin",
            "cong nghe thong tin",
            "khoa cntt",
            "nganh cntt",
            "cntt",
            "fit",
            "itus",
        ),
    ),
    (
        "Khoa Toán - Tin học",
        (
            "khoa toan - tin hoc",
            "khoa toan tin hoc",
            "toan - tin hoc",
            "toan tin hoc",
            "toan - tin",
            "toan tin",
            "khoa toan",
            "fmi",
        ),
    ),
    (
        "Khoa Vật lý - Vật lý Kỹ thuật",
        (
            "khoa vat ly - vat ly ky thuat",
            "vat ly - vat ly ky thuat",
            "vat ly ky thuat",
            "vl-vlkt",
            "khoa vat ly",
            "vat ly",
            "phys",
        ),
    ),
    (
        "Khoa Hóa học",
        (
            "khoa hoa hoc",
            "hoa hoc",
            "khoa hoa",
            "chem",
        ),
    ),
    (
        "Khoa Sinh học - Công nghệ Sinh học",
        (
            "khoa sinh hoc - cong nghe sinh hoc",
            "sinh hoc - cong nghe sinh hoc",
            "cong nghe sinh hoc",
            "sh-cnsh",
            "cnsh",
            "khoa sinh hoc",
            "khoa sinh",
            "sinh hoc",
            "fbb",
        ),
    ),
    (
        "Khoa Điện tử - Viễn thông",
        (
            "khoa dien tu - vien thong",
            "dien tu - vien thong",
            "dien tu vien thong",
            "khoa dien tu",
            "dtvt",
            "fetel",
        ),
    ),
    (
        "Khoa Khoa học và Công nghệ Vật liệu",
        (
            "khoa khoa hoc va cong nghe vat lieu",
            "khoa hoc va cong nghe vat lieu",
            "kh&cn vat lieu",
            "khcn vat lieu",
            "khoa hoc vat lieu",
            "khoa vat lieu",
            "vat lieu",
            "mst",
        ),
    ),
    (
        "Khoa Địa chất",
        (
            "khoa dia chat",
            "dia chat",
            "geo",
        ),
    ),
    (
        "Khoa Môi trường",
        (
            "khoa moi truong",
            "moi truong",
            "env",
        ),
    ),
    (
        "Khoa Khoa học Liên ngành",
        (
            "khoa khoa hoc lien nganh",
            "khoa hoc lien nganh",
            "lien nganh",
            "khln",
        ),
    ),
)

_SCHOOL_CANON_MAP: Dict[str, str] = {k.lower(): k for k in ALLOWED_SCHOOLS}
_SCHOOL_PATTERN_MAP: Tuple[Tuple[str, re.Pattern[str]], ...] = tuple(
    (
        canon,
        re.compile(
            r"(?:(?<!\w)(?:" + "|".join(re.escape(a) for a in aliases) + r")(?!\w))",
            re.IGNORECASE,
        ),
    )
    for canon, aliases in _SCHOOL_ALIAS_TUPLES
)

_FACULTY_CANON_MAP: Dict[str, str] = {_norm_ascii(k): k for k in ALLOWED_FACULTIES}
_FACULTY_PATTERN_MAP: Tuple[Tuple[str, re.Pattern[str]], ...] = tuple(
    (
        canon,
        re.compile(
            r"(?:(?<!\w)(?:" + "|".join(re.escape(a) for a in aliases) + r")(?!\w))",
            re.IGNORECASE,
        ),
    )
    for canon, aliases in _FACULTY_ALIAS_TUPLES
)

_OPEN_ALL_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"\btoan\s+the\s+sinh\s+vien\b", re.IGNORECASE),
    re.compile(r"\btat\s+ca\s+(?:cac\s+ban\s+)?sinh\s+vien\b", re.IGNORECASE),
    re.compile(r"\btat\s+ca\s+cac\s+ban\b", re.IGNORECASE),
    re.compile(r"\bsinh\s+vien\s+(?:cac\s+truong\s+ngoai|ngoai\s+truong|toan\s+quoc|toan\s+truong|quan\s+tam)\b", re.IGNORECASE),
    re.compile(r"\bcac\s+truong\s+dai\s+hoc\b", re.IGNORECASE),
    re.compile(r"\bmoi\s+(?:doi\s+tuong|sinh\s+vien)\b", re.IGNORECASE),
    re.compile(r"\b(?:nguoi\s+di\s+lam|cong\s+dong|tu\s+do|khong\s+gioi\s+han)\b", re.IGNORECASE),
    re.compile(r"\ball\s+students\b", re.IGNORECASE),
)

_EXPLICIT_RESTRICTION_CLAUSE_RE = re.compile(
    r"(?:"
    r"(?:chi\s+danh\s+cho|danh\s+rieng\s+cho|chi\s+tuyen|noi\s+bo(?:\s+khoa)?)\s+([^\n\.]{3,140})"
    r"|(?:doi\s+tuong\s+tham\s+(?:gia|du))\s*[:\-–]\s*([^\n]{3,140})"
    r")",
    re.IGNORECASE,
)

# Guard phrases so "Trường ĐH Khoa học Tự nhiên" is never misread as a "Khoa ..."
_KHTN_GUARD_RE = re.compile(r"\bkhoa\s+hoc\s+tu\s+nhien\b", re.IGNORECASE)
# Guard ambiguous short code "iu" unless uppercase "IU" or "HCMIU"
_UPPER_IU_RE = re.compile(r"(?<![A-Za-z])(?:HCM)?IU(?![A-Za-z])")


def extract_schools_from_text(text: str) -> List[str]:
    """Extract canonical school codes from a single text string."""
    norm = _norm_ascii(text)
    if not norm:
        return []
    found: List[str] = []
    for canon, pat in _SCHOOL_PATTERN_MAP:
        if canon == "IU":
            if not _UPPER_IU_RE.search(text or "") and "dai hoc quoc te" not in norm:
                continue
        if pat.search(norm) and canon not in found:
            found.append(canon)
    # If a specific VNU-HCM member school is named alongside ĐHQG-HCM (e.g.
    # "Trường Đại học Khoa học Tự nhiên, ĐHQG-HCM"), keep only the specific school.
    if "VNU-HCM" in found and any(s in VNU_HCM_MEMBER_SCHOOLS for s in found):
        if "he thong dhqg" not in norm and "toan dhqg" not in norm and "cac truong thanh vien" not in norm:
            found = [s for s in found if s != "VNU-HCM"]
    return found


def extract_faculties_from_text(text: str) -> List[str]:
    """Extract canonical HCMUS faculty names from a single text string."""
    raw = text or ""
    norm = _norm_ascii(raw)
    if not norm:
        return []
    # Mask "khoa hoc tu nhien" and "khoa hoc du lieu" etc. safely after school guard
    guarded = _KHTN_GUARD_RE.sub(" hcmus ", norm)
    found: List[str] = []
    for canon, pat in _FACULTY_PATTERN_MAP:
        if pat.search(guarded) and canon not in found:
            found.append(canon)
    return found


def normalize_school_token(raw: Any) -> Optional[str]:
    """Normalize a single school name/code into `ALLOWED_SCHOOLS`, or `None`."""
    text = str(raw or "").strip()
    if not text:
        return None
    direct = _SCHOOL_CANON_MAP.get(text.lower())
    if direct:
        return direct
    matches = extract_schools_from_text(text)
    return matches[0] if matches else None


def normalize_faculty_token(raw: Any) -> Optional[str]:
    """Normalize a single faculty name/abbreviation into `ALLOWED_FACULTIES`, or `None`."""
    text = str(raw or "").strip()
    if not text:
        return None
    direct = _FACULTY_CANON_MAP.get(_norm_ascii(text))
    if direct:
        return direct
    matches = extract_faculties_from_text(text)
    return matches[0] if matches else None


def has_open_all_audience_cue(raw_texts: Sequence[Any]) -> bool:
    """Return True when audience tags indicate open / external participation."""
    for item in raw_texts or ():
        norm = _norm_ascii(str(item or ""))
        if not norm:
            continue
        if any(pat.search(norm) for pat in _OPEN_ALL_PATTERNS):
            return True
    return False


def infer_eligibility_from_audience(
    raw_audience: Sequence[Any],
    *,
    fallback_text: str = "",
) -> Tuple[List[str], List[str], bool]:
    """Infer `(eligible_schools, eligible_faculties, is_open_all)` conservatively."""
    raw_list = [str(x).strip() for x in (raw_audience or ()) if x is not None and str(x).strip()]
    if has_open_all_audience_cue(raw_list):
        return [], [], True

    schools: List[str] = []
    faculties: List[str] = []
    for item in raw_list:
        for sc in extract_schools_from_text(item):
            if sc not in schools:
                schools.append(sc)
        for fac in extract_faculties_from_text(item):
            if fac not in faculties:
                faculties.append(fac)

    # Fallback: check ONLY explicit restriction phrases in post body, never fanpage/footer names
    if not schools and not faculties and fallback_text:
        norm_full = _norm_ascii(fallback_text)
        for m in _EXPLICIT_RESTRICTION_CLAUSE_RE.finditer(norm_full):
            snippet = m.group(1) or m.group(2) or ""
            if not snippet:
                continue
            if has_open_all_audience_cue([snippet]):
                return [], [], True
            for sc in extract_schools_from_text(snippet):
                if sc not in schools:
                    schools.append(sc)
            for fac in extract_faculties_from_text(snippet):
                if fac not in faculties:
                    faculties.append(fac)

    # Note: UIT is a separate university whose name is "ĐH Công nghệ Thông tin";
    # do NOT emit faculty "Khoa Công nghệ Thông tin" solely from UIT university name
    # unless a faculty cue ("khoa ...", "fit", "itus") also appears.
    if "UIT" in schools and "Khoa Công nghệ Thông tin" in faculties:
        joined = _norm_ascii(" ".join(raw_list))
        if not re.search(r"\b(?:khoa\s+cong\s+nghe\s+thong\s+tin|khoa\s+cntt|fit|itus)\b", joined):
            faculties = [f for f in faculties if f != "Khoa Công nghệ Thông tin"]

    return schools, faculties, False


def _canonicalize_school_list(raw_list: Sequence[Any]) -> List[str]:
    out: List[str] = []
    for x in raw_list or ():
        tok = normalize_school_token(x)
        if tok and tok not in out:
            out.append(tok)
    return out


def _canonicalize_faculty_list(raw_list: Sequence[Any]) -> List[str]:
    out: List[str] = []
    for x in raw_list or ():
        tok = normalize_faculty_token(x)
        if tok and tok not in out:
            out.append(tok)
    return out


def assess_user_eligibility(
    event_schools: Optional[Sequence[Any]],
    event_faculties: Optional[Sequence[Any]],
    *,
    user_school: Optional[str] = None,
    user_faculty: Optional[str] = None,
    raw_audience: Optional[Sequence[Any]] = None,
) -> Dict[str, Any]:
    """Evaluate whether a user is eligible for an event (`open` by default unless restricted)."""
    eff_schools = _canonicalize_school_list(event_schools or ())
    eff_faculties = _canonicalize_faculty_list(event_faculties or ())

    if not eff_schools and not eff_faculties and raw_audience:
        inf_schools, inf_faculties, _ = infer_eligibility_from_audience(raw_audience)
        eff_schools = inf_schools
        eff_faculties = inf_faculties

    is_restricted = bool(eff_schools or eff_faculties)
    u_school = normalize_school_token(user_school) if user_school else None
    u_faculty = normalize_faculty_token(user_faculty) if user_faculty else None

    if eff_schools and u_school:
        school_ok = (u_school in eff_schools) or (
            "VNU-HCM" in eff_schools and u_school in VNU_HCM_MEMBER_SCHOOLS
        )
        if not school_ok:
            return {
                "status": "ineligible",
                "is_restricted": True,
                "eligible_schools": eff_schools,
                "eligible_faculties": eff_faculties,
                "reason": f"Chỉ dành cho sinh viên {', '.join(eff_schools)}",
            }

    if eff_faculties and u_faculty:
        if u_faculty not in eff_faculties:
            return {
                "status": "ineligible",
                "is_restricted": True,
                "eligible_schools": eff_schools,
                "eligible_faculties": eff_faculties,
                "reason": f"Chỉ dành cho {', '.join(eff_faculties)}",
            }

    return {
        "status": "eligible",
        "is_restricted": is_restricted,
        "eligible_schools": eff_schools,
        "eligible_faculties": eff_faculties,
        "reason": "",
    }


def backfill_missing_eligibility(db: Any) -> int:
    """Backfill `events.eligible_schools` & `events.eligible_faculties` from `target_audience`."""
    rows = db.fetch_all(
        "SELECT event_id, target_audience, eligible_schools, eligible_faculties FROM events;",
        table="events",
    )
    updated = 0
    for r in rows:
        cur_schools = r.get("eligible_schools") or []
        cur_faculties = r.get("eligible_faculties") or []
        if cur_schools or cur_faculties:
            continue
        raw_aud = r.get("target_audience") or []
        if not raw_aud:
            continue
        inf_schools, inf_faculties, _ = infer_eligibility_from_audience(raw_aud)
        if not inf_schools and not inf_faculties:
            continue
        changed = db.update_records(
            "events",
            {
                "eligible_schools": inf_schools,
                "eligible_faculties": inf_faculties,
            },
            {"event_id": int(r["event_id"])},
        )
        if changed > 0:
            updated += 1
    return updated
