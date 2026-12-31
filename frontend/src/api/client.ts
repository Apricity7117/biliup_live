import type {
  ArchiveListItem,
  ArchiveTargetView,
  AuthStatus,
  BililiveLiveRoom,
  BililiveStatus,
  CategoriesResponse,
  CookieAccountInfo,
  CoverItem,
  DoctorResponse,
  DryRunResponse,
  FileTaskItem,
  GlobalSettingsResponse,
  LogsResponse,
  QrLoginPollResponse,
  QrLoginStartResponse,
  RoomConfig,
  RoomDetailView,
  RuntimeStatus,
  SeasonSectionDetail,
  SeasonSummary,
  SeasonTaskItem,
  SmsSendResponse,
} from './types'

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    credentials: 'same-origin',
    ...init,
    headers: {
      ...(init?.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
      ...(init?.headers ?? {}),
    },
  })
  if (!resp.ok) {
    let detail = `请求失败 (${resp.status})`
    try {
      const body = await resp.json()
      if (typeof body?.detail === 'string') {
        detail = body.detail
      } else if (Array.isArray(body?.detail)) {
        detail = body.detail.map((d: { msg?: string }) => d.msg ?? JSON.stringify(d)).join('；')
      }
    } catch {
      const text = await resp.text().catch(() => '')
      if (text) detail = text
    }
    throw new ApiError(resp.status, detail)
  }
  return (await resp.json()) as T
}

export const api = {
  // 鉴权
  getAuthStatus: () => requestJson<AuthStatus>('/api/v1/auth/status'),
  login: (token: string) =>
    requestJson<AuthStatus>('/api/v1/auth/login', {
      method: 'POST',
      body: JSON.stringify({ token }),
    }),
  logout: () => requestJson<AuthStatus>('/api/v1/auth/logout', { method: 'POST' }),

  // 运行态与调度
  getRuntimeStatus: () => requestJson<RuntimeStatus>('/api/v1/runtime/status'),
  pauseDaemon: () => requestJson<RuntimeStatus>('/api/v1/runtime/pause', { method: 'POST' }),
  resumeDaemon: () => requestJson<RuntimeStatus>('/api/v1/runtime/resume', { method: 'POST' }),
  runDryRun: (aliasFilter?: string, includeFailed = false) =>
    requestJson<DryRunResponse>('/api/v1/runtime/dry-run', {
      method: 'POST',
      body: JSON.stringify({
        alias_filter: aliasFilter || null,
        include_failed: includeFailed,
      }),
    }),
  triggerSync: (params: {
    alias_filter?: string | null
    include_failed?: boolean
    force_season_check?: boolean
    async_mode?: boolean
  }) =>
    requestJson<{ started: boolean; async: boolean }>('/api/v1/runtime/sync', {
      method: 'POST',
      body: JSON.stringify({ async_mode: true, ...params }),
    }),

  // 全局配置与备份
  getSettings: () => requestJson<GlobalSettingsResponse>('/api/v1/settings'),
  updateSettings: (payload: Partial<Omit<GlobalSettingsResponse, 'readonly_paths'>>) =>
    requestJson<GlobalSettingsResponse>('/api/v1/settings', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  exportSettingsText: async (format: 'json' | 'toml') => {
    const resp = await fetch(`/api/v1/settings/export?format=${format}`, {
      credentials: 'same-origin',
    })
    if (!resp.ok) throw new ApiError(resp.status, '导出配置失败')
    return resp.text()
  },
  importSettings: (format: 'json' | 'toml', content: string) =>
    requestJson<GlobalSettingsResponse>('/api/v1/settings/import', {
      method: 'POST',
      body: JSON.stringify({ format, content }),
    }),

  // 凭证与封面
  listCookies: (check: 'none' | 'offline' | 'online' = 'none') =>
    requestJson<CookieAccountInfo[]>(`/api/v1/cookies?check=${check}`),
  uploadCookie: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return requestJson<CookieAccountInfo>('/api/v1/cookies/upload', {
      method: 'POST',
      body: form,
    })
  },
  checkCookieStatus: (cookie: string, offline = false) =>
    requestJson<CookieAccountInfo>('/api/v1/cookies/status', {
      method: 'POST',
      body: JSON.stringify({ cookie, offline }),
    }),
  refreshCookie: (cookie: string) =>
    requestJson<{ ok: boolean; filename: string }>('/api/v1/cookies/refresh', {
      method: 'POST',
      body: JSON.stringify({ cookie }),
    }),
  startQrLogin: (signal?: AbortSignal) =>
    requestJson<QrLoginStartResponse>('/api/v1/cookies/login/qrcode/start', {
      method: 'POST',
      signal,
    }),
  pollQrLogin: (
    payload: {
      session_id: string
      filename?: string | null
      set_as_default?: boolean
    },
    signal?: AbortSignal,
  ) =>
    requestJson<QrLoginPollResponse>('/api/v1/cookies/login/qrcode/poll', {
      method: 'POST',
      body: JSON.stringify(payload),
      signal,
    }),
  loginByWebCookies: (payload: {
    sessdata?: string | null
    bili_jct?: string | null
    raw_cookie?: string | null
    filename?: string | null
    set_as_default?: boolean
  }) =>
    requestJson<CookieAccountInfo>('/api/v1/cookies/login/web-cookies', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  sendSmsLoginCode: (phone: string, countryCode = 86) =>
    requestJson<SmsSendResponse>('/api/v1/cookies/login/sms/send', {
      method: 'POST',
      body: JSON.stringify({ phone, country_code: countryCode }),
    }),
  verifySmsLogin: (payload: {
    session_id: string
    code: string
    filename?: string | null
    set_as_default?: boolean
  }) =>
    requestJson<CookieAccountInfo>('/api/v1/cookies/login/sms/verify', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listCovers: () => requestJson<CoverItem[]>('/api/v1/covers'),
  uploadCover: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return requestJson<CoverItem>('/api/v1/covers/upload', {
      method: 'POST',
      body: form,
    })
  },

  // 房间管理
  listRooms: () => requestJson<RoomDetailView[]>('/api/v1/rooms'),
  createRoom: (room: RoomConfig) =>
    requestJson<RoomDetailView>('/api/v1/rooms', {
      method: 'POST',
      body: JSON.stringify(room),
    }),
  updateRoom: (platform: string, alias: string, room: RoomConfig) =>
    requestJson<RoomDetailView>(
      `/api/v1/rooms/${encodeURIComponent(platform)}/${encodeURIComponent(alias)}`,
      {
        method: 'PUT',
        body: JSON.stringify(room),
      },
    ),
  deleteRoom: (platform: string, alias: string) =>
    requestJson<{ deleted: boolean }>(
      `/api/v1/rooms/${encodeURIComponent(platform)}/${encodeURIComponent(alias)}`,
      { method: 'DELETE' },
    ),
  importBililiveRooms: (items: { platform: string; alias: string; display_name?: string }[]) =>
    requestJson<{ added: string[]; skipped: string[]; total_rooms: number }>(
      '/api/v1/rooms/import-bililive',
      {
        method: 'POST',
        body: JSON.stringify({ items }),
      },
    ),

  // 活跃稿件归档管理
  listArchives: () => requestJson<ArchiveTargetView[]>('/api/v1/archives'),
  takeoverArchive: (payload: {
    archive_key: string
    bvid: string
    part_count?: number | null
    cookie?: string | null
    scope_type?: string | null
    platform?: string | null
    alias?: string | null
    season_id?: number | null
    section_id?: number | null
    season_name?: string | null
    section_title?: string | null
  }) =>
    requestJson<ArchiveTargetView>('/api/v1/archives/takeover', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  calibrateArchives: (archiveKey?: string) =>
    requestJson<{
      updated: { archive_key: string; bvid: string; old_parts: number; new_parts: number }[]
      errors: { archive_key: string; error: string }[]
    }>('/api/v1/archives/calibrate', {
      method: 'POST',
      body: JSON.stringify({ archive_key: archiveKey ?? null }),
    }),
  resetArchive: (archiveKey: string) =>
    requestJson<{ reset: boolean }>('/api/v1/archives/reset', {
      method: 'POST',
      body: JSON.stringify({ archive_key: archiveKey }),
    }),

  // 内置 biliup 与 bililive-go 代理
  getCategories: (cookie?: string) =>
    requestJson<CategoriesResponse>(
      `/api/v1/biliup/categories${cookie ? `?cookie=${encodeURIComponent(cookie)}` : ''}`,
    ),
  recommendTags: (title: string, tid: number, cookie?: string) =>
    requestJson<{ tags: string[] }>('/api/v1/biliup/recommend-tags', {
      method: 'POST',
      body: JSON.stringify({ title, tid, cookie: cookie || null }),
    }),
  listSeasons: (cookie?: string) =>
    requestJson<SeasonSummary[]>(
      `/api/v1/biliup/seasons${cookie ? `?cookie=${encodeURIComponent(cookie)}` : ''}`,
    ),
  getSeasonSections: (seasonId: number, cookie?: string) =>
    requestJson<SeasonSectionDetail[]>(
      `/api/v1/biliup/seasons/${seasonId}/sections${cookie ? `?cookie=${encodeURIComponent(cookie)}` : ''}`,
    ),
  listAccountVideos: (cookie?: string, status = 'all') =>
    requestJson<{ total: number; total_pages: number; archives: ArchiveListItem[] }>(
      `/api/v1/biliup/videos?status=${status}&from_page=1&max_pages=2${
        cookie ? `&cookie=${encodeURIComponent(cookie)}` : ''
      }`,
    ),
  getBililiveStatus: () => requestJson<BililiveStatus>('/api/v1/bililive/status'),
  listBililiveLives: () => requestJson<BililiveLiveRoom[]>('/api/v1/bililive/lives'),
  testBililiveConnection: (baseUrl: string, timeoutSeconds = 10) =>
    requestJson<{
      reachable: boolean
      app_version?: string
      pipeline_running?: number
      pipeline_pending?: number
      message?: string
    }>('/api/v1/bililive/test', {
      method: 'POST',
      body: JSON.stringify({ base_url: baseUrl, timeout_seconds: timeoutSeconds }),
    }),

  // 任务队列、自检与日志
  listFileTasks: (params?: { status?: string; platform?: string; alias?: string; limit?: number }) => {
    const q = new URLSearchParams()
    if (params?.status) q.set('status', params.status)
    if (params?.platform) q.set('platform', params.platform)
    if (params?.alias) q.set('alias', params.alias)
    if (params?.limit) q.set('limit', String(params.limit))
    const qs = q.toString()
    return requestJson<FileTaskItem[]>(`/api/v1/tasks/files${qs ? `?${qs}` : ''}`)
  },
  retryFailedFiles: (payload?: { task_id?: number; platform?: string; alias?: string }) =>
    requestJson<{ reset_count: number }>('/api/v1/tasks/files/retry-failed', {
      method: 'POST',
      body: JSON.stringify(payload ?? {}),
    }),
  listSeasonTasks: (status?: string) =>
    requestJson<SeasonTaskItem[]>(
      `/api/v1/tasks/seasons${status ? `?status=${encodeURIComponent(status)}` : ''}`,
    ),
  checkSeasonTasks: () =>
    requestJson<{
      checked: number
      added: number
      sorted_top: number
      still_pending: number
      failed: number
      messages: string[]
    }>('/api/v1/tasks/seasons/check', { method: 'POST' }),
  retrySeasonTask: (bvid: string) =>
    requestJson<SeasonTaskItem>(`/api/v1/tasks/seasons/${encodeURIComponent(bvid)}/retry`, {
      method: 'POST',
    }),
  runDoctor: () => requestJson<DoctorResponse>('/api/v1/system/doctor'),
  getLogs: (params?: { level?: string; keyword?: string; limit?: number }) => {
    const q = new URLSearchParams()
    if (params?.level) q.set('level', params.level)
    if (params?.keyword) q.set('keyword', params.keyword)
    if (params?.limit) q.set('limit', String(params.limit))
    const qs = q.toString()
    return requestJson<LogsResponse>(`/api/v1/system/logs${qs ? `?${qs}` : ''}`)
  },
}
