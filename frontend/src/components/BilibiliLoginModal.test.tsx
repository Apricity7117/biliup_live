import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { BilibiliLoginModal } from './BilibiliLoginModal'

function mockJson(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('BilibiliLoginModal 多方式 B 站登录交互', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('默认打开扫码登录、渲染二维码并在轮询确认后回调成功', async () => {
    let pollCalls = 0
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.endsWith('/api/v1/cookies/login/qrcode/start')) {
        return mockJson({
          session_id: 'qr-sess-1',
          qr_url: 'https://passport.bilibili.com/h5-app/passport/login/scan?auth_code=abc',
          expires_in: 180,
        })
      }
      if (url.endsWith('/api/v1/cookies/login/qrcode/poll')) {
        pollCalls += 1
        if (pollCalls === 1) {
          return mockJson({
            status: 'scanned',
            message: '已扫码，请在手机端点击确认登录',
            account: null,
          })
        }
        return mockJson({
          status: 'confirmed',
          message: '扫码登录成功',
          account: {
            filename: '952700.json',
            path: '/data/cookies/952700.json',
            size_bytes: 512,
            modified_at: '2026-12-31T00:00:00+00:00',
            is_default: true,
            used_by_rooms: [],
            auth_checked: true,
            logged_in: true,
            status: 'valid',
            uid: 952700,
            nickname: '测试主播',
            level: 6,
            online_verified: true,
            expires_at: null,
            verify_note: '',
            error: null,
          },
        })
      }
      return mockJson({})
    })

    const onSuccess = vi.fn()
    const onClose = vi.fn()

    render(
      <BilibiliLoginModal
        open
        defaultSetAsDefault
        onClose={onClose}
        onSuccess={onSuccess}
      />,
    )

    // 1. 拉取并渲染二维码 SVG
    await waitFor(() =>
      expect(screen.getByText('请打开手机哔哩哔哩 App 扫一扫二维码')).toBeInTheDocument(),
    )
    expect(document.querySelector('svg')).not.toBeNull()

    // 2. 等待轮询状态流转至已扫码与登录确认
    await waitFor(() => expect(onSuccess).toHaveBeenCalledTimes(1), { timeout: 6000 })
    expect(onSuccess.mock.calls[0][0].uid).toBe(952700)
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('支持切换至网页 Cookie 登录与短信登录（含风控切回扫码）', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.endsWith('/api/v1/cookies/login/qrcode/start')) {
        return mockJson({
          session_id: 'qr-sess-2',
          qr_url: 'https://passport.bilibili.com/scan?id=2',
          expires_in: 180,
        })
      }
      if (url.endsWith('/api/v1/cookies/login/sms/send')) {
        return mockJson({
          status: 'recaptcha_required',
          message: '当前触发 B 站滑块安全验证，建议改用「扫码登录」',
          session_id: null,
          recaptcha_url: 'https://example.com/recaptcha',
        })
      }
      if (url.endsWith('/api/v1/cookies/login/web-cookies')) {
        return mockJson({
          filename: 'web_main.json',
          path: '/data/cookies/web_main.json',
          size_bytes: 512,
          modified_at: '2026-12-31T00:00:00+00:00',
          is_default: false,
          used_by_rooms: [],
          auth_checked: true,
          logged_in: true,
          status: 'valid',
          uid: 10086,
          nickname: 'Cookie账号',
          level: 5,
          online_verified: true,
          expires_at: null,
          verify_note: '',
          error: null,
        })
      }
      return mockJson({})
    })

    const onSuccess = vi.fn()
    const onClose = vi.fn()

    render(<BilibiliLoginModal open onClose={onClose} onSuccess={onSuccess} />)
    await waitFor(() =>
      expect(screen.getByText('请打开手机哔哩哔哩 App 扫一扫二维码')).toBeInTheDocument(),
    )

    // 切换至短信验证码登录并验证触发滑块提示
    fireEvent.click(screen.getByText('短信验证码登录'))
    fireEvent.change(screen.getByPlaceholderText('输入绑定 B 站的手机号'), {
      target: { value: '13800138000' },
    })
    fireEvent.click(screen.getByText('发送验证码'))
    await waitFor(() => expect(screen.getByText('立即切换至扫码登录')).toBeInTheDocument())

    // 切换至网页 Cookie 登录并提交
    fireEvent.click(screen.getByText('网页 Cookie 登录'))
    fireEvent.change(screen.getByPlaceholderText('SESSDATA=...; bili_jct=...; DedeUserID=...'), {
      target: { value: 'SESSDATA=abc; bili_jct=def' },
    })
    fireEvent.click(screen.getByText('确认登录'))

    await waitFor(() => expect(onSuccess).toHaveBeenCalledTimes(1))
    expect(onSuccess.mock.calls[0][0].filename).toBe('web_main.json')
    expect(onClose).toHaveBeenCalledTimes(1)
  })
})
