export type SubmitMode = 'app' | 'web' | 'b-cut-android'
export type SortMode = 'tail' | 'top'
export type ArchiveMode = 'shared_season' | 'isolated'
export type RemotePartCheckFailPolicy = 'abort' | 'use_local'

export interface AuthStatus {
  token_enabled: boolean
  authenticated: boolean
}

export interface AppRuntimeSettings {
  scan_interval_seconds: number
  file_stable_seconds: number
}

export interface BililiveSettings {
  base_url: string
  timeout_seconds: number
  path_prefix_from: string
  fail_closed_on_unreachable: boolean
}

export interface UploadSettings {
  default_cookie: string
  default_cover: string | null
  default_tid: number
  default_tid_v2: number | null
  default_copyright: 1 | 2
  default_tags: string[]
  default_source: string
  default_desc: string
  default_dynamic: string
  default_title_template: string
  default_dtime_seconds: number | null
  default_no_reprint: boolean
  default_dolby: boolean
  default_lossless_music: boolean
  default_charging_pay: boolean
  default_up_selection_reply: boolean
  default_up_close_reply: boolean
  default_up_close_danmu: boolean
  max_parts_per_video: number
  min_file_size_mb: number
  max_file_size_gib: number
  lines: string[]
  limit: number
  submit: SubmitMode | null
  file_interval_seconds: number
  rate_limit_backoff_minutes: number[]
  rate_limit_abort_streak: number
  delete_after_upload: boolean
  verify_remote_parts_before_append: boolean
  remote_part_check_fail_policy: RemotePartCheckFailPolicy
}

export interface SeasonSettings {
  check_interval_seconds: number
  default_section_title: string
  default_sort_mode: SortMode
}

export interface ReadonlyPaths {
  recordings_root: string
  db_path: string
  log_dir: string
  compatibility_path: string
  biliup_bin: string
  ffmpeg_bin: string
  cookies_dir: string
  covers_dir: string
}

export interface GlobalSettingsResponse {
  app_runtime: AppRuntimeSettings
  bililive: BililiveSettings
  upload: UploadSettings
  season: SeasonSettings
  readonly_paths: ReadonlyPaths
}

export interface RoomConfig {
  platform: string
  alias: string
  enabled: boolean
  display_name: string | null
  title_template: string | null
  cookie: string | null
  cover: string | null
  tid: number | null
  tid_v2: number | null
  copyright: 1 | 2 | null
  tags: string[] | null
  source: string | null
  desc: string | null
  dynamic: string | null
  dtime_seconds: number | null
  no_reprint: boolean | null
  dolby: boolean | null
  lossless_music: boolean | null
  charging_pay: boolean | null
  up_selection_reply: boolean | null
  up_close_reply: boolean | null
  up_close_danmu: boolean | null
  is_only_self: boolean
  max_parts_per_video: number | null
  submit: SubmitMode | null
  archive_mode: ArchiveMode | null
  season_id: number | null
  section_id: number | null
  season_name: string | null
  section_title: string | null
  sort_mode: SortMode | null
}

export interface RoomEffectiveSummary {
  display_name: string
  title_template: string
  cookie: string
  cover: string | null
  tid: number
  tid_v2: number | null
  copyright: 1 | 2
  tags: string[]
  source: string
  desc: string
  dynamic: string
  dtime_seconds: number | null
  no_reprint: boolean
  dolby: boolean
  lossless_music: boolean
  charging_pay: boolean
  up_selection_reply: boolean
  up_close_reply: boolean
  up_close_danmu: boolean
  is_only_self: boolean
  max_parts_per_video: number
  submit: SubmitMode | null
  archive_mode: ArchiveMode
  archive_scope_type: string
  archive_key: string
  has_season_target: boolean
  season_id: number | null
  section_id: number | null
  season_name: string | null
  section_title: string
  sort_mode: SortMode
}

export interface ArchiveTargetView {
  archive_key: string
  scope_type: string
  platform: string | null
  alias: string | null
  season_id: number | null
  section_id: number | null
  season_name: string | null
  section_title: string | null
  active_bvid: string | null
  part_count: number
  max_parts_per_video: number
  last_synced_at: string | null
  updated_at: string | null
  member_rooms: string[]
  cookie: string | null
}

export interface RoomDetailView {
  config: RoomConfig
  effective: RoomEffectiveSummary
  archive: ArchiveTargetView | null
}

export interface CookieAccountInfo {
  filename: string
  path: string
  size_bytes: number
  modified_at: string
  is_default: boolean
  used_by_rooms: string[]
  auth_checked: boolean
  logged_in: boolean | null
  status: string | null
  uid: number | null
  nickname: string
  level: number | null
  online_verified: boolean | null
  expires_at: string | null
  verify_note: string
  error: string | null
}

export interface QrLoginStartResponse {
  session_id: string
  qr_url: string
  expires_in: number
}

export type QrLoginPollStatus = 'pending' | 'scanned' | 'confirmed' | 'expired'

export interface QrLoginPollResponse {
  status: QrLoginPollStatus
  message: string
  account: CookieAccountInfo | null
}

export interface SmsSendResponse {
  status: 'sent' | 'recaptcha_required'
  message: string
  session_id: string | null
  recaptcha_url: string | null
}

export interface CoverItem {
  filename: string
  path: string
  preview_url: string
  size_bytes: number
  modified_at: string
}

export interface CategoryChild {
  id: number
  name: string
  desc: string
  parent_id: number
  parent_name: string
}

export interface CategoryGroup {
  id: number
  name: string
  children: CategoryChild[]
}

export interface CategoriesResponse {
  total: number
  tree: CategoryGroup[]
  items: CategoryChild[]
}

export interface SeasonSectionSummary {
  id: number
  title: string
  season_id: number
}

export interface SeasonSummary {
  id: number
  title: string
  sections: SeasonSectionSummary[]
}

export interface SeasonEpisode {
  id: number
  aid: number
  bvid: string
  title: string
}

export interface SeasonSectionDetail {
  id: number
  title: string
  season_id: number
  episodes: SeasonEpisode[]
}

export interface ArchiveListItem {
  aid: number
  bvid: string
  title: string
  cover: string
  state: number
  state_desc: string
  ctime: number
  ptime: number
}

export interface BililiveStatus {
  configured: boolean
  reachable: boolean
  base_url: string
  app_name?: string
  app_version?: string
  git_hash?: string
  total_rooms?: number
  recording_rooms?: number
  pipeline_running?: number
  pipeline_pending?: number
  pipeline_failed?: number
  message?: string
}

export interface BililiveLiveRoom {
  live_id: string
  platform: string
  host_name: string
  nick_name: string
  effective_alias: string
  listening: boolean
  recording: boolean
  is_busy_recording: boolean
  already_managed: boolean
}

export interface RuntimeStatus {
  daemon_running: boolean
  paused: boolean
  is_busy: boolean
  current_stage: string
  active_job_kind: string | null
  last_run_started_at: string | null
  last_run_finished_at: string | null
  last_run_summary: Record<string, unknown> | null
  last_error: string | null
  next_run_at: string | null
  version: string
  scan_interval_seconds: number
  rooms_total: number
  rooms_enabled: number
  failed_files_count: number
  oversize_files_count: number
  pending_seasons_count: number
  failed_seasons_count: number
}

export interface SyncActionItem {
  platform: string
  alias: string
  archive_key: string
  file_name: string
  file_path: string
  action: string
  needs_remux: boolean
  target_bvid: string | null
  planned_title: string | null
  outcome: string
  detail: string
}

export interface DryRunResponse {
  bililive_unreachable: boolean
  total_candidates: number
  warnings: string[]
  actions: SyncActionItem[]
  season_messages: string[]
  skipped_summary: Record<string, number>
}

export interface FileTaskItem {
  id: number
  file_path: string
  file_name: string
  platform: string
  alias: string
  stem_key: string
  file_size: number
  status: string
  bvid: string | null
  remuxed_path: string | null
  retry_count: number
  last_error: string | null
  created_at: string
  updated_at: string
}

export interface SeasonTaskItem {
  bvid: string
  platform: string
  alias: string
  season_id: number | null
  section_id: number | null
  season_name: string | null
  section_title: string
  sort_mode: string
  status: string
  retry_count: number
  last_checked_at: string | null
  last_error: string | null
  created_at: string
  updated_at: string
}

export interface DoctorCheckItem {
  item: string
  status: 'OK' | 'WARN' | 'FAIL'
  detail: string
}

export interface DoctorResponse {
  overall: 'OK' | 'WARN' | 'FAIL'
  checks: DoctorCheckItem[]
}

export interface LogsResponse {
  file: string | null
  total_returned: number
  lines: string[]
}
