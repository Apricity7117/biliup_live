import { Eye, LogOut, Pause, Play, RefreshCw } from 'lucide-react'
import type { RuntimeStatus } from '../api/types'

interface TopStatusBarProps {
  status: RuntimeStatus | null
  tokenEnabled: boolean
  onTogglePause: () => void
  onOpenDryRun: () => void
  onQuickSync: () => void
  onLogout: () => void
  busyAction: boolean
}

const STAGE_LABEL: Record<string, string> = {
  idle: '空闲待命',
  syncing: '正在同步上传',
  checking_seasons: '正在检查合集过审',
  dry_run: '演练预览中',
}

export function TopStatusBar({
  status,
  tokenEnabled,
  onTogglePause,
  onOpenDryRun,
  onQuickSync,
  onLogout,
  busyAction,
}: TopStatusBarProps) {
  const stageText = status ? STAGE_LABEL[status.current_stage] ?? status.current_stage : '加载中'
  const paused = Boolean(status?.paused)
  const isBusy = Boolean(status?.is_busy)

  return (
    <header className="sticky top-0 z-20 flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-white/95 px-4 py-3 backdrop-blur sm:px-6">
      <div className="flex flex-wrap items-center gap-3">
        <div className="flex items-center gap-2">
          <span
            className={`h-2.5 w-2.5 rounded-full ${
              isBusy
                ? 'animate-pulse bg-indigo-500'
                : paused
                  ? 'bg-amber-400'
                  : 'bg-emerald-500'
            }`}
          />
          <span className="text-sm font-semibold text-slate-900">{stageText}</span>
        </div>
        <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs text-slate-600">
          {paused ? '定时调度已暂停' : `守护轮询中（每 ${status?.scan_interval_seconds ?? '-'} 秒）`}
        </span>
        {status && (status.failed_files_count > 0 || status.oversize_files_count > 0) && (
          <span className="rounded-full bg-rose-50 px-2.5 py-0.5 text-xs font-medium text-rose-700">
            异常告警：失败 {status.failed_files_count} / 超大 {status.oversize_files_count}
          </span>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={onOpenDryRun}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          <Eye className="h-3.5 w-3.5" />
          演练预览
        </button>

        <button
          type="button"
          disabled={isBusy || busyAction}
          onClick={onQuickSync}
          className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${isBusy ? 'animate-spin' : ''}`} />
          立即同步
        </button>

        <button
          type="button"
          disabled={busyAction}
          onClick={onTogglePause}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          {paused ? <Play className="h-3.5 w-3.5 text-emerald-600" /> : <Pause className="h-3.5 w-3.5 text-amber-600" />}
          {paused ? '恢复守护' : '暂停守护'}
        </button>

        {tokenEnabled && (
          <button
            type="button"
            onClick={onLogout}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs text-slate-500 hover:bg-slate-50 hover:text-slate-700"
            title="退出登录"
          >
            <LogOut className="h-3.5 w-3.5" />
            退出
          </button>
        )}
      </div>
    </header>
  )
}
