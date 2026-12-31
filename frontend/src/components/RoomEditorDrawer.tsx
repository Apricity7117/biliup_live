import { useEffect, useMemo, useState } from 'react'
import { DownloadCloud, FolderKanban, RefreshCw, X } from 'lucide-react'
import { api } from '../api/client'
import type {
  ArchiveListItem,
  ArchiveMode,
  CategoryGroup,
  CookieAccountInfo,
  CoverItem,
  RoomConfig,
  RoomDetailView,
  SeasonEpisode,
  SeasonSummary,
  SortMode,
  UploadSettings,
} from '../api/types'
import {
  type SubmissionFieldValues,
  uploadSettingsToDefaults,
} from '../utils/submission-helpers'
import { SubmissionFormFields } from './SubmissionFormFields'

interface RoomEditorDrawerProps {
  open: boolean
  editingRoom: RoomDetailView | null
  globalUpload: UploadSettings
  cookies: CookieAccountInfo[]
  covers: CoverItem[]
  categoriesTree: CategoryGroup[]
  categoriesError: string | null
  onClose: () => void
  onSaved: () => void
  onUploadCover: (file: File) => Promise<CoverItem>
}

function emptyRoomConfig(): RoomConfig {
  return {
    platform: '抖音',
    alias: '',
    enabled: true,
    display_name: null,
    title_template: null,
    cookie: null,
    cover: null,
    tid: null,
    tid_v2: null,
    copyright: null,
    tags: null,
    source: null,
    desc: null,
    dynamic: null,
    dtime_seconds: null,
    no_reprint: null,
    dolby: null,
    lossless_music: null,
    charging_pay: null,
    up_selection_reply: null,
    up_close_reply: null,
    up_close_danmu: null,
    is_only_self: false,
    max_parts_per_video: null,
    submit: null,
    archive_mode: null,
    season_id: null,
    section_id: null,
    season_name: null,
    section_title: null,
    sort_mode: null,
  }
}

export function RoomEditorDrawer({
  open,
  editingRoom,
  globalUpload,
  cookies,
  covers,
  categoriesTree,
  categoriesError,
  onClose,
  onSaved,
  onUploadCover,
}: RoomEditorDrawerProps) {
  const [form, setForm] = useState<RoomConfig>(emptyRoomConfig())
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [seasons, setSeasons] = useState<SeasonSummary[]>([])
  const [loadingSeasons, setLoadingSeasons] = useState(false)
  const [seasonHint, setSeasonHint] = useState<string | null>(null)

  // 一键接管线上已有稿件状态
  const [discoveredEpisodes, setDiscoveredEpisodes] = useState<SeasonEpisode[]>([])
  const [discoveredVideos, setDiscoveredVideos] = useState<ArchiveListItem[]>([])
  const [loadingArchives, setLoadingArchives] = useState(false)
  const [takeoverBvid, setTakeoverBvid] = useState('')
  const [takingOver, setTakingOver] = useState(false)
  const [takeoverNotice, setTakeoverNotice] = useState<string | null>(null)

  const globalDefaults = useMemo(() => uploadSettingsToDefaults(globalUpload), [globalUpload])

  useEffect(() => {
    if (!open) return
    setForm(editingRoom ? { ...editingRoom.config } : emptyRoomConfig())
    setError(null)
    setTakeoverNotice(null)
    setTakeoverBvid(editingRoom?.archive?.active_bvid ?? '')
    setDiscoveredEpisodes([])
    setDiscoveredVideos([])
  }, [open, editingRoom])

  const effectiveCookie = form.cookie || globalUpload.default_cookie

  const loadSeasons = async () => {
    setLoadingSeasons(true)
    setSeasonHint(null)
    try {
      const list = await api.listSeasons(effectiveCookie)
      setSeasons(list)
      if (list.length === 0) {
        setSeasonHint('当前账号下未查到合集（如需新合集请先在 B 站创作中心创建后点击刷新）')
      }
    } catch (err) {
      setSeasonHint(err instanceof Error ? err.message : '拉取合集列表失败')
    } finally {
      setLoadingSeasons(false)
    }
  }

  useEffect(() => {
    if (!open) return
    void loadSeasons()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, effectiveCookie])

  const selectedSeason = useMemo(
    () => seasons.find((s) => s.id === form.season_id) ?? null,
    [seasons, form.season_id],
  )

  const hasSeasonTarget =
    !form.is_only_self && (form.section_id !== null || form.season_id !== null || Boolean(form.season_name))

  const computedArchiveKey = useMemo(() => {
    const mode: ArchiveMode = hasSeasonTarget ? form.archive_mode ?? 'shared_season' : 'isolated'
    if (mode === 'shared_season' && hasSeasonTarget) {
      if (form.section_id) return `section:${form.section_id}`
      if (form.season_id) return `season:${form.season_id}:${form.section_title || '正片'}`
      return `season_name:${form.season_name}:${form.section_title || '正片'}`
    }
    return `room:${form.platform.trim()}/${form.alias.trim()}`
  }, [form, hasSeasonTarget])

  if (!open) return null

  const submissionValues: SubmissionFieldValues = {
    title_template: form.title_template,
    tid: form.tid,
    tid_v2: form.tid_v2,
    copyright: form.copyright,
    tags: form.tags,
    source: form.source,
    desc: form.desc,
    dynamic: form.dynamic,
    cover: form.cover,
    dtime_seconds: form.dtime_seconds,
    no_reprint: form.no_reprint,
    dolby: form.dolby,
    lossless_music: form.lossless_music,
    charging_pay: form.charging_pay,
    up_selection_reply: form.up_selection_reply,
    up_close_reply: form.up_close_reply,
    up_close_danmu: form.up_close_danmu,
    max_parts_per_video: form.max_parts_per_video,
    submit: form.submit,
  }

  const handleDiscoverOnlineArchives = async () => {
    setLoadingArchives(true)
    setTakeoverNotice(null)
    try {
      if (!form.is_only_self && form.season_id) {
        const secs = await api.getSeasonSections(form.season_id, effectiveCookie)
        const targetSec = secs.find((s) => s.id === form.section_id) ?? secs[0]
        setDiscoveredEpisodes(targetSec?.episodes ?? [])
        setDiscoveredVideos([])
        if (!targetSec || targetSec.episodes.length === 0) {
          setTakeoverNotice('该合集小节内暂无已收录稿件，可留空待下个视频自动建稿')
        }
      } else {
        const page = await api.listAccountVideos(effectiveCookie, 'all')
        setDiscoveredVideos(page.archives)
        setDiscoveredEpisodes([])
        if (page.archives.length === 0) {
          setTakeoverNotice('未查到该账号近期稿件')
        }
      }
    } catch (err) {
      setTakeoverNotice(err instanceof Error ? err.message : '发现线上稿件失败')
    } finally {
      setLoadingArchives(false)
    }
  }

  const handleTakeover = async (bvidToUse: string) => {
    const cleaned = bvidToUse.trim()
    if (!cleaned) return
    setTakingOver(true)
    setTakeoverNotice(null)
    try {
      const saved = await api.takeoverArchive({
        archive_key: computedArchiveKey,
        bvid: cleaned,
        cookie: effectiveCookie,
        scope_type: computedArchiveKey.startsWith('section:') ? 'section' : 'room',
        platform: form.platform.trim(),
        alias: form.alias.trim(),
        season_id: form.season_id,
        section_id: form.section_id,
        season_name: form.season_name,
        section_title: form.section_title,
      })
      setTakeoverBvid(saved.active_bvid ?? cleaned)
      setTakeoverNotice(
        `已成功接管 ${saved.active_bvid}（归档组 ${saved.archive_key}，线上实时 ${saved.part_count} P）`,
      )
      onSaved()
    } catch (err) {
      setTakeoverNotice(err instanceof Error ? err.message : '接管稿件失败')
    } finally {
      setTakingOver(false)
    }
  }

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault()
    setSaving(true)
    setError(null)
    const payload: RoomConfig = {
      ...form,
      platform: form.platform.trim(),
      alias: form.alias.trim(),
      display_name: form.display_name?.trim() || null,
      // 私密房间自动清理合集字段，避免触发后端严格拦截
      season_id: form.is_only_self ? null : form.season_id,
      section_id: form.is_only_self ? null : form.section_id,
      season_name: form.is_only_self ? null : form.season_name,
      archive_mode: form.is_only_self ? 'isolated' : form.archive_mode,
    }
    try {
      if (editingRoom) {
        await api.updateRoom(editingRoom.config.platform, editingRoom.config.alias, payload)
      } else {
        await api.createRoom(payload)
      }
      onSaved()
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存房间配置失败')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-slate-900/40">
      <form
        onSubmit={handleSave}
        className="flex h-full w-full max-w-2xl flex-col bg-white shadow-2xl"
      >
        <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4">
          <div>
            <h2 className="text-base font-semibold text-slate-900">
              {editingRoom
                ? `编辑房间：${editingRoom.config.platform}/${editingRoom.config.alias}`
                : '新增白名单房间与合集映射'}
            </h2>
            <p className="text-xs text-slate-500">
              保存即写入 SQLite 并热生效，无需重启容器或修改 TOML。
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="flex-1 space-y-6 overflow-y-auto px-6 py-5">
          {error && (
            <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700">
              {error}
            </div>
          )}

          {/* 1. 基础房间标识 */}
          <section className="space-y-3">
            <h3 className="text-sm font-semibold text-slate-900">一、白名单目录与投稿账号</h3>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-600">直播平台 *</label>
                <input
                  type="text"
                  required
                  value={form.platform}
                  onChange={(e) => setForm({ ...form, platform: e.target.value })}
                  placeholder="抖音 / B站 / 虎牙"
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-600">录播目录别名 *</label>
                <input
                  type="text"
                  required
                  value={form.alias}
                  onChange={(e) => setForm({ ...form, alias: e.target.value })}
                  placeholder="与 bililive-go 目录名一致"
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-600">稿件显示名</label>
                <input
                  type="text"
                  value={form.display_name ?? ''}
                  onChange={(e) => setForm({ ...form, display_name: e.target.value || null })}
                  placeholder="默认同别名"
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-600">
                  投稿账号凭证（可覆写）
                </label>
                <select
                  value={form.cookie ?? ''}
                  onChange={(e) => setForm({ ...form, cookie: e.target.value || null })}
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                >
                  <option value="">继承全局默认账号</option>
                  {cookies.map((c) => (
                    <option key={c.path} value={c.path}>
                      {c.filename} {c.nickname ? `(${c.nickname})` : ''}
                    </option>
                  ))}
                </select>
              </div>

              <div className="flex items-end pb-1">
                <label className="inline-flex cursor-pointer items-center gap-2 text-sm text-slate-700">
                  <input
                    type="checkbox"
                    checked={form.enabled}
                    onChange={(e) => setForm({ ...form, enabled: e.target.checked })}
                    className="h-4 w-4 accent-indigo-600"
                  />
                  启用该房间的自动扫描与投稿
                </label>
              </div>
            </div>
          </section>

          {/* 2. 合集映射与一对一 / 多对一共享模式 */}
          <section className="space-y-3 rounded-xl border border-slate-200 bg-slate-50/70 p-4">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <FolderKanban className="h-4 w-4 text-indigo-600" />
                <h3 className="text-sm font-semibold text-slate-900">
                  二、合集映射与多别名归档模式
                </h3>
              </div>
              {!form.is_only_self && (
                <button
                  type="button"
                  disabled={loadingSeasons}
                  onClick={loadSeasons}
                  className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2.5 py-1 text-xs text-slate-700 hover:bg-slate-50"
                >
                  <RefreshCw className={`h-3 w-3 ${loadingSeasons ? 'animate-spin' : ''}`} />
                  刷新 B 站合集
                </button>
              )}
            </div>

            {form.is_only_self ? (
              <p className="text-xs text-amber-700">
                已开启「仅自己可见」，私密稿件固定按独立稿件追更且不绑定合集。
              </p>
            ) : (
              <>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div>
                    <label className="mb-1 block text-xs font-medium text-slate-600">
                      目标 B 站合集（允许留空）
                    </label>
                    <select
                      value={form.season_id ?? ''}
                      onChange={(e) => {
                        const val = e.target.value ? Number(e.target.value) : null
                        const matched = seasons.find((s) => s.id === val)
                        const defaultSec =
                          matched?.sections.find((sec) => sec.title === '正片') ??
                          matched?.sections[0] ??
                          null
                        setForm({
                          ...form,
                          season_id: val,
                          season_name: matched?.title ?? null,
                          section_id: defaultSec?.id ?? null,
                          section_title: defaultSec?.title ?? null,
                          archive_mode: val ? form.archive_mode ?? 'shared_season' : 'isolated',
                        })
                      }}
                      className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                    >
                      <option value="">不绑定合集（独立稿件追更）</option>
                      {seasons.map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.title} (#{s.id})
                        </option>
                      ))}
                      {form.season_id && !selectedSeason && (
                        <option value={form.season_id}>
                          已配置合集 #{form.season_id} {form.season_name || ''}
                        </option>
                      )}
                    </select>
                  </div>

                  <div>
                    <label className="mb-1 block text-xs font-medium text-slate-600">目标小节</label>
                    <select
                      disabled={!form.season_id}
                      value={form.section_id ?? ''}
                      onChange={(e) => {
                        const sid = e.target.value ? Number(e.target.value) : null
                        const sec = selectedSeason?.sections.find((s) => s.id === sid)
                        setForm({
                          ...form,
                          section_id: sid,
                          section_title: sec?.title ?? form.section_title,
                        })
                      }}
                      className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm disabled:bg-slate-100"
                    >
                      <option value="">自动匹配默认小节（正片）</option>
                      {(selectedSeason?.sections ?? []).map((sec) => (
                        <option key={sec.id} value={sec.id}>
                          {sec.title} (#{sec.id})
                        </option>
                      ))}
                      {form.section_id &&
                        !(selectedSeason?.sections ?? []).some((s) => s.id === form.section_id) && (
                          <option value={form.section_id}>已配置小节 #{form.section_id}</option>
                        )}
                    </select>
                  </div>
                </div>

                {seasonHint && <p className="text-xs text-slate-500">{seasonHint}</p>}

                {hasSeasonTarget && (
                  <div className="grid grid-cols-1 gap-3 pt-1 sm:grid-cols-2">
                    <div>
                      <label className="mb-1 block text-xs font-medium text-slate-600">
                        多别名同合集归档模式
                      </label>
                      <select
                        value={form.archive_mode ?? 'shared_season'}
                        onChange={(e) =>
                          setForm({ ...form, archive_mode: e.target.value as ArchiveMode })
                        }
                        className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                      >
                        <option value="shared_season">
                          同合集共享活跃稿件（默认：多别名合并追更共切新稿）
                        </option>
                        <option value="isolated">
                          各自独立活跃稿件（独立建稿但归入同一合集）
                        </option>
                      </select>
                    </div>
                    <div>
                      <label className="mb-1 block text-xs font-medium text-slate-600">
                        新稿入合集排序方式
                      </label>
                      <select
                        value={form.sort_mode ?? ''}
                        onChange={(e) =>
                          setForm({
                            ...form,
                            sort_mode: (e.target.value || null) as SortMode | null,
                          })
                        }
                        className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                      >
                        <option value="">继承全局默认</option>
                        <option value="tail">追尾追加（不重排）</option>
                        <option value="top">新稿置顶</option>
                      </select>
                    </div>
                  </div>
                )}
              </>
            )}

            {/* 线上存量稿件自动发现与一键接管 */}
            <div className="border-t border-slate-200 pt-3">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-medium text-slate-700">
                  当前归档键：<code className="rounded bg-white px-1.5 py-0.5">{computedArchiveKey}</code>
                </span>
                <button
                  type="button"
                  disabled={loadingArchives || !form.alias.trim()}
                  onClick={handleDiscoverOnlineArchives}
                  className="inline-flex items-center gap-1 rounded border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-100 disabled:opacity-50"
                >
                  <DownloadCloud className="h-3.5 w-3.5" />
                  {loadingArchives ? '发现中...' : '从线上发现已有稿件'}
                </button>
              </div>

              <div className="flex gap-2">
                <input
                  type="text"
                  value={takeoverBvid}
                  onChange={(e) => setTakeoverBvid(e.target.value)}
                  placeholder="输入已有稿件 BV 号一键接管并自动校准线上分 P 数"
                  className="flex-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs"
                />
                <button
                  type="button"
                  disabled={takingOver || !takeoverBvid.trim() || !form.alias.trim()}
                  onClick={() => handleTakeover(takeoverBvid)}
                  className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-700 disabled:opacity-50"
                >
                  {takingOver ? '接管中...' : '一键接管'}
                </button>
              </div>

              {discoveredEpisodes.length > 0 && (
                <div className="mt-2 max-h-36 space-y-1 overflow-y-auto rounded-lg border border-slate-200 bg-white p-2">
                  {discoveredEpisodes.map((ep) => (
                    <div
                      key={ep.id}
                      className="flex items-center justify-between gap-2 rounded px-2 py-1 text-xs hover:bg-slate-50"
                    >
                      <span className="truncate text-slate-700">
                        <strong className="font-mono text-indigo-700">{ep.bvid}</strong> {ep.title}
                      </span>
                      <button
                        type="button"
                        onClick={() => handleTakeover(ep.bvid)}
                        className="shrink-0 rounded bg-indigo-50 px-2 py-0.5 font-medium text-indigo-700 hover:bg-indigo-100"
                      >
                        认领接管
                      </button>
                    </div>
                  ))}
                </div>
              )}

              {discoveredVideos.length > 0 && (
                <div className="mt-2 max-h-36 space-y-1 overflow-y-auto rounded-lg border border-slate-200 bg-white p-2">
                  {discoveredVideos.map((v) => (
                    <div
                      key={v.bvid}
                      className="flex items-center justify-between gap-2 rounded px-2 py-1 text-xs hover:bg-slate-50"
                    >
                      <span className="truncate text-slate-700">
                        <strong className="font-mono text-indigo-700">{v.bvid}</strong> {v.title}（
                        {v.state_desc}）
                      </span>
                      <button
                        type="button"
                        onClick={() => handleTakeover(v.bvid)}
                        className="shrink-0 rounded bg-indigo-50 px-2 py-0.5 font-medium text-indigo-700 hover:bg-indigo-100"
                      >
                        认领接管
                      </button>
                    </div>
                  ))}
                </div>
              )}

              {takeoverNotice && (
                <p className="mt-1.5 text-xs text-indigo-700">{takeoverNotice}</p>
              )}
            </div>
          </section>

          {/* 3. 投稿参数覆写表单（参考 biliup） */}
          <section className="space-y-3">
            <h3 className="text-sm font-semibold text-slate-900">三、投稿参数（可继承全局或单独覆写）</h3>
            <SubmissionFormFields
              mode="room"
              values={submissionValues}
              globalDefaults={globalDefaults}
              onChange={(next) => setForm({ ...form, ...next })}
              previewContext={{
                platform: form.platform || '抖音',
                alias: form.alias || '示例主播',
                display_name: form.display_name || form.alias || '示例主播',
              }}
              categoriesTree={categoriesTree}
              categoriesError={categoriesError}
              covers={covers}
              onUploadCover={onUploadCover}
              onRecommendTags={(title, tid) =>
                api.recommendTags(title, tid, effectiveCookie).then((r) => r.tags)
              }
              isOnlySelf={form.is_only_self}
              onChangeOnlySelf={(val) =>
                setForm({
                  ...form,
                  is_only_self: val,
                  ...(val
                    ? { season_id: null, section_id: null, season_name: null, archive_mode: 'isolated' as const }
                    : {}),
                })
              }
            />
          </section>
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-slate-200 px-6 py-4">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
          >
            取消
          </button>
          <button
            type="submit"
            disabled={saving || !form.platform.trim() || !form.alias.trim()}
            className="rounded-lg bg-indigo-600 px-5 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {saving ? '保存中...' : '保存并热生效'}
          </button>
        </div>
      </form>
    </div>
  )
}
