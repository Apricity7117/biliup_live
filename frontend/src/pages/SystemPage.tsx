import { useCallback, useEffect, useState } from 'react'
import { RefreshCw, Search, Stethoscope, Terminal } from 'lucide-react'
import { api } from '../api/client'
import type { DoctorResponse, LogsResponse } from '../api/types'

export function SystemPage() {
  const [doctor, setDoctor] = useState<DoctorResponse | null>(null)
  const [loadingDoctor, setLoadingDoctor] = useState(false)

  const [logs, setLogs] = useState<LogsResponse | null>(null)
  const [level, setLevel] = useState('')
  const [keyword, setKeyword] = useState('')
  const [autoRefresh, setAutoRefresh] = useState(true)
  const [loadingLogs, setLoadingLogs] = useState(false)

  const runDoctor = useCallback(async () => {
    setLoadingDoctor(true)
    try {
      const res = await api.runDoctor()
      setDoctor(res)
    } finally {
      setLoadingDoctor(false)
    }
  }, [])

  const loadLogs = useCallback(async () => {
    setLoadingLogs(true)
    try {
      const res = await api.getLogs({
        level: level || undefined,
        keyword: keyword || undefined,
        limit: 300,
      })
      setLogs(res)
    } finally {
      setLoadingLogs(false)
    }
  }, [level, keyword])

  useEffect(() => {
    void runDoctor()
  }, [runDoctor])

  useEffect(() => {
    void loadLogs()
  }, [loadLogs])

  useEffect(() => {
    if (!autoRefresh) return
    const timer = window.setInterval(() => {
      void loadLogs()
    }, 5000)
    return () => window.clearInterval(timer)
  }, [autoRefresh, loadLogs])

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-lg font-semibold text-slate-900">环境自检与运行日志</h1>
        <p className="text-xs text-slate-500">
          一键校验配置、目录、凭证、FFmpeg、biliup 与 bililive-go 版本兼容性，实时检索按天轮转日志。
        </p>
      </div>

      {/* 环境自检 */}
      <section className="rounded-2xl border border-slate-200 bg-white p-5">
        <div className="mb-3 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Stethoscope className="h-4 w-4 text-indigo-600" />
            <h2 className="text-sm font-semibold text-slate-900">环境与上游兼容自检（doctor）</h2>
            {doctor && (
              <span
                className={`rounded-full px-2 py-0.5 text-xs font-semibold ${
                  doctor.overall === 'OK'
                    ? 'bg-emerald-50 text-emerald-700'
                    : doctor.overall === 'WARN'
                      ? 'bg-amber-50 text-amber-700'
                      : 'bg-rose-50 text-rose-700'
                }`}
              >
                {doctor.overall}
              </span>
            )}
          </div>
          <button
            type="button"
            disabled={loadingDoctor}
            onClick={() => void runDoctor()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loadingDoctor ? 'animate-spin' : ''}`} />
            重新自检
          </button>
        </div>

        <div className="overflow-x-auto rounded-xl border border-slate-200">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-slate-600">
              <tr>
                <th className="px-3.5 py-2">检查项</th>
                <th className="px-3.5 py-2">状态</th>
                <th className="px-3.5 py-2">详情</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {(doctor?.checks ?? []).map((chk, idx) => (
                <tr key={`${chk.item}-${idx}`}>
                  <td className="whitespace-nowrap px-3.5 py-2 font-medium text-slate-800">
                    {chk.item}
                  </td>
                  <td className="whitespace-nowrap px-3.5 py-2">
                    <span
                      className={`rounded px-2 py-0.5 font-semibold ${
                        chk.status === 'OK'
                          ? 'bg-emerald-50 text-emerald-700'
                          : chk.status === 'WARN'
                            ? 'bg-amber-50 text-amber-700'
                            : 'bg-rose-50 text-rose-700'
                      }`}
                    >
                      {chk.status}
                    </span>
                  </td>
                  <td className="px-3.5 py-2 text-slate-600">{chk.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* 日志查看器 */}
      <section className="rounded-2xl border border-slate-200 bg-white p-5">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Terminal className="h-4 w-4 text-indigo-600" />
            <h2 className="text-sm font-semibold text-slate-900">实时运行日志</h2>
            {logs?.file && <span className="text-xs text-slate-400">（{logs.file}）</span>}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <select
              value={level}
              onChange={(e) => setLevel(e.target.value)}
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            >
              <option value="">全部级别</option>
              <option value="INFO">INFO</option>
              <option value="WARNING">WARNING</option>
              <option value="ERROR">ERROR</option>
            </select>

            <div className="relative">
              <Search className="pointer-events-none absolute top-2 left-2.5 h-3.5 w-3.5 text-slate-400" />
              <input
                type="text"
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
                placeholder="关键字过滤..."
                className="rounded-lg border border-slate-300 py-1.5 pr-3 pl-8 text-xs focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <label className="inline-flex items-center gap-1.5 text-xs text-slate-600">
              <input
                type="checkbox"
                checked={autoRefresh}
                onChange={(e) => setAutoRefresh(e.target.checked)}
                className="accent-indigo-600"
              />
              每 5 秒刷新
            </label>

            <button
              type="button"
              onClick={() => void loadLogs()}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-700 hover:bg-slate-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loadingLogs ? 'animate-spin' : ''}`} />
              刷新
            </button>
          </div>
        </div>

        <div className="max-h-96 overflow-auto rounded-xl bg-slate-950 p-3.5 font-mono text-[11px] leading-relaxed text-slate-200">
          {logs && logs.lines.length > 0 ? (
            logs.lines.map((line, i) => (
              <div
                key={i}
                className={
                  line.includes('[ERROR]')
                    ? 'text-rose-400'
                    : line.includes('[WARNING]')
                      ? 'text-amber-300'
                      : 'text-slate-200'
                }
              >
                {line}
              </div>
            ))
          ) : (
            <div className="py-6 text-center text-slate-500">暂无匹配日志记录</div>
          )}
        </div>
      </section>
    </div>
  )
}
