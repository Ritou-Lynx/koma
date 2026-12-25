export type Language = "ja" | "en";
export type SourceKind = "sample" | "local" | "remote" | "article";
export type GrammarMastery = "未学" | "模糊" | "掌握";
export type StudyEventType =
  | "episode_open"
  | "cue_complete"
  | "phrase_click"
  | "word_lookup"
  | "bookmark_toggle"
  | "ai_ask";

export interface RubyToken {
  surface: string;
  /** Kana reading for kanji segments only; empty string "" for kana/latin/punctuation. */
  reading: string;
}

export interface PhraseChunk {
  surface: string;
  char_start: number;
  char_end: number;
  reading: string;
  meaning_zh: string;
  note: string;
}

export interface Cue {
  index: number;
  start_ms: number;
  end_ms: number;
  text: string;
  translation: string;
  speaker?: string | null;
  line_hash?: string | null;
  tokens: RubyToken[];
  phrases: PhraseChunk[];
}

export interface EchoCacheV1 {
  schema_version: string;
  language: Language;
  source_video: string;
  source_subtitle: string;
  subtitle_sha256: string;
  time_offset_ms: number;
  generated_by: string;
  cues: Cue[];
}

export interface SessionSummary {
  session_id: string;
  title: string;
  episode: string;
  language: Language;
  source_kind: SourceKind;
  video_path?: string | null;
  subtitle_path?: string | null;
  cache_path?: string | null;
  cache_hit: boolean;
  enriched: boolean;
  cue_count: number;
  duration_ms: number;
  updated_at: string;
}

export interface MediaLibraryItem {
  name: string;
  video_path: string;
  size_bytes: number;
  subtitle_paths: string[];
  has_cache: boolean;
  cache_path?: string | null;
}

export interface SessionsListResponse {
  recent_sessions: SessionSummary[];
  media_library: MediaLibraryItem[];
}

export interface LoadSessionRequest {
  video_path?: string | null;
  subtitle_path?: string | null;
  cache_path?: string | null;
  language?: Language | null;
  auto_enrich?: boolean;
}

export interface SessionDetailResponse {
  session_id: string;
  title: string;
  episode: string;
  media_url?: string | null;
  source_kind: SourceKind;
  cache_hit: boolean;
  enriched: boolean;
  cache_path?: string | null;
  warnings: string[];
  collection_title?: string;
  siblings?: OnlineEpisodeItem[];
  data: EchoCacheV1;
}

export interface SubtitleTrackInfo {
  stream_index: number;
  codec: string;
  language: string;
  title: string;
}

export interface AlignPreviewPair {
  index: number;
  before_ms: number;
  after_ms: number;
  text: string;
}

export interface AlignSubtitleRequest {
  session_id?: string | null;
  video_path?: string | null;
  subtitle_path?: string | null;
  embedded_stream_index?: number | null;
  language?: Language | null;
  auto_align?: boolean;
  manual_offset_ms?: number | null;
}

export interface AlignSubtitleResponse {
  session_id: string;
  time_offset_ms: number;
  aligned_cues: number;
  total_cues: number;
  confidence: number;
  method: string;
  preview_pairs: AlignPreviewPair[];
  cache_path?: string | null;
  data: EchoCacheV1;
}

export interface TranscribeRequest {
  session_id?: string | null;
  video_path?: string | null;
  language: Language;
  reference_subtitle_path?: string | null;
}

export interface TranscribeCorrection {
  from_text: string;
  to_text: string;
  note: string;
}

export interface TranscribeResponse {
  session_id: string;
  cue_count: number;
  corrections: TranscribeCorrection[];
  cache_path?: string | null;
  data: EchoCacheV1;
}

export interface UrlSourceRequest {
  url: string;
  language?: Language | null;
  bvid?: string | null;
  cid?: number | null;
  page?: number | null;
  episode_title?: string | null;
  collection_title?: string | null;
}

export interface BatchUrlSourceRequest {
  episodes: OnlineEpisodeItem[];
  collection_title: string;
  active_index?: number;
  language?: Language | null;
}

export interface OnlineEpisodeItem {
  index: number;
  item_key: string;
  title: string;
  duration_sec: number;
  url: string;
  bvid?: string | null;
  cid?: number | null;
  page: number;
  cached: boolean;
}

export interface UrlProbeResponse {
  platform: "bilibili" | "youtube";
  collection_title: string;
  is_collection: boolean;
  selected_index: number;
  episodes: OnlineEpisodeItem[];
  expired: boolean;
  warnings: string[];
}

export interface WordLookupRequest {
  session_id?: string | null;
  language: Language;
  cue_index: number;
  cue_text: string;
  cue_translation?: string;
  surface: string;
  char_start: number;
  char_end: number;
  include_context?: boolean;
  record_event?: boolean;
}

export interface WordLookupResponse {
  surface: string;
  lemma: string;
  reading: string;
  romaji_or_ipa: string;
  pos: string;
  dict_meanings: string[];
  context_meaning_zh?: string | null;
  context_note?: string | null;
  provider: string;
}

export interface ChatMessageItem {
  role: "user" | "ai";
  text: string;
}

export interface AskAIRequest {
  session_id?: string | null;
  language: Language;
  cue_index: number;
  cues_window?: Cue[];
  question: string;
  selection_surface?: string | null;
  selection_meaning?: string | null;
  history?: ChatMessageItem[];
  web_search?: WebSearchMode;
}

export type WebSearchMode = "auto" | "on" | "off";

export interface WebSearchSource {
  title: string;
  url: string;
}

export interface WebSearchEvent {
  status: "running" | "done" | "failed";
  used?: boolean;
  summary?: string;
  model?: string;
  error?: string;
  message?: string;
  sources?: WebSearchSource[];
}

export interface RecomputeCueRequest {
  text?: string | null;
  translation?: string | null;
  tokens?: RubyToken[] | null;
  instruction?: string | null;
  discussion?: ChatMessageItem[];
  record_feedback?: boolean;
}

export interface RecomputeCueResponse {
  cue: Cue;
  cache_saved: boolean;
  provider: string;
  feedback_logged?: boolean;
}

export type SurgicalOpKind =
  | "token_span"
  | "phrase_upsert"
  | "phrase_remove"
  | "translation";

export interface SurgicalOp {
  op_id: string;
  kind: SurgicalOpKind;
  label: string;
  before: string;
  after: string;
  char_start?: number | null;
  char_end?: number | null;
  replacement_tokens?: RubyToken[];
  phrase?: PhraseChunk | null;
  remove_surface?: string | null;
  translation?: string | null;
}

export interface ProposeCuePatchResponse {
  cue_index: number;
  provider: string;
  ops: SurgicalOp[];
}

export interface DirectUpdateCueRequest {
  text?: string | null;
  translation?: string | null;
  tokens?: RubyToken[] | null;
  phrases?: PhraseChunk[] | null;
  source_label?: string;
}

export interface CueDiscussionsResponse {
  session_id: string;
  threads: Record<string, ChatMessageItem[]>;
}

export interface SaveCueDiscussionRequest {
  session_id: string;
  language: Language;
  line_hash: string;
  cue_text: string;
  messages: ChatMessageItem[];
}

export interface SaveCueDiscussionResponse {
  ok: boolean;
  line_hash: string;
  count: number;
}

export interface AppSettingsPayload {
  media_root: string;
  batch_provider: string;
  ask_provider: string;
  fast_provider: string;
  fallback_chain: string;
  openai_base_url: string;
  openai_api_key?: string | null;
  openai_fast_model: string;
  openai_ask_model: string;
  openai_batch_model: string;
  openai_search_model?: string;
  ffmpeg_bin: string;
  ffprobe_bin: string;
  ffsubsync_bin: string;
  ytdlp_bin: string;
  bbdown_bin: string;
  imcp_url: string;
  grammar_dir?: string;
  feishu_study_dir?: string;
  bilibili_sessdata?: string | null;
  gh_sync_enabled?: boolean;
  gh_sync_repo?: string;
  gh_sync_token?: string | null;
  gh_sync_device_name?: string;
  sync_channel?: string;
  mcp_sync_enabled?: boolean;
  mcp_sync_url?: string;
  mcp_sync_device_name?: string;
}

export interface GitHubSyncResult {
  pushed?: boolean;
  remote_devices?: number;
  bookmarks_added?: number;
  bookmarks_updated?: number;
  bookmarks_deleted?: number;
  notes_added?: number;
  notes_updated?: number;
  notes_deleted?: number;
  grammar_updated?: number;
  error?: string;
}

export interface GitHubSyncStatus {
  enabled: boolean;
  configured: boolean;
  repo: string;
  device_id: string;
  device_name: string;
  syncing: boolean;
  last_sync_at: string;
  last_error: string;
  last_result?: GitHubSyncResult | null;
  interval_sec: number;
  channel?: string;
}

export interface McpPairingStatus {
  status: "idle" | "pending" | "success" | "error" | "timeout";
  message: string;
  authorize_url: string;
}

export interface GitHubSyncTestResult {
  ok: boolean;
  login?: string;
  repo?: string;
  message: string;
}

export interface AppSettingsResponse {
  media_root: string;
  batch_provider: string;
  ask_provider: string;
  fast_provider: string;
  fallback_chain: string;
  openai_base_url: string;
  openai_api_key_set: boolean;
  openai_api_key_masked: string;
  openai_fast_model: string;
  openai_ask_model: string;
  openai_batch_model: string;
  openai_search_model?: string;
  openai_search_model_effective?: string;
  ffmpeg_bin: string;
  ffprobe_bin: string;
  ffsubsync_bin: string;
  ytdlp_bin: string;
  bbdown_bin: string;
  imcp_url: string;
  grammar_dir?: string;
  feishu_study_dir?: string;
  feishu_inbox_detected?: boolean;
  bilibili_sessdata_set: boolean;
  bilibili_sessdata_masked: string;
  gh_sync_enabled?: boolean;
  gh_sync_repo?: string;
  gh_sync_token_set?: boolean;
  gh_sync_token_masked?: string;
  gh_sync_device_name?: string;
  sync_channel?: string;
  mcp_sync_enabled?: boolean;
  mcp_sync_url?: string;
  mcp_sync_device_name?: string;
  mcp_sync_paired?: boolean;
  mcp_sync_token_masked?: string;
  tailscale_url?: string;
  lan_url?: string;
  tools: Record<string, boolean>;
  ai_channels: Record<string, boolean>;
  active_routes: Record<string, string>;
}

/** Result of validating a candidate 剧库目录 before saving it. */
export interface MediaRootInspection {
  path: string;
  resolved: string;
  exists: boolean;
  is_dir: boolean;
  video_count: number;
  cache_count: number;
  series: string[];
  truncated: boolean;
  error: string;
}

export interface DirEntry {
  name: string;
  path: string;
}

/** Directory listing for the in-app folder picker. */
export interface BrowseDirsResponse {
  path: string;
  parent: string | null;
  dirs: DirEntry[];
  is_root: boolean;
  error: string;
}

export interface TestChannelResponse {
  ok: boolean;
  provider: string;
  latency_ms: number;
  message: string;
}

export interface StudySummaryEpisode {
  session_id: string;
  title: string;
  language: string;
  opened_at: string;
}

export interface DailyExposurePoint {
  date: string;
  label: string;
  lines_listened: number;
  words_exposed: number;
  saved_count: number;
  words_looked_up: number;
}

export interface ReviewWordItem {
  surface: string;
  reading: string;
  meaning: string;
  cue_text: string;
  lookup_count: number;
}

export interface KnowledgeNoteExample {
  text: string;
  translation: string;
  source_title: string;
}

export interface KnowledgeNoteItem {
  note_id: string;
  language: Language;
  title: string;
  summary: string;
  examples: KnowledgeNoteExample[];
  updated_at: string;
}

export interface SaveKnowledgeNoteRequest {
  language: Language;
  title: string;
  summary: string;
  cue_text?: string;
  cue_translation?: string;
  source_title?: string;
  append?: boolean;
}

export interface StudySummaryResponse {
  date: string;
  episodes_watched: StudySummaryEpisode[];
  lines_listened: number;
  words_exposed: number;
  saved_today: number;
  words_looked_up: number;
  phrases_clicked: number;
  ai_questions_count: number;
  bookmarks_total: number;
  daily_trend: DailyExposurePoint[];
  review_words: ReviewWordItem[];
  knowledge_notes: KnowledgeNoteItem[];
  rule_feedback_count: number;
  imcp_configured: boolean;
  feishu_inbox_configured?: boolean;
  markdown_digest: string;
}

export interface CreateArticleRequest {
  title?: string;
  content: string;
  language?: Language | null;
  source_url?: string;
  category?: string;
}

export interface ArticleSummary {
  session_id: string;
  title: string;
  language: Language;
  source_url: string;
  category: string;
  cue_count: number;
  word_count: number;
  preview: string;
  updated_at: string;
}

export interface GrammarSubItem {
  id: string;
  label: string;
  is_exception: boolean;
}

export interface GrammarClusterSummary {
  cluster_id: string;
  level: string;
  category: string;
  title: string;
  summary: string;
  sub_item_count: number;
  exception_count: number;
  mastery: GrammarMastery;
  weak_sub_items: string[];
  note: string;
  is_seed: boolean;
  updated_at: string;
}

export interface GrammarCorpusMatch {
  session_id: string;
  episode_title: string;
  cue_index: number;
  start_ms: number;
  text: string;
  translation: string;
  matched_span: string;
}

export interface GrammarClusterDetail extends GrammarClusterSummary {
  markdown_body: string;
  sub_items: GrammarSubItem[];
  corpus_matches: GrammarCorpusMatch[];
}

export interface UpdateGrammarProgressRequest {
  mastery?: GrammarMastery;
  weak_sub_items?: string[];
  note?: string;
  set_as_today_focus?: boolean;
  write_to_inbox?: boolean;
}

export interface GrammarPracticeItem {
  question: string;
  options: string[];
  answer: string;
  explanation: string;
  target_point: string;
}

export interface GrammarPracticeResponse {
  cluster_id: string;
  provider: string;
  items: GrammarPracticeItem[];
}

export interface ActiveStudyContextResponse {
  updated_at: string;
  active_session?: Record<string, unknown> | null;
  active_grammar_focus?: Record<string, unknown> | null;
  due_bookmarks: BookmarkItem[];
  sesame_guide_prompt: string;
}

export interface EnrichSessionResponse {
  session_id: string;
  updated_cues: number;
  total_cues: number;
  provider: string;
  cache_path?: string | null;
  data: EchoCacheV1;
}

export interface TranslateSessionResponse {
  session_id: string;
  translated_cues: number;
  total_cues: number;
  provider: string;
  cache_path?: string | null;
  data: EchoCacheV1;
}

export interface DeleteSessionResponse {
  ok: boolean;
  deleted_session_ids: string[];
  freed_bytes: number;
}

export interface StudyEventRequest {
  event_type: StudyEventType;
  session_id?: string | null;
  language: Language;
  surface?: string | null;
  reading?: string | null;
  meaning?: string | null;
  cue_text?: string | null;
  context_surface?: string | null;
  usage_note?: string | null;
  bookmarked?: boolean | null;
  payload?: Record<string, unknown>;
}

export type FlashcardRating = "again" | "hard" | "good";

export interface BookmarkItem {
  key: string;
  language: Language;
  surface: string;
  reading: string;
  romaji?: string;
  meaning: string;
  cue_text: string;
  context_surface?: string;
  usage_note?: string;
  created_at: string;
  srs_reps?: number;
  srs_interval_days?: number;
  srs_ease?: number;
  next_review_at?: string;
  last_reviewed_at?: string;
  updated_at?: string;
}

export interface CanonicalFormResponse {
  surface: string;
  canonical: string;
  canonical_reading: string;
  surface_reading: string;
  is_variant: boolean;
  common_forms_note: string;
  dict_meanings: string[];
}

export interface UpsertBookmarkRequest {
  language: Language;
  surface: string;
  reading?: string;
  meaning?: string;
  cue_text?: string;
  context_surface?: string;
  usage_note?: string;
  append_note?: string;
  replace_usage_note?: boolean;
}

export interface UpsertBookmarkResponse {
  ok: boolean;
  item: BookmarkItem;
  bookmarks: BookmarkItem[];
}

export interface HealthResponse {
  status: string;
  media_root: string;
  tools: Record<string, boolean>;
  ai_channels: Record<string, boolean>;
  active_routes: Record<string, string>;
}

/** Active UI selection in ReadingPanel & AIDrawer */
export type ActiveSelection =
  | {
      kind: "phrase";
      cueIndex: number;
      phraseIndex: number;
      phrase: PhraseChunk;
    }
  | {
      kind: "word";
      cueIndex: number;
      surface: string;
      charStart: number;
      charEnd: number;
    };
