import { useCallback, useEffect, useRef, useState } from 'react'
import {
  CheckCircle2,
  Cookie,
  Loader2,
  QrCode,
  RefreshCw,
  Smartphone,
  X,
} from 'lucide-react'
import { QRCodeSVG } from 'qrcode.react'
import { api } from '../api/client'
import type { CookieAccountInfo, QrLoginPollStatus } from '../api/types'

type LoginTab = 'qrcode' | 'web_cookies' | 'sms'

interface BilibiliLoginModalProps {
  open: boolean
  initialFilename?: string
  defaultSetAsDefault?: boolean
  onClose: () => void
  onSuccess: (account: CookieAccountInfo) => void
}

const POLL_INTERVAL_MS = 2000

export function BilibiliLoginModal({
  open,
  initialFilename = '',
  defaultSetAsDefault = false,
  onClose,
  onSuccess,
}: BilibiliLoginModalProps) {
  const [tab, setTab] = useState<LoginTab>('qrcode')
  const [filename, setFilename] = useState(initialFilename)
  const [setAsDefault, setSetAsDefault] = useState(defaultSetAsDefault)

  // 扫码登录状态
  const [qrUrl, setQrUrl] = useState('')
  const [qrStatus, setQrStatus] = useState<QrLoginPollStatus | 'loading' | 'error'>('loading')
  const [qrMessage, setQrMessage] = useState('正在获取登录二维码...')
  const [qrRefreshSeed, setQrRefreshSeed] = useState(0)

  // 网页 Cookie 登录状态
  const [cookieInputMode, setCookieInputMode] = useState<'raw' | 'fields'>('raw')
  const [rawCookie, setRawCookie] = useState('')
  const [sessdata, setSessdata] = useState('')
  const [biliJct, setBiliJct] = useState('')
  const [cookieSubmitting, setCookieSubmitting] = useState(false)

  // 短信验证码登录状态
  const [countryCode, setCountryCode] = useState('86')
  const [phone, setPhone] = useState('')
  const [smsCode, setSmsCode] = useState('')
  const [smsSessionId, setSmsSessionId] = useState<string | null>(null)
  const [smsSending, setSmsSending] = useState(false)
  const [smsSubmitting, setSmsSubmitting] = useState(false)
  const [smsCooldown, setSmsCooldown] = useState(0)
  const [smsHint, setSmsHint] = useState<string | null>(null)
  const [smsRecaptchaRequired, setSmsRecaptchaRequired] = useState(false)

  const [error, setError] = useState<string | null>(null)

  const filenameRef = useRef(filename)
  const setAsDefaultRef = useRef(setAsDefault)
  const onSuccessRef = useRef(onSuccess)
  const onCloseRef = useRef(onClose)

  useEffect(() => {
    filenameRef.current = filename
  }, [filename])

  useEffect(() => {
    setAsDefaultRef.current = setAsDefault
  }, [setAsDefault])

  useEffect(() => {
    onSuccessRef.current = onSuccess
    onCloseRef.current = onClose
  }, [onSuccess, onClose])

  // 打开弹窗时初始化表单状态
  useEffect(() => {
    if (!open) return
    setTab('qrcode')
    setFilename(initialFilename)
    setSetAsDefault(defaultSetAsDefault)
    setError(null)
    setRawCookie('')
    setSessdata('')
    setBiliJct('')
    setSmsCode('')
    setSmsSessionId(null)
    setSmsHint(null)
    setSmsRecaptchaRequired(false)
    setQrRefreshSeed((s) => s + 1)
  }, [open, initialFilename, defaultSetAsDefault])

  // 短信重发倒计时
  useEffect(() => {
    if (!open || smsCooldown <= 0) return
    const timer = window.setInterval(() => {
      setSmsCooldown((prev) => (prev <= 1 ? 0 : prev - 1))
    }, 1000)
    return () => window.clearInterval(timer)
  }, [open, smsCooldown])

  // 扫码登录生命周期：拉取二维码并定时短轮询
  useEffect(() => {
    if (!open || tab !== 'qrcode') return

    const controller = new AbortController()
    let pollTimer: number | null = null
    let cancelled = false

    const clearTimer = () => {
      if (pollTimer !== null) {
        window.clearTimeout(pollTimer)
        pollTimer = null
      }
    }

    const startFlow = async () => {
      setQrUrl('')
      setQrStatus('loading')
      setQrMessage('正在获取登录二维码...')
      setError(null)

      try {
        const started = await api.startQrLogin(controller.signal)
        if (cancelled) return
        setQrUrl(started.qr_url)
        setQrStatus('pending')
        setQrMessage('请打开手机哔哩哔哩 App 扫一扫二维码')

        const schedulePoll = (sessionId: string) => {
          pollTimer = window.setTimeout(async () => {
            if (cancelled) return
            try {
              const res = await api.pollQrLogin(
                {
                  session_id: sessionId,
                  filename: filenameRef.current.trim() || null,
                  set_as_default: setAsDefaultRef.current,
                },
                controller.signal,
              )
              if (cancelled) return
              setQrStatus(res.status)
              setQrMessage(res.message)

              if (res.status === 'confirmed' && res.account) {
                onSuccessRef.current(res.account)
                onCloseRef.current()
                return
              }
              if (res.status === 'expired') {
                setQrUrl('')
                return
              }
              schedulePoll(sessionId)
            } catch (err) {
              if (cancelled || controller.signal.aborted) return
              setQrStatus('error')
              setQrUrl('')
              const msg = err instanceof Error ? err.message : '轮询扫码状态失败'
              setQrMessage(msg)
              setError(msg)
            }
          }, POLL_INTERVAL_MS)
        }

        schedulePoll(started.session_id)
      } catch (err) {
        if (cancelled || controller.signal.aborted) return
        setQrStatus('error')
        setQrUrl('')
        const msg = err instanceof Error ? err.message : '获取登录二维码失败'
        setQrMessage(msg)
        setError(msg)
      }
    }

    void startFlow()

    return () => {
      cancelled = true
      clearTimer()
      controller.abort()
    }
  }, [open, tab, qrRefreshSeed])

  const handleRefreshQr = useCallback(() => {
    setError(null)
    setQrRefreshSeed((s) => s + 1)
  }, [])

  const handleWebCookieSubmit = async () => {
    setCookieSubmitting(true)
    setError(null)
    try {
      const account = await api.loginByWebCookies({
        raw_cookie: cookieInputMode === 'raw' ? rawCookie.trim() : null,
        sessdata: cookieInputMode === 'fields' ? sessdata.trim() : null,
        bili_jct: cookieInputMode === 'fields' ? biliJct.trim() : null,
        filename: filename.trim() || null,
        set_as_default: setAsDefault,
      })
      onSuccess(account)
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : '网页 Cookie 登录失败')
    } finally {
      setCookieSubmitting(false)
    }
  }

  const handleSendSms = async () => {
    if (!phone.trim()) {
      setError('请先输入手机号')
      return
    }
    setSmsSending(true)
    setError(null)
    setSmsHint(null)
    setSmsRecaptchaRequired(false)
    try {
      const cid = Number(countryCode.trim()) || 86
      const res = await api.sendSmsLoginCode(phone.trim(), cid)
      if (res.status === 'sent' && res.session_id) {
        setSmsSessionId(res.session_id)
        setSmsHint(res.message)
        setSmsCooldown(60)
      } else {
        setSmsRecaptchaRequired(true)
        setSmsHint(res.message)
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : '发送短信验证码失败')
    } finally {
      setSmsSending(false)
    }
  }

  const handleSmsVerifySubmit = async () => {
    if (!smsSessionId) {
      setError('请先点击发送短信验证码')
      return
    }
    setSmsSubmitting(true)
    setError(null)
    try {
      const account = await api.verifySmsLogin({
        session_id: smsSessionId,
        code: smsCode.trim(),
        filename: filename.trim() || null,
        set_as_default: setAsDefault,
      })
      onSuccess(account)
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : '短信验证码登录失败')
    } finally {
      setSmsSubmitting(false)
    }
  }

  if (!open) return null

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="登录 B 站账号"
        className="w-full max-w-lg rounded-2xl bg-white shadow-2xl"
      >
        {/* 弹窗标题栏 */}
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
          <div>
            <h3 className="text-base font-semibold text-slate-900">
              {initialFilename ? `重新登录（更新 ${initialFilename}）` : '登录 B 站账号'}
            </h3>
            <p className="mt-0.5 text-xs text-slate-500">
              登录完成后将自动保存为 biliup 兼容凭证并仅存服务端，前端不回传密钥。
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭登录弹窗"
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* 登录方式 Tab */}
        <div className="border-b border-slate-200 bg-slate-50/70 px-5 pt-3">
          <div className="flex gap-1">
            <button
              type="button"
              onClick={() => {
                setTab('qrcode')
                setError(null)
              }}
              className={`inline-flex items-center gap-1.5 rounded-t-lg border-b-2 px-3 py-2 text-xs font-medium transition ${
                tab === 'qrcode'
                  ? 'border-indigo-600 bg-white text-indigo-700'
                  : 'border-transparent text-slate-600 hover:text-slate-900'
              }`}
            >
              <QrCode className="h-3.5 w-3.5" />
              扫码登录
            </button>
            <button
              type="button"
              onClick={() => {
                setTab('web_cookies')
                setError(null)
              }}
              className={`inline-flex items-center gap-1.5 rounded-t-lg border-b-2 px-3 py-2 text-xs font-medium transition ${
                tab === 'web_cookies'
                  ? 'border-indigo-600 bg-white text-indigo-700'
                  : 'border-transparent text-slate-600 hover:text-slate-900'
              }`}
            >
              <Cookie className="h-3.5 w-3.5" />
              网页 Cookie 登录
            </button>
            <button
              type="button"
              onClick={() => {
                setTab('sms')
                setError(null)
              }}
              className={`inline-flex items-center gap-1.5 rounded-t-lg border-b-2 px-3 py-2 text-xs font-medium transition ${
                tab === 'sms'
                  ? 'border-indigo-600 bg-white text-indigo-700'
                  : 'border-transparent text-slate-600 hover:text-slate-900'
              }`}
            >
              <Smartphone className="h-3.5 w-3.5" />
              短信验证码登录
            </button>
          </div>
        </div>

        {/* 主体内容区 */}
        <div className="space-y-4 p-5">
          {error && (
            <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
              {error}
            </div>
          )}

          {/* 1. 扫码登录 */}
          {tab === 'qrcode' && (
            <div className="flex flex-col items-center py-2">
              <div className="relative flex h-56 w-56 items-center justify-center rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
                {qrStatus === 'loading' && (
                  <div className="flex flex-col items-center gap-2 text-xs text-slate-500">
                    <Loader2 className="h-6 w-6 animate-spin text-indigo-600" />
                    <span>正在获取二维码...</span>
                  </div>
                )}

                {qrUrl && (qrStatus === 'pending' || qrStatus === 'scanned') && (
                  <QRCodeSVG value={qrUrl} size={192} level="M" />
                )}

                {(qrStatus === 'expired' || qrStatus === 'error') && (
                  <div className="flex flex-col items-center gap-3 px-4 text-center">
                    <span className="text-xs text-rose-600">{qrMessage}</span>
                    <button
                      type="button"
                      onClick={handleRefreshQr}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700"
                    >
                      <RefreshCw className="h-3.5 w-3.5" />
                      重新获取二维码
                    </button>
                  </div>
                )}

                {qrStatus === 'confirmed' && (
                  <div className="flex flex-col items-center gap-2 text-emerald-600">
                    <CheckCircle2 className="h-10 w-10" />
                    <span className="text-xs font-medium">登录成功</span>
                  </div>
                )}
              </div>

              <div className="mt-3 flex flex-col items-center gap-2 text-center">
                <span
                  className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-medium ${
                    qrStatus === 'scanned'
                      ? 'bg-amber-50 text-amber-700'
                      : qrStatus === 'confirmed'
                        ? 'bg-emerald-50 text-emerald-700'
                        : qrStatus === 'expired' || qrStatus === 'error'
                          ? 'bg-rose-50 text-rose-700'
                          : 'bg-slate-100 text-slate-700'
                  }`}
                >
                  {qrMessage}
                </span>

                {qrUrl && (qrStatus === 'pending' || qrStatus === 'scanned') && (
                  <button
                    type="button"
                    onClick={handleRefreshQr}
                    className="inline-flex items-center gap-1 text-xs text-slate-500 hover:text-indigo-600"
                  >
                    <RefreshCw className="h-3 w-3" />
                    刷新二维码
                  </button>
                )}
              </div>
            </div>
          )}

          {/* 2. 网页 Cookie 登录 */}
          {tab === 'web_cookies' && (
            <div className="space-y-3">
              <p className="text-xs leading-relaxed text-slate-600">
                在浏览器登录 B 站后复制请求头中的 Cookie，或分别填入 SESSDATA 与 bili_jct。
                服务端将自动换取支持刷新的完整 TV 端凭证。
              </p>

              <div className="flex gap-3 text-xs">
                <label className="inline-flex items-center gap-1.5 text-slate-700">
                  <input
                    type="radio"
                    checked={cookieInputMode === 'raw'}
                    onChange={() => setCookieInputMode('raw')}
                    className="accent-indigo-600"
                  />
                  粘贴整段 Cookie（自动提取）
                </label>
                <label className="inline-flex items-center gap-1.5 text-slate-700">
                  <input
                    type="radio"
                    checked={cookieInputMode === 'fields'}
                    onChange={() => setCookieInputMode('fields')}
                    className="accent-indigo-600"
                  />
                  分别填写字段
                </label>
              </div>

              {cookieInputMode === 'raw' ? (
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-600">
                    浏览器完整 Cookie
                  </label>
                  <textarea
                    rows={4}
                    value={rawCookie}
                    onChange={(e) => setRawCookie(e.target.value)}
                    placeholder="SESSDATA=...; bili_jct=...; DedeUserID=..."
                    className="w-full rounded-lg border border-slate-300 p-2.5 font-mono text-xs focus:border-indigo-500 focus:outline-none"
                  />
                </div>
              ) : (
                <div className="space-y-2.5">
                  <div>
                    <label className="mb-1 block text-xs font-medium text-slate-600">
                      SESSDATA
                    </label>
                    <input
                      type="password"
                      value={sessdata}
                      onChange={(e) => setSessdata(e.target.value)}
                      placeholder="粘贴 SESSDATA 值"
                      className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs focus:border-indigo-500 focus:outline-none"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-xs font-medium text-slate-600">
                      bili_jct
                    </label>
                    <input
                      type="password"
                      value={biliJct}
                      onChange={(e) => setBiliJct(e.target.value)}
                      placeholder="粘贴 bili_jct 值"
                      className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs focus:border-indigo-500 focus:outline-none"
                    />
                  </div>
                </div>
              )}

              <button
                type="button"
                disabled={
                  cookieSubmitting ||
                  (cookieInputMode === 'raw'
                    ? !rawCookie.trim()
                    : !sessdata.trim() || !biliJct.trim())
                }
                onClick={handleWebCookieSubmit}
                className="w-full rounded-lg bg-indigo-600 py-2 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                {cookieSubmitting ? '验证并换取凭证中...' : '确认登录'}
              </button>
            </div>
          )}

          {/* 3. 短信验证码登录 */}
          {tab === 'sms' && (
            <div className="space-y-3">
              <div className="grid grid-cols-4 gap-2">
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-600">区号</label>
                  <input
                    type="text"
                    value={countryCode}
                    onChange={(e) => setCountryCode(e.target.value)}
                    placeholder="86"
                    className="w-full rounded-lg border border-slate-300 px-2.5 py-2 text-xs"
                  />
                </div>
                <div className="col-span-3">
                  <label className="mb-1 block text-xs font-medium text-slate-600">手机号</label>
                  <div className="flex gap-2">
                    <input
                      type="tel"
                      value={phone}
                      onChange={(e) => setPhone(e.target.value)}
                      placeholder="输入绑定 B 站的手机号"
                      className="flex-1 rounded-lg border border-slate-300 px-3 py-2 text-xs"
                    />
                    <button
                      type="button"
                      disabled={smsSending || smsCooldown > 0 || !phone.trim()}
                      onClick={handleSendSms}
                      className="shrink-0 rounded-lg border border-slate-300 bg-slate-50 px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                    >
                      {smsSending
                        ? '发送中...'
                        : smsCooldown > 0
                          ? `${smsCooldown}s 后重发`
                          : '发送验证码'}
                    </button>
                  </div>
                </div>
              </div>

              {smsHint && (
                <div
                  className={`rounded-lg border px-3 py-2 text-xs ${
                    smsRecaptchaRequired
                      ? 'border-amber-200 bg-amber-50 text-amber-800'
                      : 'border-emerald-200 bg-emerald-50 text-emerald-800'
                  }`}
                >
                  <p>{smsHint}</p>
                  {smsRecaptchaRequired && (
                    <button
                      type="button"
                      onClick={() => {
                        setTab('qrcode')
                        setError(null)
                      }}
                      className="mt-1.5 font-medium text-indigo-700 underline hover:text-indigo-800"
                    >
                      立即切换至扫码登录
                    </button>
                  )}
                </div>
              )}

              <div>
                <label className="mb-1 block text-xs font-medium text-slate-600">短信验证码</label>
                <input
                  type="text"
                  value={smsCode}
                  onChange={(e) => setSmsCode(e.target.value)}
                  placeholder="输入 6 位短信验证码"
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"
                />
              </div>

              <button
                type="button"
                disabled={smsSubmitting || !smsSessionId || !smsCode.trim()}
                onClick={handleSmsVerifySubmit}
                className="w-full rounded-lg bg-indigo-600 py-2 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                {smsSubmitting ? '登录中...' : '验证码登录'}
              </button>
            </div>
          )}

          {/* 凭证保存选项 */}
          <div className="space-y-2.5 rounded-xl border border-slate-200 bg-slate-50/70 p-3">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-600">
                凭证文件名（可选，留空自动按 &lt;UID&gt;.json 保存）
              </label>
              <input
                type="text"
                value={filename}
                onChange={(e) => setFilename(e.target.value)}
                placeholder="例如 main.json，留空则按账号 UID 命名"
                className="w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-mono text-xs"
              />
            </div>
            <label className="inline-flex items-center gap-2 text-xs text-slate-700">
              <input
                type="checkbox"
                checked={setAsDefault}
                onChange={(e) => setSetAsDefault(e.target.checked)}
                className="accent-indigo-600"
              />
              登录成功后设为全局默认账号
            </label>
          </div>
        </div>
      </div>
    </div>
  )
}
