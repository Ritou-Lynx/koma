from __future__ import annotations

from typing import Any, Literal, Optional
from pydantic import BaseModel, Field, model_validator

Language = Literal["ja", "en"]
SourceKind = Literal["sample", "local", "remote", "article"]
GrammarMastery = Literal["未学", "模糊", "掌握"]
StudyEventType = Literal[
    "episode_open",
    "cue_complete",
    "phrase_click",
    "word_lookup",
    "bookmark_toggle",
    "ai_ask",
]


class RubyToken(BaseModel):
    surface: str
    reading: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce_nulls(cls, data: Any) -> Any:
        if isinstance(data, dict):
            out = dict(data)
            if out.get("surface") is None and out.get("t") is not None:
                out["surface"] = out["t"]
            if out.get("reading") is None:
                out["reading"] = out.get("r") or ""
            return out
        return data


class PhraseChunk(BaseModel):
    surface: str
    char_start: int
    char_end: int
    reading: str = ""
    meaning_zh: str = ""
    note: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce_phrase_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            out = dict(data)
            if out.get("reading") is None:
                out["reading"] = ""
            if not out.get("meaning_zh"):
                out["meaning_zh"] = out.get("meaning") or ""
            if out.get("note") is None:
                out["note"] = ""
            return out
        return data


class Cue(BaseModel):
    index: int
    start_ms: int
    end_ms: int
    text: str
    translation: str = ""
    speaker: Optional[str] = None
    line_hash: Optional[str] = None
    tokens: list[RubyToken] = Field(default_factory=list)
    phrases: list[PhraseChunk] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _coerce_cue_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            out = dict(data)
            if out.get("translation") is None:
                out["translation"] = ""
            if out.get("text") is None:
                out["text"] = ""
            if out.get("tokens") is None:
                out["tokens"] = []
            if out.get("phrases") is None:
                out["phrases"] = []
            if "start_ms" in out and isinstance(out["start_ms"], float):
                out["start_ms"] = int(round(out["start_ms"]))
            if "end_ms" in out and isinstance(out["end_ms"], float):
                out["end_ms"] = int(round(out["end_ms"]))
            return out
        return data


class EchoCacheV1(BaseModel):
    schema_version: str = "1.0"
    language: Language = "ja"
    source_video: str = ""
    source_subtitle: str = ""
    subtitle_sha256: str = ""
    time_offset_ms: int = 0
    generated_by: str = "echo-mvp-v1"
    cues: list[Cue] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _coerce_top_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            out = dict(data)
            lang = str(out.get("language") or "ja").lower()
            out["language"] = "en" if lang.startswith("en") else "ja"
            for str_key in ("schema_version", "source_video", "source_subtitle", "subtitle_sha256", "generated_by"):
                if out.get(str_key) is None:
                    out[str_key] = "1.0" if str_key == "schema_version" else ""
            if out.get("time_offset_ms") is None:
                out["time_offset_ms"] = 0
            elif isinstance(out.get("time_offset_ms"), float):
                out["time_offset_ms"] = int(round(out["time_offset_ms"]))
            return out
        return data


class SessionSummary(BaseModel):
    session_id: str
    title: str
    episode: str = ""
    language: Language = "ja"
    source_kind: SourceKind = "local"
    video_path: Optional[str] = None
    subtitle_path: Optional[str] = None
    cache_path: Optional[str] = None
    cache_hit: bool = False
    enriched: bool = False
    cue_count: int = 0
    duration_ms: int = 0
    updated_at: str = ""


class MediaLibraryItem(BaseModel):
    name: str
    video_path: str
    size_bytes: int = 0
    subtitle_paths: list[str] = Field(default_factory=list)
    has_cache: bool = False
    cache_path: Optional[str] = None


class SessionsListResponse(BaseModel):
    recent_sessions: list[SessionSummary] = Field(default_factory=list)
    media_library: list[MediaLibraryItem] = Field(default_factory=list)


class LoadSessionRequest(BaseModel):
    video_path: Optional[str] = None
    subtitle_path: Optional[str] = None
    cache_path: Optional[str] = None
    language: Optional[Language] = None
    auto_enrich: bool = False


class OnlineEpisodeItem(BaseModel):
    index: int
    item_key: str
    title: str
    duration_sec: int = 0
    url: str
    bvid: Optional[str] = None
    cid: Optional[int] = None
    page: int = 1
    cached: bool = False


class SessionDetailResponse(BaseModel):
    session_id: str
    title: str
    episode: str = ""
    media_url: Optional[str] = None
    source_kind: SourceKind = "local"
    cache_hit: bool = False
    enriched: bool = False
    cache_path: Optional[str] = None
    warnings: list[str] = Field(default_factory=list)
    collection_title: str = ""
    siblings: list[OnlineEpisodeItem] = Field(default_factory=list)
    data: EchoCacheV1


class SubtitleTrackInfo(BaseModel):
    stream_index: int
    codec: str = ""
    language: str = ""
    title: str = ""


class AlignPreviewPair(BaseModel):
    index: int
    before_ms: int
    after_ms: int
    text: str = ""


class AlignSubtitleRequest(BaseModel):
    session_id: Optional[str] = None
    video_path: Optional[str] = None
    subtitle_path: Optional[str] = None
    embedded_stream_index: Optional[int] = None
    language: Optional[Language] = None
    auto_align: bool = True
    manual_offset_ms: Optional[int] = None


class AlignSubtitleResponse(BaseModel):
    session_id: str
    time_offset_ms: int
    aligned_cues: int
    total_cues: int
    confidence: float
    method: str = "ffsubsync"
    preview_pairs: list[AlignPreviewPair] = Field(default_factory=list)
    cache_path: Optional[str] = None
    data: EchoCacheV1


class TranscribeRequest(BaseModel):
    session_id: Optional[str] = None
    video_path: Optional[str] = None
    language: Language = "ja"
    reference_subtitle_path: Optional[str] = None


class TranscribeCorrection(BaseModel):
    from_text: str
    to_text: str
    note: str = ""


class TranscribeResponse(BaseModel):
    session_id: str
    cue_count: int
    corrections: list[TranscribeCorrection] = Field(default_factory=list)
    cache_path: Optional[str] = None
    data: EchoCacheV1


class UrlSourceRequest(BaseModel):
    url: str
    language: Optional[Language] = None
    bvid: Optional[str] = None
    cid: Optional[int] = None
    page: Optional[int] = None
    episode_title: Optional[str] = None
    collection_title: Optional[str] = None


class BatchUrlSourceRequest(BaseModel):
    episodes: list[OnlineEpisodeItem] = Field(default_factory=list)
    collection_title: str = ""
    active_index: int = 0
    language: Optional[Language] = None


class UrlProbeRequest(BaseModel):
    url: str


class UrlProbeResponse(BaseModel):
    platform: Literal["bilibili", "youtube"]
    collection_title: str
    is_collection: bool = False
    selected_index: int = 0
    episodes: list[OnlineEpisodeItem] = Field(default_factory=list)
    expired: bool = False
    warnings: list[str] = Field(default_factory=list)


class WordLookupRequest(BaseModel):
    session_id: Optional[str] = None
    language: Language = "ja"
    cue_index: int = 0
    cue_text: str
    cue_translation: str = ""
    surface: str
    char_start: int = 0
    char_end: int = 0
    include_context: bool = True
    record_event: bool = True


class WordLookupResponse(BaseModel):
    surface: str
    lemma: str
    reading: str = ""
    romaji_or_ipa: str = ""
    pos: str = ""
    dict_meanings: list[str] = Field(default_factory=list)
    context_meaning_zh: Optional[str] = None
    context_note: Optional[str] = None
    provider: str = "offline"


class CanonicalFormResponse(BaseModel):
    surface: str
    canonical: str
    canonical_reading: str = ""
    surface_reading: str = ""
    is_variant: bool = False
    common_forms_note: str = ""
    dict_meanings: list[str] = Field(default_factory=list)


class ChatMessageItem(BaseModel):
    role: Literal["user", "ai"]
    text: str


class AskAIRequest(BaseModel):
    session_id: Optional[str] = None
    language: Language = "ja"
    cue_index: int = 0
    cues_window: list[Cue] = Field(default_factory=list)
    question: str
    selection_surface: Optional[str] = None
    selection_meaning: Optional[str] = None
    history: list[ChatMessageItem] = Field(default_factory=list)
    # "auto" = search only when the question needs external facts,
    # "on" = always search, "off" = never search.
    web_search: Literal["auto", "on", "off"] = "auto"


class RecomputeCueRequest(BaseModel):
    text: Optional[str] = None
    translation: Optional[str] = None
    tokens: Optional[list[RubyToken]] = None
    instruction: Optional[str] = None
    discussion: list[ChatMessageItem] = Field(default_factory=list)
    record_feedback: bool = False


class RecomputeCueResponse(BaseModel):
    cue: Cue
    cache_saved: bool = False
    provider: str = ""
    feedback_logged: bool = False


class SaveCueDiscussionRequest(BaseModel):
    session_id: str
    language: Language = "ja"
    line_hash: str = ""
    cue_text: str = ""
    messages: list[ChatMessageItem] = Field(default_factory=list)


class CueDiscussionsResponse(BaseModel):
    session_id: str
    threads: dict[str, list[ChatMessageItem]] = Field(default_factory=dict)


SurgicalOpKind = Literal["token_span", "phrase_upsert", "phrase_remove", "translation"]


class SurgicalOp(BaseModel):
    op_id: str
    kind: SurgicalOpKind
    label: str
    before: str = ""
    after: str = ""
    char_start: Optional[int] = None
    char_end: Optional[int] = None
    replacement_tokens: list[RubyToken] = Field(default_factory=list)
    phrase: Optional[PhraseChunk] = None
    remove_surface: Optional[str] = None
    translation: Optional[str] = None


class ProposeCuePatchRequest(BaseModel):
    discussion: list[ChatMessageItem] = Field(default_factory=list)
    instruction: Optional[str] = None


class ProposeCuePatchResponse(BaseModel):
    cue_index: int
    provider: str
    ops: list[SurgicalOp] = Field(default_factory=list)


class DirectUpdateCueRequest(BaseModel):
    text: Optional[str] = None
    translation: Optional[str] = None
    tokens: Optional[list[RubyToken]] = None
    phrases: Optional[list[PhraseChunk]] = None
    source_label: str = "manual"


class EnrichSessionResponse(BaseModel):
    session_id: str
    updated_cues: int
    total_cues: int
    provider: str
    cache_path: Optional[str] = None
    data: EchoCacheV1


class TranslateSessionResponse(BaseModel):
    session_id: str
    translated_cues: int
    total_cues: int
    provider: str
    cache_path: Optional[str] = None
    data: EchoCacheV1


class DeleteSessionResponse(BaseModel):
    ok: bool = True
    deleted_session_ids: list[str] = Field(default_factory=list)
    freed_bytes: int = 0


class StudyEventRequest(BaseModel):
    event_type: StudyEventType
    session_id: Optional[str] = None
    language: Language = "ja"
    surface: Optional[str] = None
    reading: Optional[str] = None
    meaning: Optional[str] = None
    cue_text: Optional[str] = None
    context_surface: Optional[str] = None
    usage_note: Optional[str] = None
    bookmarked: Optional[bool] = None
    payload: dict[str, Any] = Field(default_factory=dict)


FlashcardRating = Literal["again", "hard", "good"]


class BookmarkItem(BaseModel):
    key: str
    language: Language
    surface: str
    reading: str = ""
    romaji: str = ""
    meaning: str = ""
    cue_text: str = ""
    context_surface: str = ""
    usage_note: str = ""
    created_at: str
    srs_reps: int = 0
    srs_interval_days: float = 0.0
    srs_ease: float = 2.5
    next_review_at: str = ""
    last_reviewed_at: str = ""
    updated_at: str = ""


class UpsertBookmarkRequest(BaseModel):
    language: Language = "ja"
    surface: str
    reading: str = ""
    meaning: str = ""
    cue_text: str = ""
    context_surface: str = ""
    usage_note: str = ""
    append_note: str = ""
    replace_usage_note: bool = False


class UpsertBookmarkResponse(BaseModel):
    ok: bool = True
    item: BookmarkItem
    bookmarks: list[BookmarkItem] = Field(default_factory=list)


class ReviewBookmarkRequest(BaseModel):
    key: str
    rating: FlashcardRating


class KnowledgeNoteExample(BaseModel):
    text: str
    translation: str = ""
    source_title: str = ""


class KnowledgeNoteItem(BaseModel):
    note_id: str
    language: Language = "ja"
    title: str
    summary: str
    examples: list[KnowledgeNoteExample] = Field(default_factory=list)
    updated_at: str


class SaveKnowledgeNoteRequest(BaseModel):
    language: Language = "ja"
    title: str
    summary: str
    cue_text: str = ""
    cue_translation: str = ""
    source_title: str = ""
    append: bool = False


class HealthResponse(BaseModel):
    status: str = "ok"
    media_root: str
    tools: dict[str, bool] = Field(default_factory=dict)
    ai_channels: dict[str, bool] = Field(default_factory=dict)
    active_routes: dict[str, str] = Field(default_factory=dict)


class AppSettingsPayload(BaseModel):
    media_root: str = ""
    batch_provider: str = "codex"
    ask_provider: str = "codex"
    fast_provider: str = "openai_compat"
    fallback_chain: str = "codex,agy,claude,opencode,openai_compat"
    openai_base_url: str = "https://api.minimax.chat/v1"
    openai_api_key: Optional[str] = None
    openai_fast_model: str = "MiniMax-Text-01"
    openai_ask_model: str = "MiniMax-Text-01"
    openai_batch_model: str = "MiniMax-Text-01"
    openai_search_model: str = ""
    ffmpeg_bin: str = ""
    ffprobe_bin: str = ""
    ffsubsync_bin: str = ""
    ytdlp_bin: str = ""
    bbdown_bin: str = ""
    imcp_url: str = ""
    grammar_dir: str = ""
    feishu_study_dir: str = ""
    bilibili_sessdata: Optional[str] = None
    gh_sync_enabled: bool = False
    gh_sync_repo: str = ""
    gh_sync_token: Optional[str] = None
    gh_sync_device_name: str = ""
    sync_channel: str = "github"
    mcp_sync_enabled: bool = False
    mcp_sync_url: str = ""
    mcp_sync_device_name: str = ""


class AppSettingsResponse(BaseModel):
    media_root: str
    batch_provider: str
    ask_provider: str
    fast_provider: str
    fallback_chain: str
    openai_base_url: str
    openai_api_key_set: bool
    openai_api_key_masked: str = ""
    openai_fast_model: str
    openai_ask_model: str
    openai_batch_model: str
    # Explicit OPENAI_SEARCH_MODEL override (may be empty -> reuses openai_ask_model)
    openai_search_model: str = ""
    openai_search_model_effective: str = ""
    ffmpeg_bin: str = ""
    ffprobe_bin: str = ""
    ffsubsync_bin: str = ""
    ytdlp_bin: str = ""
    bbdown_bin: str = ""
    imcp_url: str = ""
    grammar_dir: str = ""
    feishu_study_dir: str = ""
    feishu_inbox_detected: bool = False
    bilibili_sessdata_set: bool = False
    bilibili_sessdata_masked: str = ""
    gh_sync_enabled: bool = False
    gh_sync_repo: str = ""
    gh_sync_token_set: bool = False
    gh_sync_token_masked: str = ""
    gh_sync_device_name: str = ""
    sync_channel: str = "github"
    mcp_sync_enabled: bool = False
    mcp_sync_url: str = ""
    mcp_sync_device_name: str = ""
    mcp_sync_paired: bool = False
    mcp_sync_token_masked: str = ""
    tailscale_url: str = ""
    lan_url: str = ""
    tools: dict[str, bool] = Field(default_factory=dict)
    ai_channels: dict[str, bool] = Field(default_factory=dict)
    active_routes: dict[str, str] = Field(default_factory=dict)


class TestChannelRequest(BaseModel):
    provider: Optional[str] = None


class TestChannelResponse(BaseModel):
    ok: bool
    provider: str
    latency_ms: int
    message: str


class DailyExposurePoint(BaseModel):
    date: str
    label: str
    lines_listened: int = 0
    words_exposed: int = 0
    saved_count: int = 0
    words_looked_up: int = 0


class ReviewWordItem(BaseModel):
    surface: str
    reading: str = ""
    meaning: str = ""
    cue_text: str = ""
    lookup_count: int = 1


class StudySummaryResponse(BaseModel):
    date: str
    episodes_watched: list[dict[str, Any]] = Field(default_factory=list)
    lines_listened: int = 0
    words_exposed: int = 0
    saved_today: int = 0
    words_looked_up: int = 0
    phrases_clicked: int = 0
    ai_questions_count: int = 0
    bookmarks_total: int = 0
    daily_trend: list[DailyExposurePoint] = Field(default_factory=list)
    review_words: list[ReviewWordItem] = Field(default_factory=list)
    knowledge_notes: list[KnowledgeNoteItem] = Field(default_factory=list)
    recent_questions: list[dict[str, Any]] = Field(default_factory=list)
    rule_feedback_count: int = 0
    markdown_digest: str = ""
    imcp_configured: bool = False
    feishu_inbox_configured: bool = False


class CreateArticleRequest(BaseModel):
    title: str = ""
    content: str
    language: Optional[Language] = None
    source_url: str = ""
    category: str = ""
    auto_enrich: bool = False


class CurateArticlesRequest(BaseModel):
    count: int = 1


class ArticleSummary(BaseModel):
    session_id: str
    title: str
    language: Language = "en"
    source_url: str = ""
    category: str = ""
    cue_count: int = 0
    word_count: int = 0
    preview: str = ""
    updated_at: str = ""


class GrammarSubItem(BaseModel):
    id: str
    label: str
    is_exception: bool = False


class GrammarClusterSummary(BaseModel):
    cluster_id: str
    level: str = "N3"
    category: str = "语法簇"
    title: str
    summary: str = ""
    sub_item_count: int = 0
    exception_count: int = 0
    mastery: GrammarMastery = "未学"
    weak_sub_items: list[str] = Field(default_factory=list)
    note: str = ""
    is_seed: bool = False
    updated_at: str = ""


class GrammarCorpusMatch(BaseModel):
    session_id: str
    episode_title: str
    cue_index: int
    start_ms: int = 0
    text: str
    translation: str = ""
    matched_span: str = ""


class GrammarClusterDetail(GrammarClusterSummary):
    markdown_body: str = ""
    sub_items: list[GrammarSubItem] = Field(default_factory=list)
    corpus_matches: list[GrammarCorpusMatch] = Field(default_factory=list)


class UpdateGrammarProgressRequest(BaseModel):
    mastery: Optional[GrammarMastery] = None
    weak_sub_items: Optional[list[str]] = None
    note: Optional[str] = None
    set_as_today_focus: bool = False
    write_to_inbox: bool = False


class GrammarPracticeRequest(BaseModel):
    weak_sub_items: list[str] = Field(default_factory=list)
    focus_instruction: str = ""
    count: int = 4


class GrammarPracticeItem(BaseModel):
    question: str
    options: list[str] = Field(default_factory=list)
    answer: str
    explanation: str
    target_point: str = ""


class GrammarPracticeResponse(BaseModel):
    cluster_id: str
    provider: str = ""
    items: list[GrammarPracticeItem] = Field(default_factory=list)


class ActiveStudyContextResponse(BaseModel):
    updated_at: str
    active_session: Optional[dict[str, Any]] = None
    active_grammar_focus: Optional[dict[str, Any]] = None
    due_bookmarks: list[BookmarkItem] = Field(default_factory=list)
    sesame_guide_prompt: str = ""
