import { useState } from 'react'
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  FolderKanban,
  Radio,
  RefreshCw,
  ShieldAlert,
} from 'lucide-react'
import { api } from '../api/client'
import type { ArchiveTargetView, BililiveStatus, CookieAccountInfo, RuntimeStatus } from '../api/types'

interface OverviewPageProps {
  runtime: RuntimeStatus | null
  bililive: BililiveStatus | null
  archives: ArchiveTargetView[]
  cookies: CookieAccountInfo[]
  onRefresh: () => void
  onNavigate: (tab: 'rooms' | 'settings' | 'tasks' | 'system') => void
}

export function OverviewPage({
  runtime,
  bililive,
  archives,
  cookies,
  onRefresh,
  onNavigate,
}: OverviewPageProps) {
  const [calibrating, setCalibrating] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)

  const handleCalibrateAll = async () => {
    setCalibrating(true)
    setNotice(null)
    try {
      const res = await api.calibrateArchives()
      setNotice(
        `已完成线上校准：更新 ${res.updated.length} 个归档组${
          res.errors.length > 0 ? `，失败 ${res.errors.length} 个` : ''
        }`,
      )
      onRefresh()
    } finally {
      setCalibrating(false)
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-slate-900">运维总览看板</h1>
          <p className="text-xs text-slate-500">
            实时掌握录播探活、单飞投稿调度、活跃稿件分 P 进度与异常告警。
          </p>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          刷新数据
        </button>
      </div>

      {/* 顶部核心指标卡片 */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-2xl border border-slate-200 bg-white p-4">
          <div className="flex items-center justify-between text-xs text-slate-500">
            <span>白名单启用房间</span>
            <FolderKanban className="h-4 w-4 text-indigo-500" />
          </div>
          <div className="mt-2 text-2xl font-bold text-slate-900">
            {runtime?.rooms_enabled ?? 0}{' '}
            <span className="text-sm font-normal text-slate-400">/ {runtime?.rooms_total ?? 0}</span>
          </div>
          <button
            type="button"
            onClick={() => onNavigate('rooms')}
            className="mt-2 text-xs text-indigo-600 hover:underline"
          >
            管理房间与合集映射 →
          </button>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-4">
          <div className="flex items-center justify-between text-xs text-slate-500">
            <span>bililive-go 录播状态</span>
            <Radio
              className={`h-4 w-4 ${bililive?.reachable ? 'text-emerald-500' : 'text-amber-500'}`}
            />
          </div>
          {bililive?.reachable ? (
            <>
              <div className="mt-2 text-2xl font-bold text-slate-900">
                {bililive.recording_rooms ?? 0}{' '}
                <span className="text-sm font-normal text-slate-500">路录制中</span>
              </div>
              <div className="mt-2 text-xs text-slate-500">
                后处理：运行 {bililive.pipeline_running ?? 0} / 排队 {bililive.pipeline_pending ?? 0}
              </div>
            </>
          ) : (
            <>
              <div className="mt-2 text-base font-semibold text-amber-700">
                {bililive?.configured ? '接口不可达' : '未配置联动'}
              </div>
              <div className="mt-1 truncate text-xs text-slate-500" title={bililive?.message}>
                {bililive?.message || '当前仅依赖文件静默窗口'}
              </div>
            </>
          )}
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-4">
          <div className="flex items-center justify-between text-xs text-slate-500">
            <span>待入合集审核队列</span>
            <Activity className="h-4 w-4 text-blue-500" />
          </div>
          <div className="mt-2 text-2xl font-bold text-slate-900">
            {runtime?.pending_seasons_count ?? 0}
            {(runtime?.failed_seasons_count ?? 0) > 0 && (
              <span className="ml-2 text-sm font-medium text-rose-600">
                失败 {runtime?.failed_seasons_count}
              </span>
            )}
          </div>
          <button
            type="button"
            onClick={() => onNavigate('tasks')}
            className="mt-2 text-xs text-indigo-600 hover:underline"
          >
            查看合集队列与重检 →
          </button>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-4">
          <div className="flex items-center justify-between text-xs text-slate-500">
            <span>失败与超大文件告警</span>
            <AlertTriangle
              className={`h-4 w-4 ${
                (runtime?.failed_files_count ?? 0) + (runtime?.oversize_files_count ?? 0) > 0
                  ? 'text-rose-500'
                  : 'text-emerald-500'
              }`}
            />
          </div>
          <div className="mt-2 text-2xl font-bold text-slate-900">
            {runtime?.failed_files_count ?? 0}{' '}
            <span className="text-sm font-normal text-slate-400">
              失败 / {runtime?.oversize_files_count ?? 0} 超大
            </span>
          </div>
          <button
            type="button"
            onClick={() => onNavigate('tasks')}
            className="mt-2 text-xs text-indigo-600 hover:underline"
          >
            前往处置与重试 →
          </button>
        </div>
      </div>

      {/* 最近一次同步错误提示 */}
      {runtime?.last_error && (
        <div className="flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 p-3.5 text-xs text-amber-900">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
          <div>
            <div className="font-semibold">最近同步告警</div>
            <div className="mt-0.5">{runtime.last_error}</div>
          </div>
        </div>
      )}

      {/* 活跃稿件与分 P 进度总览 */}
      <section className="rounded-2xl border border-slate-200 bg-white p-5">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-slate-900">活跃稿件分 P 追更进度</h2>
            <p className="text-xs text-slate-500">
              按归档键展示共享合集组与独立房间当前追更稿件，达到上限自动切开新稿。
            </p>
          </div>
          <button
            type="button"
            disabled={calibrating || archives.every((a) => !a.active_bvid)}
            onClick={handleCalibrateAll}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${calibrating ? 'animate-spin' : ''}`} />
            一键校准全部线上分 P
          </button>
        </div>

        {notice && (
          <div className="mb-3 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
            {notice}
          </div>
        )}

        {archives.length === 0 ? (
          <p className="py-6 text-center text-xs text-slate-500">暂无活跃归档记录。</p>
        ) : (
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            {archives.map((arc) => {
              const pct = Math.min(
                100,
                Math.round((arc.part_count / Math.max(1, arc.max_parts_per_video)) * 100),
              )
              return (
                <div
                  key={arc.archive_key}
                  className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5"
                >
                  <div className="mb-1 flex items-center justify-between gap-2 text-xs">
                    <span className="font-semibold text-slate-900">
                      {arc.scope_type === 'room'
                        ? `${arc.platform ?? ''}/${arc.alias ?? arc.archive_key}`
                        : `共享合集 ${arc.season_name || arc.archive_key}`}
                    </span>
                    <span className="font-mono font-medium text-indigo-700">
                      {arc.part_count} / {arc.max_parts_per_video} P
                    </span>
                  </div>
                  <div className="mb-2 flex items-center justify-between text-[11px] text-slate-500">
                    <span className="font-mono">{arc.active_bvid || '等待首次建稿'}</span>
                    <span>成员：{arc.member_rooms.join('、') || '-'}</span>
                  </div>
                  <div className="h-2 w-full overflow-hidden rounded-full bg-slate-200">
                    <div
                      className={`h-full rounded-full ${pct >= 90 ? 'bg-amber-500' : 'bg-indigo-600'}`}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </section>

      {/* 账号凭证健康摘要 */}
      <section className="rounded-2xl border border-slate-200 bg-white p-5">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-sm font-semibold text-slate-900">账号凭证摘要（脱敏）</h2>
          <button
            type="button"
            onClick={() => onNavigate('settings')}
            className="text-xs text-indigo-600 hover:underline"
          >
            管理与刷新凭证 →
          </button>
        </div>
        {cookies.length === 0 ? (
          <p className="text-xs text-amber-700">尚未在凭证目录发现可用凭证 JSON，请前往全局配置页上传。</p>
        ) : (
          <div className="flex flex-wrap gap-2.5">
            {cookies.map((ck) => (
              <div
                key={ck.path}
                className="inline-flex items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs"
              >
                <CheckCircle2
                  className={`h-4 w-4 ${
                    ck.status === 'invalid' || ck.status === 'expired'
                      ? 'text-rose-500'
                      : 'text-emerald-500'
                  }`}
                />
                <span className="font-mono font-medium text-slate-800">{ck.filename}</span>
                {ck.nickname && <span className="text-slate-600">{ck.nickname}</span>}
                {ck.is_default && (
                  <span className="rounded bg-indigo-100 px-1.5 py-0.5 text-[10px] text-indigo-700">
                    默认
                  </span>
                )}
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}
