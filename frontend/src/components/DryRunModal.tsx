import { useEffect, useState } from 'react'
import { AlertTriangle, Play, RefreshCw, X } from 'lucide-react'
import { api } from '../api/client'
import type { DryRunResponse, RoomDetailView } from '../api/types'

interface DryRunModalProps {
  open: boolean
  initialAlias?: string
  rooms: RoomDetailView[]
  onClose: () => void
  onTriggeredSync: () => void
}

export function DryRunModal({
  open,
  initialAlias = '',
  rooms,
  onClose,
  onTriggeredSync,
}: DryRunModalProps) {
  const [aliasFilter, setAliasFilter] = useState(initialAlias)
  const [includeFailed, setIncludeFailed] = useState(false)
  const [loading, setLoading] = useState(false)
  const [syncing, setSyncing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<DryRunResponse | null>(null)

  useEffect(() => {
    if (!open) return
    setAliasFilter(initialAlias)
    setResult(null)
    setError(null)
  }, [open, initialAlias])

  if (!open) return null

  const runPreview = async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await api.runDryRun(aliasFilter || undefined, includeFailed)
      setResult(res)
    } catch (err) {
      setError(err instanceof Error ? err.message : '演练预览失败')
    } finally {
      setLoading(false)
    }
  }

  const startSync = async () => {
    setSyncing(true)
    setError(null)
    try {
      await api.triggerSync({
        alias_filter: aliasFilter || null,
        include_failed: includeFailed,
        force_season_check: true,
        async_mode: true,
      })
      onTriggeredSync()
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : '触发同步失败')
    } finally {
      setSyncing(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
      <div className="flex max-h-[85vh] w-full max-w-4xl flex-col rounded-2xl bg-white shadow-xl">
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
          <div>
            <h2 className="text-base font-semibold text-slate-900">演练预览与手动同步</h2>
            <p className="text-xs text-slate-500">
              演练为纯只读模拟，不会转封装、不会上传、不会删除视频，也不会修改状态库。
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

        <div className="space-y-4 overflow-y-auto p-5">
          <div className="flex flex-wrap items-center gap-3">
            <select
              value={aliasFilter}
              onChange={(e) => setAliasFilter(e.target.value)}
              className="min-w-52 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
            >
              <option value="">全部启用房间</option>
              {rooms
                .filter((r) => r.config.enabled)
                .map((r) => {
                  const key = `${r.config.platform}/${r.config.alias}`
                  return (
                    <option key={key} value={key}>
                      {key}（{r.effective.display_name}）
                    </option>
                  )
                })}
            </select>

            <label className="inline-flex items-center gap-2 text-sm text-slate-700">
              <input
                type="checkbox"
                checked={includeFailed}
                onChange={(e) => setIncludeFailed(e.target.checked)}
                className="accent-indigo-600"
              />
              同时包含此前失败的文件
            </label>

            <button
              type="button"
              disabled={loading}
              onClick={runPreview}
              className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
            >
              <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
              {loading ? '扫描计算中...' : '运行演练预览'}
            </button>
          </div>

          {error && (
            <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700">
              {error}
            </div>
          )}

          {result && (
            <div className="space-y-3">
              {result.warnings.length > 0 && (
                <div className="space-y-1 rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-800">
                  {result.warnings.map((w, idx) => (
                    <div key={idx} className="flex items-start gap-2">
                      <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      <span>{w}</span>
                    </div>
                  ))}
                </div>
              )}

              <div className="flex flex-wrap gap-2 text-xs">
                <span className="rounded-full bg-indigo-50 px-2.5 py-1 font-medium text-indigo-700">
                  预计处理候选文件：{result.total_candidates} 个
                </span>
                {Object.entries(result.skipped_summary).map(([reason, count]) => (
                  <span key={reason} className="rounded-full bg-slate-100 px-2.5 py-1 text-slate-600">
                    跳过（{reason}）：{count}
                  </span>
                ))}
              </div>

              {result.actions.length > 0 ? (
                <div className="overflow-x-auto rounded-xl border border-slate-200">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-50 text-slate-600">
                      <tr>
                        <th className="px-3 py-2">房间</th>
                        <th className="px-3 py-2">视频文件</th>
                        <th className="px-3 py-2">预计动作</th>
                        <th className="px-3 py-2">归档组 / 说明</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {result.actions.map((act, idx) => (
                        <tr key={`${act.file_path}-${idx}`}>
                          <td className="px-3 py-2 font-medium text-slate-800">
                            {act.platform}/{act.alias}
                          </td>
                          <td className="max-w-xs truncate px-3 py-2 font-mono text-slate-600" title={act.file_name}>
                            {act.file_name}
                          </td>
                          <td className="px-3 py-2">
                            <span
                              className={`rounded px-1.5 py-0.5 font-medium ${
                                act.action === 'create'
                                  ? 'bg-emerald-50 text-emerald-700'
                                  : 'bg-blue-50 text-blue-700'
                              }`}
                            >
                              {act.needs_remux ? '转封装 + ' : ''}
                              {act.action === 'create' ? '新建稿件' : '追加分 P'}
                            </span>
                          </td>
                          <td className="px-3 py-2 text-slate-600">{act.detail}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="rounded-xl border border-dashed border-slate-200 py-8 text-center text-sm text-slate-500">
                  本轮未发现需要投稿的新增录播文件。
                </div>
              )}

              {result.season_messages.length > 0 && (
                <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs text-slate-700">
                  <div className="mb-1 font-medium">异步合集队列预览：</div>
                  {result.season_messages.map((m, idx) => (
                    <div key={idx}>{m}</div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-slate-200 px-5 py-3">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
          >
            关闭
          </button>
          <button
            type="button"
            disabled={syncing}
            onClick={startSync}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            <Play className="h-4 w-4" />
            {syncing ? '正在触发...' : '确认发起真实同步'}
          </button>
        </div>
      </div>
    </div>
  )
}
