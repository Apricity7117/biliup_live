import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { App } from './App'

function mockJson(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('App 全页面导航与关键交互联调', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('渲染总览看板、切换房间合集视图、打开演练预览并展示任务与自检', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.endsWith('/api/v1/auth/status')) {
        return mockJson({ token_enabled: false, authenticated: true })
      }
      if (url.endsWith('/api/v1/runtime/status')) {
        return mockJson({
          daemon_running: true,
          paused: false,
          is_busy: false,
          current_stage: 'idle',
          active_job_kind: null,
          last_run_started_at: null,
          last_run_finished_at: null,
          last_run_summary: null,
          last_error: null,
          next_run_at: null,
          version: '0.1.0',
          scan_interval_seconds: 300,
          rooms_total: 2,
          rooms_enabled: 2,
          failed_files_count: 1,
          oversize_files_count: 0,
          pending_seasons_count: 1,
          failed_seasons_count: 0,
        })
      }
      if (url.endsWith('/api/v1/bililive/status')) {
        return mockJson({
          configured: true,
          reachable: true,
          base_url: 'http://127.0.0.1:8080',
          app_version: 'v0.9.0-rc.6-apricity.1',
          total_rooms: 5,
          recording_rooms: 1,
          pipeline_running: 0,
          pipeline_pending: 0,
        })
      }
      if (url.endsWith('/api/v1/settings')) {
        return mockJson({
          app_runtime: { scan_interval_seconds: 300, file_stable_seconds: 180 },
          bililive: {
            base_url: 'http://127.0.0.1:8080',
            timeout_seconds: 10,
            path_prefix_from: '',
            fail_closed_on_unreachable: true,
          },
          upload: {
            default_cookie: '/data/cookies/main.json',
            default_cover: null,
            default_tid: 65,
            default_tid_v2: null,
            default_copyright: 2,
            default_tags: ['直播回放'],
            default_source: '{platform}直播',
            default_desc: '{display_name}的直播回放',
            default_dynamic: '',
            default_title_template: '{display_name}的直播回放_{date}',
            default_dtime_seconds: null,
            default_no_reprint: false,
            default_dolby: false,
            default_lossless_music: false,
            default_charging_pay: false,
            default_up_selection_reply: false,
            default_up_close_reply: false,
            default_up_close_danmu: false,
            max_parts_per_video: 195,
            min_file_size_mb: 5,
            max_file_size_gib: 16,
            lines: ['bda2', 'tx'],
            limit: 3,
            submit: null,
            file_interval_seconds: 180,
            rate_limit_backoff_minutes: [5, 10, 20, 40],
            rate_limit_abort_streak: 3,
            delete_after_upload: true,
            verify_remote_parts_before_append: true,
            remote_part_check_fail_policy: 'abort',
          },
          season: {
            check_interval_seconds: 300,
            default_section_title: '正片',
            default_sort_mode: 'tail',
          },
          readonly_paths: {
            recordings_root: '/srv/bililive',
            db_path: '/app/data/biliup_live.db',
            log_dir: '/app/logs',
            compatibility_path: '/app/configs/compatibility.toml',
            biliup_bin: 'biliup',
            ffmpeg_bin: 'ffmpeg',
            cookies_dir: '/data/cookies',
            covers_dir: '/app/data/covers',
          },
        })
      }
      if (url.endsWith('/api/v1/rooms')) {
        return mockJson([
          {
            config: {
              platform: '抖音',
              alias: '主号',
              enabled: true,
              display_name: '合集主播',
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
              archive_mode: 'shared_season',
              season_id: 100001,
              section_id: 200001,
              season_name: '合集A',
              section_title: '正片',
              sort_mode: 'tail',
            },
            effective: {
              display_name: '合集主播',
              title_template: '{display_name}的直播回放_{date}',
              cookie: '/data/cookies/main.json',
              cover: null,
              tid: 65,
              tid_v2: null,
              copyright: 2,
              tags: ['直播回放'],
              source: '{platform}直播',
              desc: '{display_name}的直播回放',
              dynamic: '',
              dtime_seconds: null,
              no_reprint: false,
              dolby: false,
              lossless_music: false,
              charging_pay: false,
              up_selection_reply: false,
              up_close_reply: false,
              up_close_danmu: false,
              is_only_self: false,
              max_parts_per_video: 195,
              submit: null,
              archive_mode: 'shared_season',
              archive_scope_type: 'section',
              archive_key: 'section:200001',
              has_season_target: true,
              season_id: 100001,
              section_id: 200001,
              season_name: '合集A',
              section_title: '正片',
              sort_mode: 'tail',
            },
            archive: {
              archive_key: 'section:200001',
              scope_type: 'section',
              season_id: 100001,
              section_id: 200001,
              season_name: '合集A',
              section_title: '正片',
              active_bvid: 'BV1SHARED99',
              part_count: 18,
              max_parts_per_video: 195,
              last_synced_at: null,
              updated_at: null,
              member_rooms: ['抖音/主号', 'B站/副号'],
              cookie: '/data/cookies/main.json',
            },
          },
        ])
      }
      if (url.endsWith('/api/v1/archives')) {
        return mockJson([
          {
            archive_key: 'section:200001',
            scope_type: 'section',
            season_name: '合集A',
            active_bvid: 'BV1SHARED99',
            part_count: 18,
            max_parts_per_video: 195,
            member_rooms: ['抖音/主号', 'B站/副号'],
          },
        ])
      }
      if (url.includes('/api/v1/cookies')) return mockJson([])
      if (url.endsWith('/api/v1/covers')) return mockJson([])
      if (url.includes('/api/v1/biliup/categories')) return mockJson({ total: 0, tree: [], items: [] })
      if (url.includes('/api/v1/runtime/dry-run')) {
        return mockJson({
          bililive_unreachable: false,
          total_candidates: 1,
          warnings: [],
          actions: [
            {
              platform: '抖音',
              alias: '主号',
              archive_key: 'section:200001',
              file_name: '[2026-12-30 10-00-00][主号].mp4',
              file_path: '/srv/bililive/抖音/主号/videos/[2026-12-30 10-00-00][主号].mp4',
              action: 'append',
              needs_remux: false,
              target_bvid: 'BV1SHARED99',
              planned_title: null,
              outcome: 'dry_run',
              detail: '预计追加到 BV1SHARED99（当前 18 P）',
            },
          ],
          season_messages: [],
          skipped_summary: {},
        })
      }
      if (url.includes('/api/v1/tasks/files')) return mockJson([])
      if (url.includes('/api/v1/tasks/seasons')) return mockJson([])
      if (url.endsWith('/api/v1/system/doctor')) {
        return mockJson({
          overall: 'OK',
          checks: [{ item: 'biliup CLI', status: 'OK', detail: '1.5.1' }],
        })
      }
      if (url.includes('/api/v1/system/logs')) {
        return mockJson({ file: 'biliup_live.log', total_returned: 1, lines: ['[INFO] ready'] })
      }
      return mockJson({})
    })

    render(<App />)

    // 1. 总览看板展示共享合集活跃稿件进度
    await waitFor(() => expect(screen.getByText('BV1SHARED99')).toBeInTheDocument())
    expect(screen.getByText('18 / 195 P')).toBeInTheDocument()

    // 2. 切换至「房间与合集」页并验证分组视图与表格视图
    fireEvent.click(screen.getAllByText('房间与合集')[0])
    await waitFor(() => expect(screen.getByText('合集：合集A / 正片')).toBeInTheDocument())
    fireEvent.click(screen.getByText('房间表格视图'))
    expect(screen.getByText('合集A（共享）')).toBeInTheDocument()

    // 3. 打开顶部演练预览弹窗并执行演练
    fireEvent.click(screen.getByText('演练预览'))
    fireEvent.click(screen.getByText('运行演练预览'))
    await waitFor(() => expect(screen.getByText(/预计追加到 BV1SHARED99/)).toBeInTheDocument())
    fireEvent.click(screen.getByText('关闭'))

    // 4. 切换至「全局配置与凭证」页确认已改为 B 站登录入口
    fireEvent.click(screen.getAllByText('全局配置与凭证')[0])
    await waitFor(() => expect(screen.getByText('B 站账号凭证管理')).toBeInTheDocument())
    expect(screen.getByText('登录 B 站账号')).toBeInTheDocument()
    expect(screen.queryByText('上传凭证 JSON')).not.toBeInTheDocument()

    // 5. 切换至「日志与自检」页查看 doctor 与日志
    fireEvent.click(screen.getAllByText('日志与自检')[0])
    await waitFor(() => expect(screen.getByText('biliup CLI')).toBeInTheDocument())
    expect(screen.getByText('[INFO] ready')).toBeInTheDocument()
  })
})
