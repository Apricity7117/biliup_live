import { useEffect, useState } from 'react'
import {
  CheckCircle2,
  Download,
  KeyRound,
  QrCode,
  RefreshCw,
  Save,
  ShieldCheck,
  Upload,
  Wifi,
} from 'lucide-react'
import { api } from '../api/client'
import type {
  CategoryGroup,
  CookieAccountInfo,
  CoverItem,
  GlobalSettingsResponse,
  RemotePartCheckFailPolicy,
  SortMode,
} from '../api/types'
import { BilibiliLoginModal } from '../components/BilibiliLoginModal'
import { SubmissionFormFields } from '../components/SubmissionFormFields'
import { formatBytes, uploadSettingsToDefaults } from '../utils/submission-helpers'

interface SettingsPageProps {
  settings: GlobalSettingsResponse
  cookies: CookieAccountInfo[]
  covers: CoverItem[]
  categoriesTree: CategoryGroup[]
  categoriesError: string | null
  onRefreshAll: () => void
  onUploadCover: (file: File) => Promise<CoverItem>
}

const COMMON_LINES = ['bda2', 'tx', 'cntx', 'alia', 'cnbd', 'bda', 'txa', 'bldsa']

export function SettingsPage({
  settings,
  cookies,
  covers,
  categoriesTree,
  categoriesError,
  onRefreshAll,
  onUploadCover,
}: SettingsPageProps) {
  const [appRuntime, setAppRuntime] = useState(settings.app_runtime)
  const [bililive, setBililive] = useState(settings.bililive)
  const [upload, setUpload] = useState(settings.upload)
  const [season, setSeason] = useState(settings.season)
  const [backoffText, setBackoffText] = useState(
    settings.upload.rate_limit_backoff_minutes.join(', '),
  )

  const [saving, setSaving] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const [cookieList, setCookieList] = useState<CookieAccountInfo[]>(cookies)
  const [checkingCookie, setCheckingCookie] = useState<string | null>(null)
  const [loginModalOpen, setLoginModalOpen] = useState(false)
  const [loginTargetFilename, setLoginTargetFilename] = useState('')
  const [testResult, setTestResult] = useState<string | null>(null)
  const [testingBl, setTestingBl] = useState(false)

  // 导入配置备份弹窗
  const [importOpen, setImportOpen] = useState(false)
  const [importFormat, setImportFormat] = useState<'json' | 'toml'>('json')
  const [importText, setImportText] = useState('')
  const [importing, setImporting] = useState(false)

  useEffect(() => {
    setAppRuntime(settings.app_runtime)
    setBililive(settings.bililive)
    setUpload(settings.upload)
    setSeason(settings.season)
    setBackoffText(settings.upload.rate_limit_backoff_minutes.join(', '))
  }, [settings])

  useEffect(() => {
    setCookieList(cookies)
  }, [cookies])

  const handleSaveGlobal = async () => {
    setSaving(true)
    setError(null)
    setNotice(null)
    const parsedBackoff = backoffText
      .split(/[,，\s]+/)
      .map((s) => Number(s.trim()))
      .filter((n) => Number.isFinite(n) && n > 0)
    if (parsedBackoff.length === 0) {
      setError('限流退避分钟梯度至少需要 1 个正整数')
      setSaving(false)
      return
    }
    try {
      await api.updateSettings({
        app_runtime: appRuntime,
        bililive,
        upload: { ...upload, rate_limit_backoff_minutes: parsedBackoff },
        season,
      })
      setNotice('全局配置已保存至 SQLite 并立即热生效。')
      onRefreshAll()
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存配置失败')
    } finally {
      setSaving(false)
    }
  }

  const handleCheckCookie = async (filename: string, offline: boolean) => {
    setCheckingCookie(filename)
    try {
      const updated = await api.checkCookieStatus(filename, offline)
      setCookieList((prev) => prev.map((c) => (c.filename === filename ? updated : c)))
    } catch (err) {
      setError(err instanceof Error ? err.message : '状态检查失败')
    } finally {
      setCheckingCookie(null)
    }
  }

  const handleRefreshCookie = async (filename: string) => {
    setCheckingCookie(filename)
    setError(null)
    try {
      await api.refreshCookie(filename)
      setNotice(`凭证 ${filename} 登录态刷新成功`)
      await handleCheckCookie(filename, false)
    } catch (err) {
      setError(err instanceof Error ? err.message : '刷新登录态失败')
    } finally {
      setCheckingCookie(null)
    }
  }

  const openLoginModal = (targetFilename = '') => {
    setError(null)
    setLoginTargetFilename(targetFilename)
    setLoginModalOpen(true)
  }

  const handleLoginSuccess = (account: CookieAccountInfo) => {
    const label = account.nickname
      ? `${account.nickname}（UID: ${account.uid ?? '-'}）`
      : account.uid
        ? `UID ${account.uid}`
        : account.filename
    setNotice(`B 站账号 ${label} 登录成功，已保存至 ${account.filename}`)
    setError(null)
    onRefreshAll()
  }

  const handleTestBililive = async () => {
    if (!bililive.base_url.trim()) {
      setTestResult('请先填写录播服务接口地址')
      return
    }
    setTestingBl(true)
    setTestResult(null)
    try {
      const res = await api.testBililiveConnection(bililive.base_url, bililive.timeout_seconds)
      if (res.reachable) {
        setTestResult(
          `联通正常：版本 ${res.app_version}，后处理运行中 ${res.pipeline_running ?? 0} / 排队 ${res.pipeline_pending ?? 0}`,
        )
      } else {
        setTestResult(`连接失败：${res.message}`)
      }
    } catch (err) {
      setTestResult(err instanceof Error ? err.message : '测试失败')
    } finally {
      setTestingBl(false)
    }
  }

  const handleExport = async (fmt: 'json' | 'toml') => {
    const text = await api.exportSettingsText(fmt)
    const blob = new Blob([text], { type: 'text/plain;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `biliup-live-backup.${fmt}`
    a.click()
    URL.revokeObjectURL(url)
  }

  const handleImport = async () => {
    setImporting(true)
    setError(null)
    try {
      await api.importSettings(importFormat, importText)
      setImportOpen(false)
      setImportText('')
      setNotice('配置备份已导入并立即热生效。')
      onRefreshAll()
    } catch (err) {
      setError(err instanceof Error ? err.message : '导入配置失败')
    } finally {
      setImporting(false)
    }
  }

  const toggleLine = (line: string) => {
    if (line === 'auto') {
      setUpload({ ...upload, lines: ['auto'] })
      return
    }
    const current = upload.lines.filter((l) => l !== 'auto')
    if (current.includes(line)) {
      if (current.length === 1) return
      setUpload({ ...upload, lines: current.filter((l) => l !== line) })
    } else {
      setUpload({ ...upload, lines: [...current, line] })
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-slate-900">全局配置与账号凭证</h1>
          <p className="text-xs text-slate-500">
            业务配置统一持久化于 SQLite，修改后立即对后续扫描、演练与投稿热生效。
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => handleExport('json')}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <Download className="h-3.5 w-3.5" />
            导出 JSON
          </button>
          <button
            type="button"
            onClick={() => handleExport('toml')}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <Download className="h-3.5 w-3.5" />
            导出 TOML
          </button>
          <button
            type="button"
            onClick={() => setImportOpen(true)}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <Upload className="h-3.5 w-3.5" />
            导入备份
          </button>
          <button
            type="button"
            disabled={saving}
            onClick={handleSaveGlobal}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            <Save className="h-4 w-4" />
            {saving ? '保存中...' : '保存全局配置'}
          </button>
        </div>
      </div>

      {notice && (
        <div className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2 text-xs text-emerald-800">
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          <span>{notice}</span>
        </div>
      )}
      {error && (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2 text-xs text-rose-700">
          {error}
        </div>
      )}

      {/* 1. 账号凭证管理 */}
      <section className="rounded-2xl border border-slate-200 bg-white p-5">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <KeyRound className="h-4 w-4 text-indigo-600" />
            <div>
              <h2 className="text-sm font-semibold text-slate-900">B 站账号凭证管理</h2>
              <p className="text-xs text-slate-500">
                凭证目录：{settings.readonly_paths.cookies_dir}（支持扫码、网页 Cookie、短信登录与一键刷新，接口绝不泄露密钥）
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => openLoginModal('')}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
          >
            <QrCode className="h-3.5 w-3.5" />
            登录 B 站账号
          </button>
        </div>

        <div className="space-y-2.5">
          {cookieList.length === 0 && (
            <div className="rounded-xl border border-dashed border-slate-300 bg-slate-50/70 px-4 py-6 text-center text-xs text-slate-500">
              暂无 B 站账号凭证，请点击右上角「登录 B 站账号」扫码或通过网页 Cookie 登录。
            </div>
          )}
          {cookieList.map((ck) => (
            <div
              key={ck.path}
              className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50/70 p-3 text-xs"
            >
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono font-semibold text-slate-900">{ck.filename}</span>
                  {ck.is_default && (
                    <span className="rounded bg-indigo-100 px-1.5 py-0.5 font-medium text-indigo-700">
                      全局默认
                    </span>
                  )}
                  {ck.status && (
                    <span
                      className={`rounded px-1.5 py-0.5 font-medium ${
                        ck.status === 'valid'
                          ? 'bg-emerald-100 text-emerald-700'
                          : 'bg-rose-100 text-rose-700'
                      }`}
                    >
                      {ck.status === 'valid' ? '有效' : ck.status}
                    </span>
                  )}
                  {ck.nickname && (
                    <span className="text-slate-700">
                      {ck.nickname}（UID: {ck.uid ?? '-'}
                      {ck.level ? ` / Lv.${ck.level}` : ''}）
                    </span>
                  )}
                </div>
                <div className="flex flex-wrap gap-3 text-slate-500">
                  <span>大小：{formatBytes(ck.size_bytes)}</span>
                  {ck.expires_at && <span>有效期至：{ck.expires_at}</span>}
                  {ck.used_by_rooms.length > 0 && <span>使用房间：{ck.used_by_rooms.length} 个</span>}
                  {ck.error && <span className="text-rose-600">{ck.error}</span>}
                </div>
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={checkingCookie === ck.filename}
                  onClick={() => handleCheckCookie(ck.filename, false)}
                  className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2.5 py-1 text-slate-700 hover:bg-slate-50"
                >
                  <ShieldCheck className="h-3.5 w-3.5" />
                  在线检查
                </button>
                <button
                  type="button"
                  disabled={checkingCookie === ck.filename}
                  onClick={() => handleRefreshCookie(ck.filename)}
                  className="inline-flex items-center gap-1 rounded border border-indigo-200 bg-indigo-50 px-2.5 py-1 font-medium text-indigo-700 hover:bg-indigo-100"
                >
                  <RefreshCw
                    className={`h-3.5 w-3.5 ${checkingCookie === ck.filename ? 'animate-spin' : ''}`}
                  />
                  刷新登录态
                </button>
                <button
                  type="button"
                  onClick={() => openLoginModal(ck.filename)}
                  className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2.5 py-1 text-slate-700 hover:bg-slate-50"
                >
                  <QrCode className="h-3.5 w-3.5" />
                  重新登录
                </button>
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* 2. 全局投稿默认值 */}
      <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5">
        <h2 className="text-sm font-semibold text-slate-900">全局默认投稿参数（房间未覆写时继承）</h2>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-600">全局默认账号凭证</label>
          <select
            value={upload.default_cookie}
            onChange={(e) => setUpload({ ...upload, default_cookie: e.target.value })}
            className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm sm:max-w-md"
          >
            {cookieList.map((ck) => (
              <option key={ck.path} value={ck.path}>
                {ck.filename}（{ck.path}）
              </option>
            ))}
            {!cookieList.some((c) => c.path === upload.default_cookie) && (
              <option value={upload.default_cookie}>{upload.default_cookie}</option>
            )}
          </select>
        </div>

        <SubmissionFormFields
          mode="global"
          values={uploadSettingsToDefaults(upload)}
          onChange={(next) =>
            setUpload({
              ...upload,
              default_title_template: next.title_template ?? upload.default_title_template,
              default_tid: next.tid ?? upload.default_tid,
              default_tid_v2: next.tid_v2,
              default_copyright: next.copyright ?? upload.default_copyright,
              default_tags: next.tags ?? upload.default_tags,
              default_source: next.source ?? upload.default_source,
              default_desc: next.desc ?? upload.default_desc,
              default_dynamic: next.dynamic ?? '',
              default_cover: next.cover,
              default_dtime_seconds: next.dtime_seconds,
              default_no_reprint: Boolean(next.no_reprint),
              default_dolby: Boolean(next.dolby),
              default_lossless_music: Boolean(next.lossless_music),
              default_charging_pay: Boolean(next.charging_pay),
              default_up_selection_reply: Boolean(next.up_selection_reply),
              default_up_close_reply: Boolean(next.up_close_reply),
              default_up_close_danmu: Boolean(next.up_close_danmu),
              max_parts_per_video: next.max_parts_per_video ?? upload.max_parts_per_video,
              submit: next.submit,
            })
          }
          previewContext={{ platform: '抖音', alias: '示例主播', display_name: '示例主播' }}
          categoriesTree={categoriesTree}
          categoriesError={categoriesError}
          covers={covers}
          onUploadCover={onUploadCover}
          onRecommendTags={(title, tid) =>
            api.recommendTags(title, tid, upload.default_cookie).then((r) => r.tags)
          }
        />
      </section>

      {/* 3. 上传线路、抗限流与文件安全阈值 */}
      <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5">
        <h2 className="text-sm font-semibold text-slate-900">上传线路、抗限流与分 P 核对策略</h2>

        <div>
          <label className="mb-1.5 block text-xs font-medium text-slate-600">
            候选上传线路顺序（当前：{upload.lines.join(' → ')}）
          </label>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => toggleLine('auto')}
              className={`rounded-lg border px-3 py-1 text-xs font-medium ${
                upload.lines.includes('auto')
                  ? 'border-indigo-600 bg-indigo-50 text-indigo-700'
                  : 'border-slate-200 text-slate-600'
              }`}
            >
              auto（自动测速）
            </button>
            {COMMON_LINES.map((line) => {
              const idx = upload.lines.indexOf(line)
              return (
                <button
                  key={line}
                  type="button"
                  onClick={() => toggleLine(line)}
                  className={`rounded-lg border px-3 py-1 text-xs font-medium ${
                    idx >= 0
                      ? 'border-indigo-600 bg-indigo-50 text-indigo-700'
                      : 'border-slate-200 text-slate-600'
                  }`}
                >
                  {idx >= 0 ? `${idx + 1}. ` : ''}
                  {line}
                </button>
              )
            })}
          </div>
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-600">单文件并发分片数</label>
            <input
              type="number"
              min={1}
              max={16}
              value={upload.limit}
              onChange={(e) => setUpload({ ...upload, limit: Number(e.target.value) || 3 })}
              className="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-600">相邻文件上传间隔（秒）</label>
            <input
              type="number"
              min={0}
              value={upload.file_interval_seconds}
              onChange={(e) =>
                setUpload({ ...upload, file_interval_seconds: Math.max(0, Number(e.target.value) || 0) })
              }
              className="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-600">连续限流熔断阈值</label>
            <input
              type="number"
              min={1}
              value={upload.rate_limit_abort_streak}
              onChange={(e) =>
                setUpload({ ...upload, rate_limit_abort_streak: Math.max(1, Number(e.target.value) || 3) })
              }
              className="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-600">
              限流退避梯度（分钟，逗号分隔）
            </label>
            <input
              type="text"
              value={backoffText}
              onChange={(e) => setBackoffText(e.target.value)}
              className="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-600">最小碎片过滤阈值（MB）</label>
            <input
              type="number"
              min={0}
              step={0.5}
              value={upload.min_file_size_mb}
              onChange={(e) =>
                setUpload({ ...upload, min_file_size_mb: Math.max(0, Number(e.target.value) || 0) })
              }
              className="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-600">单文件体积上限告警（GiB）</label>
            <input
              type="number"
              min={1}
              step={0.5}
              value={upload.max_file_size_gib}
              onChange={(e) =>
                setUpload({ ...upload, max_file_size_gib: Math.max(1, Number(e.target.value) || 16) })
              }
              className="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 pt-1 sm:grid-cols-3">
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <input
              type="checkbox"
              checked={upload.delete_after_upload}
              onChange={(e) => setUpload({ ...upload, delete_after_upload: e.target.checked })}
              className="accent-indigo-600"
            />
            确认上传成功后删除视频本体
          </label>
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <input
              type="checkbox"
              checked={upload.verify_remote_parts_before_append}
              onChange={(e) =>
                setUpload({ ...upload, verify_remote_parts_before_append: e.target.checked })
              }
              className="accent-indigo-600"
            />
            追加分 P 前核对线上实时分 P 数
          </label>
          <div>
            <select
              value={upload.remote_part_check_fail_policy}
              onChange={(e) =>
                setUpload({
                  ...upload,
                  remote_part_check_fail_policy: e.target.value as RemotePartCheckFailPolicy,
                })
              }
              className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            >
              <option value="abort">核对失败策略：安全保留文件待重试（推荐）</option>
              <option value="use_local">核对失败策略：沿用本地计数继续追加</option>
            </select>
          </div>
        </div>
      </section>

      {/* 4. 录播联动、调度与异步合集 */}
      <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5">
        <h2 className="text-sm font-semibold text-slate-900">录播服务联动、调度与异步合集参数</h2>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div className="sm:col-span-2">
            <label className="mb-1 block text-xs font-medium text-slate-600">
              bililive-go HTTP 接口地址（留空仅依赖文件静默窗口）
            </label>
            <div className="flex gap-2">
              <input
                type="text"
                value={bililive.base_url}
                onChange={(e) => setBililive({ ...bililive, base_url: e.target.value })}
                placeholder="http://127.0.0.1:8080"
                className="flex-1 rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
              />
              <button
                type="button"
                disabled={testingBl}
                onClick={handleTestBililive}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                <Wifi className="h-3.5 w-3.5" />
                {testingBl ? '测试中...' : '连通测试'}
              </button>
            </div>
            {testResult && <p className="mt-1 text-xs text-indigo-700">{testResult}</p>}
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-slate-600">容器路径前缀映射</label>
            <input
              type="text"
              value={bililive.path_prefix_from}
              onChange={(e) => setBililive({ ...bililive, path_prefix_from: e.target.value })}
              placeholder="同挂载点时留空"
              className="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
        </div>

        <label className="inline-flex items-center gap-2 text-sm text-slate-700">
          <input
            type="checkbox"
            checked={bililive.fail_closed_on_unreachable}
            onChange={(e) =>
              setBililive({ ...bililive, fail_closed_on_unreachable: e.target.checked })
            }
            className="accent-indigo-600"
          />
          bililive-go 不可达时默认安全拒传（推荐，防误传录制中文件）
        </label>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-4">
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-600">扫描轮询间隔（秒）</label>
            <input
              type="number"
              min={5}
              value={appRuntime.scan_interval_seconds}
              onChange={(e) =>
                setAppRuntime({
                  ...appRuntime,
                  scan_interval_seconds: Math.max(5, Number(e.target.value) || 300),
                })
              }
              className="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-600">文件静默窗口（秒）</label>
            <input
              type="number"
              min={0}
              value={appRuntime.file_stable_seconds}
              onChange={(e) =>
                setAppRuntime({
                  ...appRuntime,
                  file_stable_seconds: Math.max(0, Number(e.target.value) || 180),
                })
              }
              className="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-600">合集审核轮询间隔（秒）</label>
            <input
              type="number"
              min={5}
              value={season.check_interval_seconds}
              onChange={(e) =>
                setSeason({
                  ...season,
                  check_interval_seconds: Math.max(5, Number(e.target.value) || 300),
                })
              }
              className="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-600">默认合集排序方式</label>
            <select
              value={season.default_sort_mode}
              onChange={(e) => setSeason({ ...season, default_sort_mode: e.target.value as SortMode })}
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
            >
              <option value="tail">追尾（不重排）</option>
              <option value="top">新稿置顶</option>
            </select>
          </div>
        </div>
      </section>

      {/* 5. 只读引导路径信息 */}
      <section className="rounded-2xl border border-slate-200 bg-slate-50 p-4 text-xs text-slate-600">
        <div className="mb-2 font-semibold text-slate-700">宿主机/容器只读引导路径（由启动配置固定）</div>
        <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
          <div>录播根目录：{settings.readonly_paths.recordings_root}</div>
          <div>状态库路径：{settings.readonly_paths.db_path}</div>
          <div>日志目录：{settings.readonly_paths.log_dir}</div>
          <div>封面持久化目录：{settings.readonly_paths.covers_dir}</div>
        </div>
      </section>

      {/* B 站账号登录弹窗 */}
      <BilibiliLoginModal
        open={loginModalOpen}
        initialFilename={loginTargetFilename}
        defaultSetAsDefault={cookieList.length === 0 || !cookieList.some((c) => c.is_default)}
        onClose={() => setLoginModalOpen(false)}
        onSuccess={handleLoginSuccess}
      />

      {/* 导入备份弹窗 */}
      {importOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
          <div className="w-full max-w-xl rounded-2xl bg-white p-5 shadow-xl">
            <h3 className="text-base font-semibold text-slate-900">导入业务配置备份</h3>
            <p className="mt-1 text-xs text-slate-500">
              支持导入导出的 JSON / TOML 备份或一期 app.toml，将校验后覆盖 SQLite 业务配置。
            </p>
            <div className="mt-3 flex gap-3 text-xs">
              <label className="inline-flex items-center gap-1.5">
                <input
                  type="radio"
                  checked={importFormat === 'json'}
                  onChange={() => setImportFormat('json')}
                />
                JSON 格式
              </label>
              <label className="inline-flex items-center gap-1.5">
                <input
                  type="radio"
                  checked={importFormat === 'toml'}
                  onChange={() => setImportFormat('toml')}
                />
                TOML 格式
              </label>
            </div>
            <textarea
              rows={10}
              value={importText}
              onChange={(e) => setImportText(e.target.value)}
              placeholder="粘贴 JSON 或 TOML 备份文本..."
              className="mt-3 w-full rounded-lg border border-slate-300 p-2.5 font-mono text-xs"
            />
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setImportOpen(false)}
                className="rounded-lg border border-slate-300 px-4 py-1.5 text-sm text-slate-700"
              >
                取消
              </button>
              <button
                type="button"
                disabled={importing || !importText.trim()}
                onClick={handleImport}
                className="rounded-lg bg-indigo-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                {importing ? '导入中...' : '校验并覆盖导入'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
