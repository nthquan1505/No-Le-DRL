"""`[EXT]` Event Extraction Module (`src/extraction`).

Clean-slate modular implementation aligned with `SYSTEM_ARCHITECTURE.md` and `drl_database.db`:
- Stage 1: Deterministic noise/lifecycle pre-filter (`prefilter.py`)
- Stage 2: Direct REST Gemini `responseSchema` + Groq + offline heuristic fallback (`llm_client.py`, `heuristics.py`)
- Stage 3: Local OpenCV QR poster decoding (`media_qr.py`) & HCMC/VNU-HCM geocoding (`geocoder.py`)
- Stage 4: Anchor deduplication, field updates, soft-cancellation (`is_cancelled = 1`), and subscriber notifications (`deduplicator.py`)
"""

from .contracts import (
    ALLOWED_FORMATS,
    ALLOWED_TOPICS,
    BatchExtractionSummary,
    EventClassification,
    ExtractedEventDraft,
    ExtractionMethod,
    ItemExtractionResult,
    PersistenceAction,
    PreFilterDecision,
    RawIngestionItem,
    SourceChannel,
)
from .deduplicator import (
    compute_title_similarity,
    find_matching_event,
    find_parent_event,
    format_provenance_source,
    merge_sources_strings,
    persist_extracted_draft,
)
from .geocoder import EventGeocoder, clean_address_candidates
from .heuristics import (
    build_fallback_description,
    clean_registration_url,
    clean_summary_description,
    find_registration_url_in_text,
    heuristic_extract_item,
    sanitize_and_enrich_draft,
)
from .inbox_service import (
    check_known_email_hashes,
    get_public_filter_config,
    ingest_email_batch_to_drl,
    load_seen_email_hashes,
    record_seen_email_hashes,
    sync_gmail_via_access_token,
    sync_outlook_via_access_token,
    verify_ingest_token,
)
from .llm_client import DirectLLMExtractor, GeminiKeyPool
from .media_qr import resolve_registration_url_from_posters
from .pipeline import (
    ExtractionPipeline,
    extract_email,
    extract_items,
    extract_scraped_posts,
    extract_single_facebook_url,
    get_extraction_pipeline,
)
from .prefilter import normalize_vi_ascii, reason_about_post
from .prompts import DESCRIPTION_SUMMARIZATION_GUIDELINES, SYSTEM_INSTRUCTION
from .url_safety import (
    RegistrationUrlInspector,
    UrlSafetyDecision,
    check_urls_safe_browsing,
    extract_filename_from_content_disposition,
    inspect_and_expand_url,
    is_shortener_url,
    is_trusted_registration_host,
    validate_external_url,
    validate_fetchable_image_url,
    validate_response_headers,
)

__all__ = [
    "ALLOWED_FORMATS",
    "ALLOWED_TOPICS",
    "BatchExtractionSummary",
    "DESCRIPTION_SUMMARIZATION_GUIDELINES",
    "DirectLLMExtractor",
    "EventClassification",
    "EventGeocoder",
    "ExtractedEventDraft",
    "ExtractionMethod",
    "ExtractionPipeline",
    "GeminiKeyPool",
    "ItemExtractionResult",
    "PersistenceAction",
    "PreFilterDecision",
    "RawIngestionItem",
    "RegistrationUrlInspector",
    "SYSTEM_INSTRUCTION",
    "SourceChannel",
    "UrlSafetyDecision",
    "build_fallback_description",
    "check_known_email_hashes",
    "check_urls_safe_browsing",
    "clean_address_candidates",
    "clean_registration_url",
    "clean_summary_description",
    "compute_title_similarity",
    "extract_email",
    "extract_items",
    "extract_scraped_posts",
    "extract_single_facebook_url",
    "extract_filename_from_content_disposition",
    "find_matching_event",
    "find_parent_event",
    "find_registration_url_in_text",
    "format_provenance_source",
    "get_extraction_pipeline",
    "get_public_filter_config",
    "heuristic_extract_item",
    "ingest_email_batch_to_drl",
    "inspect_and_expand_url",
    "is_shortener_url",
    "is_trusted_registration_host",
    "load_seen_email_hashes",
    "merge_sources_strings",
    "normalize_vi_ascii",
    "persist_extracted_draft",
    "reason_about_post",
    "record_seen_email_hashes",
    "resolve_registration_url_from_posters",
    "sanitize_and_enrich_draft",
    "sync_gmail_via_access_token",
    "sync_outlook_via_access_token",
    "validate_external_url",
    "validate_fetchable_image_url",
    "validate_response_headers",
    "verify_ingest_token",
]
