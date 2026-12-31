import { useMemo, useState } from 'react'
import {
  Download,
  Edit3,
  Eye,
  FolderKanban,
  LayoutGrid,
  Plus,
  RefreshCw,
  RotateCcw,
  Table2,
  Trash2,
} from 'lucide-react'
import { api } from '../api/client'
import type {
  BililiveLiveRoom,
  CategoryGroup,
  CookieAccountInfo,
  CoverItem,
  RoomDetailView,
  UploadSettings,
} from '../api/types'
import { RoomEditorDrawer } from '../components/RoomEditorDrawer'

interface RoomsPageProps {
  rooms: RoomDetailView[]
  globalUpload: UploadSettings
  cookies: CookieAccountInfo[]
  covers: CoverItem[]
  categoriesTree: CategoryGroup[]
  categoriesError: string | null
  onRefresh: () => void
  onUploadCover: (file: File) => Promise<CoverItem>
  onOpenDryRunForRoom: (aliasKey: string) => void
}

export function RoomsPage({
  rooms,
  globalUpload,
  cookies,
  covers,
  categoriesTree,
  categoriesError,
  onRefresh,
  onUploadCover,
  onOpenDryRunForRoom,
}: RoomsPageProps) {
  const [viewMode, setViewMode] = useState<'grouped' | 'table'>('grouped')
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [editingRoom, setEditingRoom] = useState<RoomDetailView | null>(null)
  const [busyKey, setBusyKey] = useState<string | null>(null)
  const [toast, setToast] = useState<string | null>(null)

  // 从 bililive-go 导入向导
  const [importOpen, setImportOpen] = useState(false)
  const [liveRooms, setLiveRooms] = useState<BililiveLiveRoom[]>([])
  const [selectedImport, setSelectedImport] = useState<Set<string>>(new Set())
  const [loadingLives, setLoadingLives] = useState(false)
  const [importing, setImporting] = useState(false)
  const [importError, setImportError] = useState<string | null>(null)

  // 按归档键与合集分组
  const groupedSections = useMemo(() => {
    const map = new Map<
      string,
      {
        groupKey: string
        title: string
        subtitle: string
        isShared: boolean
        isPrivateOrNoSeason: boolean
        items: RoomDetailView[]
      }
    >()

    for (const r of rooms) {
      const eff = r.effective
      const hasSeason = eff.has_season_target
      const groupKey = hasSeason
        ? `season:${eff.section_id ?? eff.season_id ?? eff.season_name}`
        : eff.is_only_self
          ? '__private__'
          : '__no_season__'

      if (!map.has(groupKey)) {
        const title = hasSeason
          ? eff.season_name
            ? `合集：${eff.season_name} / ${eff.section_title}`
            : `合集小节 #${eff.section_id ?? eff.season_id}`
          : eff.is_only_self
            ? '仅自己可见（私密独立存档）'
            : '未绑定合集（独立稿件追更）'
        const subtitle = hasSeason
          ? eff.archive_mode === 'shared_season'
            ? '多别名同合集默认共享活跃稿件'
            : '同合集独立活跃稿件'
          : '不进入异步合集队列'
        map.set(groupKey, {
          groupKey,
          title,
          subtitle,
          isShared: hasSeason && eff.archive_mode === 'shared_season',
          isPrivateOrNoSeason: !hasSeason,
          items: [],
        })
      }
      map.get(groupKey)!.items.push(r)
    }
    return Array.from(map.values())
  }, [rooms])

  const openImportWizard = async () => {
    setImportOpen(true)
    setLoadingLives(true)
    setImportError(null)
    setSelectedImport(new Set())
    try {
      const list = await api.listBililiveLives()
      setLiveRooms(list)
      const defaults = new Set<string>()
      for (const item of list) {
        if (!item.already_managed) {
          defaults.add(`${item.platform}/${item.effective_alias}`)
        }
      }
      setSelectedImport(defaults)
    } catch (err) {
      setImportError(err instanceof Error ? err.message : '拉取 bililive-go 直播间列表失败')
    } finally {
      setLoadingLives(false)
    }
  }

  const handleConfirmImport = async () => {
    const items = liveRooms
      .filter((r) => selectedImport.has(`${r.platform}/${r.effective_alias}`))
      .map((r) => ({
        platform: r.platform,
        alias: r.effective_alias,
        display_name: r.effective_alias,
      }))
    if (items.length === 0) return
    setImporting(true)
    try {
      const res = await api.importBililiveRooms(items)
      setToast(`已导入 ${res.added.length} 个新房间（跳过已存在 ${res.skipped.length} 个）`)
      setImportOpen(false)
      onRefresh()
    } catch (err) {
      setImportError(err instanceof Error ? err.message : '导入失败')
    } finally {
      setImporting(false)
    }
  }

  const handleDeleteRoom = async (room: RoomDetailView) => {
    const key = `${room.config.platform}/${room.config.alias}`
    if (!window.confirm(`确认从白名单移除房间「${key}」吗？（不会删除本地录播与历史记录）`)) {
      return
    }
    setBusyKey(key)
    try {
      await api.deleteRoom(room.config.platform, room.config.alias)
      setToast(`已移除房间 ${key}`)
      onRefresh()
    } finally {
      setBusyKey(null)
    }
  }

  const handleCalibrate = async (archiveKey: string) => {
    setBusyKey(archiveKey)
    try {
      const res = await api.calibrateArchives(archiveKey)
      if (res.errors.length > 0) {
        setToast(`校准失败：${res.errors[0].error}`)
      } else if (res.updated.length > 0) {
        const u = res.updated[0]
        setToast(`已校准 ${u.bvid}：${u.old_parts} P -> ${u.new_parts} P`)
      } else {
        setToast('该归档组尚未绑定活跃稿件')
      }
      onRefresh()
    } finally {
      setBusyKey(null)
    }
  }

  const handleResetArchive = async (archiveKey: string) => {
    if (!window.confirm(`确认重置归档组「${archiveKey}」的活跃稿件锚点吗？下个视频将新开稿件。`)) {
      return
    }
    setBusyKey(archiveKey)
    try {
      await api.resetArchive(archiveKey)
      setToast(`已清空归档组 ${archiveKey} 活跃稿件锚点`)
      onRefresh()
    } finally {
      setBusyKey(null)
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-slate-900">房间白名单与合集映射</h1>
          <p className="text-xs text-slate-500">
            支持一对一、多对一合集归档（默认同合集共享活跃稿件，可按房间切换独立稿件），私密或无合集房间允许留空。
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-lg border border-slate-200 bg-white p-0.5">
            <button
              type="button"
              onClick={() => setViewMode('grouped')}
              className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1.5 text-xs font-medium ${
                viewMode === 'grouped' ? 'bg-slate-900 text-white' : 'text-slate-600 hover:bg-slate-50'
              }`}
            >
              <LayoutGrid className="h-3.5 w-3.5" />
              合集分组视图
            </button>
            <button
              type="button"
              onClick={() => setViewMode('table')}
              className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1.5 text-xs font-medium ${
                viewMode === 'table' ? 'bg-slate-900 text-white' : 'text-slate-600 hover:bg-slate-50'
              }`}
            >
              <Table2 className="h-3.5 w-3.5" />
              房间表格视图
            </button>
          </div>

          <button
            type="button"
            onClick={openImportWizard}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <Download className="h-3.5 w-3.5" />
            从录播服务导入
          </button>

          <button
            type="button"
            onClick={() => {
              setEditingRoom(null)
              setDrawerOpen(true)
            }}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-700"
          >
            <Plus className="h-4 w-4" />
            新增白名单房间
          </button>
        </div>
      </div>

      {toast && (
        <div className="flex items-center justify-between rounded-lg border border-indigo-200 bg-indigo-50 px-3.5 py-2 text-xs text-indigo-800">
          <span>{toast}</span>
          <button type="button" onClick={() => setToast(null)} className="text-indigo-500 hover:text-indigo-800">
            关闭
          </button>
        </div>
      )}

      {rooms.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-300 bg-white py-14 text-center">
          <FolderKanban className="mx-auto mb-2 h-8 w-8 text-slate-300" />
          <p className="text-sm font-medium text-slate-700">当前尚无白名单房间</p>
          <p className="mt-1 text-xs text-slate-500">
            可点击「从录播服务导入」一键拉取 bililive-go 直播间，或手动新增白名单房间。
          </p>
        </div>
      ) : viewMode === 'grouped' ? (
        <div className="space-y-4">
          {groupedSections.map((group) => {
            // 汇总该组内的活跃归档锚点（共享模式下只有 1 个，独立模式下每个房间 1 个）
            const uniqueArchives = new Map(
              group.items
                .filter((it) => it.archive)
                .map((it) => [it.archive!.archive_key, it.archive!]),
            )

            return (
              <div
                key={group.groupKey}
                className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs"
              >
                <div className="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <h2 className="text-sm font-semibold text-slate-900">{group.title}</h2>
                      <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-600">
                        {group.items.length} 个别名
                      </span>
                    </div>
                    <p className="text-xs text-slate-500">{group.subtitle}</p>
                  </div>
                </div>

                {/* 活跃稿件进度条区域 */}
                <div className="mb-3 grid grid-cols-1 gap-2.5 md:grid-cols-2">
                  {Array.from(uniqueArchives.values()).map((arc) => {
                    const pct = Math.min(
                      100,
                      Math.round((arc.part_count / Math.max(1, arc.max_parts_per_video)) * 100),
                    )
                    return (
                      <div
                        key={arc.archive_key}
                        className="rounded-xl border border-slate-200 bg-slate-50/80 p-3"
                      >
                        <div className="mb-1.5 flex items-center justify-between gap-2 text-xs">
                          <span className="font-mono font-medium text-slate-800">
                            {arc.active_bvid || '尚未建稿（下个视频自动新开）'}
                          </span>
                          <div className="flex items-center gap-1.5">
                            <span className="font-semibold text-indigo-700">
                              {arc.part_count} / {arc.max_parts_per_video} P
                            </span>
                            {arc.active_bvid && (
                              <>
                                <button
                                  type="button"
                                  disabled={busyKey === arc.archive_key}
                                  onClick={() => handleCalibrate(arc.archive_key)}
                                  title="线上校准分 P 数"
                                  className="rounded p-1 text-slate-500 hover:bg-white hover:text-indigo-600"
                                >
                                  <RefreshCw
                                    className={`h-3.5 w-3.5 ${
                                      busyKey === arc.archive_key ? 'animate-spin' : ''
                                    }`}
                                  />
                                </button>
                                <button
                                  type="button"
                                  disabled={busyKey === arc.archive_key}
                                  onClick={() => handleResetArchive(arc.archive_key)}
                                  title="清空锚点（下个视频开新稿）"
                                  className="rounded p-1 text-slate-500 hover:bg-white hover:text-rose-600"
                                >
                                  <RotateCcw className="h-3.5 w-3.5" />
                                </button>
                              </>
                            )}
                          </div>
                        </div>
                        <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-200">
                          <div
                            className={`h-full rounded-full ${
                              pct >= 90 ? 'bg-amber-500' : 'bg-indigo-600'
                            }`}
                            style={{ width: `${pct}%` }}
                          />
                        </div>
                        <div className="mt-1.5 flex items-center justify-between text-[11px] text-slate-500">
                          <span>归档键：{arc.archive_key}</span>
                          <span>成员：{arc.member_rooms.join('、')}</span>
                        </div>
                      </div>
                    )
                  })}
                </div>

                {/* 成员房间卡片 */}
                <div className="divide-y divide-slate-100 rounded-xl border border-slate-100">
                  {group.items.map((room) => {
                    const key = `${room.config.platform}/${room.config.alias}`
                    return (
                      <div
                        key={key}
                        className="flex flex-wrap items-center justify-between gap-3 px-3.5 py-2.5 text-sm hover:bg-slate-50/70"
                      >
                        <div className="min-w-0 space-y-0.5">
                          <div className="flex flex-wrap items-center gap-2">
                            <span
                              className={`h-2 w-2 rounded-full ${
                                room.config.enabled ? 'bg-emerald-500' : 'bg-slate-300'
                              }`}
                            />
                            <span className="font-medium text-slate-900">{key}</span>
                            {room.effective.display_name !== room.config.alias && (
                              <span className="text-xs text-slate-500">
                                显示名：{room.effective.display_name}
                              </span>
                            )}
                            <span
                              className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${
                                room.effective.archive_mode === 'shared_season'
                                  ? 'bg-indigo-50 text-indigo-700'
                                  : 'bg-slate-100 text-slate-600'
                              }`}
                            >
                              {room.effective.archive_mode === 'shared_season'
                                ? '共享活跃稿件'
                                : '独立稿件'}
                            </span>
                            {room.effective.is_only_self && (
                              <span className="rounded bg-amber-50 px-1.5 py-0.5 text-[11px] font-medium text-amber-700">
                                仅自己可见
                              </span>
                            )}
                          </div>
                          <div className="flex flex-wrap gap-3 text-xs text-slate-500">
                            <span>分区 ID：{room.effective.tid}</span>
                            <span>标签：{room.effective.tags.slice(0, 4).join(' / ')}</span>
                            <span>排序：{room.effective.sort_mode === 'top' ? '新稿置顶' : '追尾'}</span>
                          </div>
                        </div>

                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => onOpenDryRunForRoom(key)}
                            className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2.5 py-1 text-xs text-slate-600 hover:bg-slate-100"
                          >
                            <Eye className="h-3.5 w-3.5" />
                            演练
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              setEditingRoom(room)
                              setDrawerOpen(true)
                            }}
                            className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2.5 py-1 text-xs text-slate-700 hover:bg-slate-100"
                          >
                            <Edit3 className="h-3.5 w-3.5" />
                            编辑
                          </button>
                          <button
                            type="button"
                            disabled={busyKey === key}
                            onClick={() => handleDeleteRoom(room)}
                            className="inline-flex items-center gap-1 rounded-md border border-rose-200 px-2 py-1 text-xs text-rose-600 hover:bg-rose-50"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                    )
                  })}
                </div>
              </div>
            )
          })}
        </div>
      ) : (
        <div className="overflow-x-auto rounded-2xl border border-slate-200 bg-white">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-slate-600">
              <tr>
                <th className="px-4 py-3">平台 / 别名</th>
                <th className="px-4 py-3">状态</th>
                <th className="px-4 py-3">合集与归档模式</th>
                <th className="px-4 py-3">当前活跃稿件</th>
                <th className="px-4 py-3">分 P 进度</th>
                <th className="px-4 py-3 text-right">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {rooms.map((room) => {
                const key = `${room.config.platform}/${room.config.alias}`
                return (
                  <tr key={key} className="hover:bg-slate-50/70">
                    <td className="px-4 py-3 font-medium text-slate-900">
                      {key}
                      <div className="text-[11px] font-normal text-slate-500">
                        {room.effective.display_name}
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      <span
                        className={`rounded-full px-2 py-0.5 font-medium ${
                          room.config.enabled
                            ? 'bg-emerald-50 text-emerald-700'
                            : 'bg-slate-100 text-slate-500'
                        }`}
                      >
                        {room.config.enabled ? '已启用' : '已停用'}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-slate-600">
                      {room.effective.is_only_self
                        ? '仅自己可见（无合集）'
                        : room.effective.has_season_target
                          ? `${room.effective.season_name || `#${room.effective.section_id}`}（${
                              room.effective.archive_mode === 'shared_season' ? '共享' : '独立'
                            }）`
                          : '未绑定合集（独立）'}
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-700">
                      {room.archive?.active_bvid || '-'}
                    </td>
                    <td className="px-4 py-3 font-medium text-indigo-700">
                      {room.archive?.part_count ?? 0} / {room.effective.max_parts_per_video}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <div className="inline-flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => {
                            setEditingRoom(room)
                            setDrawerOpen(true)
                          }}
                          className="rounded border border-slate-200 px-2.5 py-1 text-slate-700 hover:bg-slate-100"
                        >
                          编辑
                        </button>
                        <button
                          type="button"
                          onClick={() => handleDeleteRoom(room)}
                          className="rounded border border-rose-200 px-2 py-1 text-rose-600 hover:bg-rose-50"
                        >
                          删除
                        </button>
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* 房间新增/编辑抽屉 */}
      <RoomEditorDrawer
        open={drawerOpen}
        editingRoom={editingRoom}
        globalUpload={globalUpload}
        cookies={cookies}
        covers={covers}
        categoriesTree={categoriesTree}
        categoriesError={categoriesError}
        onClose={() => setDrawerOpen(false)}
        onSaved={onRefresh}
        onUploadCover={onUploadCover}
      />

      {/* 从 bililive-go 导入房间弹窗 */}
      {importOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
          <div className="flex max-h-[80vh] w-full max-w-2xl flex-col rounded-2xl bg-white shadow-xl">
            <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
              <div>
                <h2 className="text-base font-semibold text-slate-900">从录播服务一键导入白名单</h2>
                <p className="text-xs text-slate-500">
                  自动拉取 bililive-go 全部直播间并标注纳管状态，已存在的房间会自动跳过。
                </p>
              </div>
              <button
                type="button"
                onClick={() => setImportOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100"
              >
                关闭
              </button>
            </div>
            <div className="flex-1 overflow-y-auto p-5">
              {loadingLives ? (
                <p className="py-8 text-center text-sm text-slate-500">正在连接 bililive-go...</p>
              ) : importError ? (
                <p className="rounded-lg bg-rose-50 p-3 text-sm text-rose-700">{importError}</p>
              ) : liveRooms.length === 0 ? (
                <p className="py-8 text-center text-sm text-slate-500">未发现任何直播间。</p>
              ) : (
                <div className="divide-y divide-slate-100 rounded-xl border border-slate-200">
                  {liveRooms.map((item) => {
                    const key = `${item.platform}/${item.effective_alias}`
                    const checked = selectedImport.has(key)
                    return (
                      <label
                        key={item.live_id || key}
                        className="flex cursor-pointer items-center justify-between gap-3 px-3.5 py-2.5 text-sm hover:bg-slate-50"
                      >
                        <div className="flex items-center gap-3">
                          <input
                            type="checkbox"
                            disabled={item.already_managed}
                            checked={checked}
                            onChange={(e) => {
                              const next = new Set(selectedImport)
                              if (e.target.checked) next.add(key)
                              else next.delete(key)
                              setSelectedImport(next)
                            }}
                            className="h-4 w-4 accent-indigo-600"
                          />
                          <div>
                            <div className="font-medium text-slate-900">{key}</div>
                            {item.host_name && item.host_name !== item.effective_alias && (
                              <div className="text-xs text-slate-500">主播原名：{item.host_name}</div>
                            )}
                          </div>
                        </div>
                        <div className="flex items-center gap-2 text-xs">
                          {item.is_busy_recording && (
                            <span className="rounded bg-rose-50 px-2 py-0.5 text-rose-600">录制中</span>
                          )}
                          <span
                            className={`rounded px-2 py-0.5 ${
                              item.already_managed
                                ? 'bg-emerald-50 text-emerald-700'
                                : 'bg-slate-100 text-slate-600'
                            }`}
                          >
                            {item.already_managed ? '已纳管' : '未纳管'}
                          </span>
                        </div>
                      </label>
                    )
                  })}
                </div>
              )}
            </div>
            <div className="flex items-center justify-between border-t border-slate-200 px-5 py-3">
              <span className="text-xs text-slate-500">已选择 {selectedImport.size} 个待导入房间</span>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => setImportOpen(false)}
                  className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700"
                >
                  取消
                </button>
                <button
                  type="button"
                  disabled={importing || selectedImport.size === 0}
                  onClick={handleConfirmImport}
                  className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
                >
                  {importing ? '导入中...' : '确认导入选中房间'}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
