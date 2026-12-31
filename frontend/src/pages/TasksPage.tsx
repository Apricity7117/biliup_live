import { useCallback, useEffect, useState } from 'react'
import { AlertTriangle, RefreshCw, RotateCcw } from 'lucide-react'
import { api } from '../api/client'
import type { FileTaskItem, SeasonTaskItem } from '../api/types'
import { formatBytes } from '../utils/submission-helpers'

const FILE_STATUS_LABEL: Record<string, { text: string; cls: string }> = {
  uploaded: { text: '已上传', cls: 'bg-emerald-50 text-emerald-700' },
  uploading: { text: '上传中', cls: 'bg-blue-50 text-blue-700' },
  remuxing: { text: '转封装中', cls: 'bg-indigo-50 text-indigo-700' },
  discovered: { text: '待处理', cls: 'bg-slate-100 text-slate-700' },
  failed: { text: '失败', cls: 'bg-rose-50 text-rose-700' },
  skipped_oversize: { text: '超大跳过', cls: 'bg-amber-100 text-amber-800' },
  skipped_too_small: { text: '碎片跳过', cls: 'bg-slate-100 text-slate-500' },
  skipped_duplicate_stem: { text: '同主名跳过', cls: 'bg-slate-100 text-slate-500' },
}

const SEASON_STATUS_LABEL: Record<string, { text: string; cls: string }> = {
  pending: { text: '等待过审', cls: 'bg-blue-50 text-blue-700' },
  done: { text: '已入合集', cls: 'bg-emerald-50 text-emerald-700' },
  failed: { text: '退回/失败', cls: 'bg-rose-50 text-rose-700' },
}

export function TasksPage({ onChanged }: { onChanged: () => void }) {
  const [subTab, setSubTab] = useState<'files' | 'seasons'>('files')
  const [fileStatus, setFileStatus] = useState('')
  const [seasonStatus, setSeasonStatus] = useState('')
  const [files, setFiles] = useState<FileTaskItem[]>([])
  const [seasons, setSeasons] = useState<SeasonTaskItem[]>([])
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)

  const loadData = useCallback(async () => {
    setLoading(true)
    try {
      const [fList, sList] = await Promise.all([
        api.listFileTasks({ status: fileStatus || undefined, limit: 200 }),
        api.listSeasonTasks(seasonStatus || undefined),
      ])
      setFiles(fList)
      setSeasons(sList)
    } finally {
      setLoading(false)
    }
  }, [fileStatus, seasonStatus])

  useEffect(() => {
    void loadData()
  }, [loadData])

  const handleRetryFile = async (taskId?: number) => {
    setBusy(true)
    setNotice(null)
    try {
      const res = await api.retryFailedFiles(taskId ? { task_id: taskId } : {})
      setNotice(`已重置 ${res.reset_count} 条失败文件记录，下轮同步将重新上传`)
      await loadData()
      onChanged()
    } finally {
      setBusy(false)
    }
  }

  const handleCheckSeasons = async () => {
    setBusy(true)
    setNotice(null)
    try {
      const res = await api.checkSeasonTasks()
      setNotice(
        `已检查 ${res.checked} 个待入合集稿件：成功入合集 ${res.added}，仍审核中 ${res.still_pending}，失败 ${res.failed}`,
      )
      await loadData()
      onChanged()
    } catch (err) {
      setNotice(err instanceof Error ? err.message : '检查合集队列失败')
    } finally {
      setBusy(false)
    }
  }

  const handleRetrySeason = async (bvid: string) => {
    setBusy(true)
    try {
      await api.retrySeasonTask(bvid)
      setNotice(`已重置合集任务 ${bvid} 为待检查`)
      await loadData()
      onChanged()
    } finally {
      setBusy(false)
    }
  }

  const oversizeCount = files.filter((f) => f.status === 'skipped_oversize').length
  const failedCount = files.filter((f) => f.status === 'failed').length

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-slate-900">任务队列与异步合集</h1>
          <p className="text-xs text-slate-500">
            查看每个录播文件的转封装/上传记录，重试失败任务，监控新开稿件过审后自动入合集队列。
          </p>
        </div>

        <div className="inline-flex rounded-lg border border-slate-200 bg-white p-0.5">
          <button
            type="button"
            onClick={() => setSubTab('files')}
            className={`rounded-md px-3 py-1.5 text-xs font-medium ${
              subTab === 'files' ? 'bg-slate-900 text-white' : 'text-slate-600'
            }`}
          >
            文件任务队列（{files.length}）
          </button>
          <button
            type="button"
            onClick={() => setSubTab('seasons')}
            className={`rounded-md px-3 py-1.5 text-xs font-medium ${
              subTab === 'seasons' ? 'bg-slate-900 text-white' : 'text-slate-600'
            }`}
          >
            异步合集队列（{seasons.length}）
          </button>
        </div>
      </div>

      {notice && (
        <div className="rounded-lg border border-indigo-200 bg-indigo-50 px-3.5 py-2 text-xs text-indigo-800">
          {notice}
        </div>
      )}

      {subTab === 'files' ? (
        <div className="space-y-3">
          {oversizeCount > 0 && (
            <div className="flex items-center gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900">
              <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600" />
              <span>
                发现 {oversizeCount} 个超过单分 P 体积上限的超大录播文件，系统已自动告警跳过并保留原文件，请在 NAS 手工处理或切分。
              </span>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-2">
            <select
              value={fileStatus}
              onChange={(e) => setFileStatus(e.target.value)}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs"
            >
              <option value="">全部状态</option>
              <option value="failed">仅看失败</option>
              <option value="skipped_oversize">仅看超大文件告警</option>
              <option value="uploaded">已上传</option>
              <option value="discovered">待处理</option>
            </select>

            <div className="flex gap-2">
              <button
                type="button"
                disabled={busy || failedCount === 0}
                onClick={() => handleRetryFile()}
                className="inline-flex items-center gap-1 rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-rose-700 disabled:opacity-50"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                批量重置全部失败任务
              </button>
              <button
                type="button"
                onClick={() => void loadData()}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
                刷新
              </button>
            </div>
          </div>

          <div className="overflow-x-auto rounded-2xl border border-slate-200 bg-white">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 text-slate-600">
                <tr>
                  <th className="px-3.5 py-2.5">房间</th>
                  <th className="px-3.5 py-2.5">文件名</th>
                  <th className="px-3.5 py-2.5">体积</th>
                  <th className="px-3.5 py-2.5">状态</th>
                  <th className="px-3.5 py-2.5">稿件号 / 重试</th>
                  <th className="px-3.5 py-2.5">错误或说明</th>
                  <th className="px-3.5 py-2.5 text-right">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {files.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="py-10 text-center text-slate-400">
                      暂无符合条件的文件任务记录
                    </td>
                  </tr>
                ) : (
                  files.map((item) => {
                    const badge = FILE_STATUS_LABEL[item.status] ?? {
                      text: item.status,
                      cls: 'bg-slate-100 text-slate-600',
                    }
                    return (
                      <tr key={item.id} className="hover:bg-slate-50/70">
                        <td className="px-3.5 py-2.5 font-medium text-slate-800">
                          {item.platform}/{item.alias}
                        </td>
                        <td
                          className="max-w-xs truncate px-3.5 py-2.5 font-mono text-slate-700"
                          title={item.file_path}
                        >
                          {item.file_name}
                        </td>
                        <td className="whitespace-nowrap px-3.5 py-2.5 text-slate-600">
                          {formatBytes(item.file_size)}
                        </td>
                        <td className="whitespace-nowrap px-3.5 py-2.5">
                          <span className={`rounded px-2 py-0.5 font-medium ${badge.cls}`}>
                            {badge.text}
                          </span>
                        </td>
                        <td className="whitespace-nowrap px-3.5 py-2.5 font-mono text-slate-600">
                          {item.bvid || '-'}
                          {item.retry_count > 0 && (
                            <span className="ml-1.5 text-slate-400">({item.retry_count}次)</span>
                          )}
                        </td>
                        <td
                          className="max-w-sm truncate px-3.5 py-2.5 text-slate-500"
                          title={item.last_error ?? ''}
                        >
                          {item.last_error || '-'}
                        </td>
                        <td className="px-3.5 py-2.5 text-right">
                          {item.status === 'failed' && (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => handleRetryFile(item.id)}
                              className="rounded border border-rose-200 px-2 py-0.5 text-rose-600 hover:bg-rose-50"
                            >
                              重试
                            </button>
                          )}
                        </td>
                      </tr>
                    )
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>
      ) : (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <select
              value={seasonStatus}
              onChange={(e) => setSeasonStatus(e.target.value)}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs"
            >
              <option value="">全部状态</option>
              <option value="pending">等待过审</option>
              <option value="done">已入合集</option>
              <option value="failed">失败/退回</option>
            </select>

            <button
              type="button"
              disabled={busy}
              onClick={handleCheckSeasons}
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${busy ? 'animate-spin' : ''}`} />
              立即检查待入合集审核状态
            </button>
          </div>

          <div className="overflow-x-auto rounded-2xl border border-slate-200 bg-white">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 text-slate-600">
                <tr>
                  <th className="px-3.5 py-2.5">稿件 BV 号</th>
                  <th className="px-3.5 py-2.5">归属房间</th>
                  <th className="px-3.5 py-2.5">目标合集/小节</th>
                  <th className="px-3.5 py-2.5">排序</th>
                  <th className="px-3.5 py-2.5">状态</th>
                  <th className="px-3.5 py-2.5">说明</th>
                  <th className="px-3.5 py-2.5 text-right">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {seasons.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="py-10 text-center text-slate-400">
                      暂无异步合集任务记录
                    </td>
                  </tr>
                ) : (
                  seasons.map((s) => {
                    const badge = SEASON_STATUS_LABEL[s.status] ?? {
                      text: s.status,
                      cls: 'bg-slate-100 text-slate-600',
                    }
                    return (
                      <tr key={s.bvid} className="hover:bg-slate-50/70">
                        <td className="px-3.5 py-2.5 font-mono font-medium text-indigo-700">
                          {s.bvid}
                        </td>
                        <td className="px-3.5 py-2.5 text-slate-800">
                          {s.platform}/{s.alias}
                        </td>
                        <td className="px-3.5 py-2.5 text-slate-600">
                          {s.section_id ? `小节 #${s.section_id}` : s.season_name || `#${s.season_id}`}
                        </td>
                        <td className="px-3.5 py-2.5 text-slate-600">
                          {s.sort_mode === 'top' ? '新稿置顶' : '追尾'}
                        </td>
                        <td className="px-3.5 py-2.5">
                          <span className={`rounded px-2 py-0.5 font-medium ${badge.cls}`}>
                            {badge.text}
                          </span>
                        </td>
                        <td className="max-w-sm truncate px-3.5 py-2.5 text-slate-500">
                          {s.last_error || '-'}
                        </td>
                        <td className="px-3.5 py-2.5 text-right">
                          {s.status === 'failed' && (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => handleRetrySeason(s.bvid)}
                              className="rounded border border-indigo-200 px-2 py-0.5 text-indigo-600 hover:bg-indigo-50"
                            >
                              重试
                            </button>
                          )}
                        </td>
                      </tr>
                    )
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
