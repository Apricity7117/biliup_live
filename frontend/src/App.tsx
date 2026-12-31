import { useCallback, useEffect, useState } from 'react'
import {
  Activity,
  FolderKanban,
  LayoutDashboard,
  ListTodo,
  Settings,
  Stethoscope,
} from 'lucide-react'
import { ApiError, api } from './api/client'
import type {
  ArchiveTargetView,
  AuthStatus,
  BililiveStatus,
  CategoryGroup,
  CookieAccountInfo,
  CoverItem,
  GlobalSettingsResponse,
  RoomDetailView,
  RuntimeStatus,
} from './api/types'
import { DryRunModal } from './components/DryRunModal'
import { LoginGate } from './components/LoginGate'
import { TopStatusBar } from './components/TopStatusBar'
import { OverviewPage } from './pages/OverviewPage'
import { RoomsPage } from './pages/RoomsPage'
import { SettingsPage } from './pages/SettingsPage'
import { SystemPage } from './pages/SystemPage'
import { TasksPage } from './pages/TasksPage'

type NavTab = 'overview' | 'rooms' | 'settings' | 'tasks' | 'system'

const NAV_ITEMS: { id: NavTab; label: string; icon: typeof LayoutDashboard }[] = [
  { id: 'overview', label: '总览看板', icon: LayoutDashboard },
  { id: 'rooms', label: '房间与合集', icon: FolderKanban },
  { id: 'settings', label: '全局配置与凭证', icon: Settings },
  { id: 'tasks', label: '任务队列', icon: ListTodo },
  { id: 'system', label: '日志与自检', icon: Stethoscope },
]

export function App() {
  const [auth, setAuth] = useState<AuthStatus | null>(null)
  const [activeTab, setActiveTab] = useState<NavTab>('overview')

  const [runtime, setRuntime] = useState<RuntimeStatus | null>(null)
  const [bililive, setBililive] = useState<BililiveStatus | null>(null)
  const [settings, setSettings] = useState<GlobalSettingsResponse | null>(null)
  const [rooms, setRooms] = useState<RoomDetailView[]>([])
  const [archives, setArchives] = useState<ArchiveTargetView[]>([])
  const [cookies, setCookies] = useState<CookieAccountInfo[]>([])
  const [covers, setCovers] = useState<CoverItem[]>([])
  const [categoriesTree, setCategoriesTree] = useState<CategoryGroup[]>([])
  const [categoriesError, setCategoriesError] = useState<string | null>(null)

  const [dryRunOpen, setDryRunOpen] = useState(false)
  const [dryRunAlias, setDryRunAlias] = useState('')
  const [busyTopAction, setBusyTopAction] = useState(false)
  const [globalError, setGlobalError] = useState<string | null>(null)

  const checkAuth = useCallback(async () => {
    const st = await api.getAuthStatus()
    setAuth(st)
  }, [])

  const loadCoreData = useCallback(async () => {
    try {
      const [rt, bl, cfg, rmList, arcList, ckList, covList] = await Promise.all([
        api.getRuntimeStatus(),
        api.getBililiveStatus(),
        api.getSettings(),
        api.listRooms(),
        api.listArchives(),
        api.listCookies('none'),
        api.listCovers(),
      ])
      setRuntime(rt)
      setBililive(bl)
      setSettings(cfg)
      setRooms(rmList)
      setArchives(arcList)
      setCookies(ckList)
      setCovers(covList)
      setGlobalError(null)
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setAuth({ token_enabled: true, authenticated: false })
        return
      }
      setGlobalError(err instanceof Error ? err.message : '加载后端数据失败')
    }
  }, [])

  const loadCategories = useCallback(async () => {
    try {
      const res = await api.getCategories()
      setCategoriesTree(res.tree)
      setCategoriesError(null)
    } catch (err) {
      setCategoriesTree([])
      setCategoriesError(err instanceof Error ? err.message : '无法加载分区列表')
    }
  }, [])

  useEffect(() => {
    void checkAuth()
  }, [checkAuth])

  useEffect(() => {
    if (!auth?.authenticated) return
    void loadCoreData()
    void loadCategories()
  }, [auth?.authenticated, loadCoreData, loadCategories])

  // 定时轮询顶部运行态状态栏（每 5 秒）
  useEffect(() => {
    if (!auth?.authenticated) return
    const timer = window.setInterval(() => {
      void api
        .getRuntimeStatus()
        .then(setRuntime)
        .catch(() => {})
    }, 5000)
    return () => window.clearInterval(timer)
  }, [auth?.authenticated])

  const handleTogglePause = async () => {
    if (!runtime) return
    setBusyTopAction(true)
    try {
      const next = runtime.paused ? await api.resumeDaemon() : await api.pauseDaemon()
      setRuntime((prev) => (prev ? { ...prev, ...next } : next))
    } finally {
      setBusyTopAction(false)
    }
  }

  const handleQuickSync = async () => {
    setBusyTopAction(true)
    setGlobalError(null)
    try {
      await api.triggerSync({ async_mode: true, force_season_check: true })
      const rt = await api.getRuntimeStatus()
      setRuntime(rt)
    } catch (err) {
      setGlobalError(err instanceof Error ? err.message : '触发同步失败')
    } finally {
      setBusyTopAction(false)
    }
  }

  const handleUploadCover = async (file: File) => {
    const item = await api.uploadCover(file)
    setCovers((prev) => [item, ...prev.filter((c) => c.path !== item.path)])
    return item
  }

  if (auth === null) {
    return (
      <div className="flex min-h-screen items-center justify-center text-sm text-slate-500">
        正在连接 biliup-live 服务...
      </div>
    )
  }

  if (auth.token_enabled && !auth.authenticated) {
    return (
      <LoginGate
        onSuccess={() => {
          setAuth({ token_enabled: true, authenticated: true })
        }}
      />
    )
  }

  return (
    <div className="flex min-h-screen bg-slate-50">
      {/* 左侧导航栏 */}
      <aside className="hidden w-56 shrink-0 flex-col border-r border-slate-200 bg-white md:flex">
        <div className="flex items-center gap-2.5 border-b border-slate-200 px-5 py-4">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600 text-white">
            <Activity className="h-4 w-4" />
          </div>
          <div>
            <div className="text-sm font-bold text-slate-900">biliup-live</div>
            <div className="text-[11px] text-slate-400">v{runtime?.version ?? '0.1.0'} 运维台</div>
          </div>
        </div>
        <nav className="flex-1 space-y-1 p-3">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon
            const active = activeTab === item.id
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setActiveTab(item.id)}
                className={`flex w-full items-center gap-2.5 rounded-xl px-3 py-2.5 text-sm font-medium transition ${
                  active
                    ? 'bg-indigo-50 text-indigo-700'
                    : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                }`}
              >
                <Icon className="h-4 w-4" />
                {item.label}
              </button>
            )
          })}
        </nav>
      </aside>

      {/* 右侧主内容 */}
      <div className="flex min-w-0 flex-1 flex-col">
        <TopStatusBar
          status={runtime}
          tokenEnabled={auth.token_enabled}
          busyAction={busyTopAction}
          onTogglePause={handleTogglePause}
          onOpenDryRun={() => {
            setDryRunAlias('')
            setDryRunOpen(true)
          }}
          onQuickSync={handleQuickSync}
          onLogout={async () => {
            await api.logout()
            setAuth({ token_enabled: auth.token_enabled, authenticated: !auth.token_enabled })
          }}
        />

        {/* 移动端顶部导航 */}
        <div className="flex gap-1 overflow-x-auto border-b border-slate-200 bg-white px-3 py-2 md:hidden">
          {NAV_ITEMS.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setActiveTab(item.id)}
              className={`shrink-0 rounded-lg px-3 py-1.5 text-xs font-medium ${
                activeTab === item.id ? 'bg-indigo-600 text-white' : 'bg-slate-100 text-slate-600'
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>

        <main className="mx-auto w-full max-w-6xl flex-1 p-4 sm:p-6">
          {globalError && (
            <div className="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-2.5 text-xs text-rose-700">
              {globalError}
            </div>
          )}

          {activeTab === 'overview' && (
            <OverviewPage
              runtime={runtime}
              bililive={bililive}
              archives={archives}
              cookies={cookies}
              onRefresh={() => void loadCoreData()}
              onNavigate={setActiveTab}
            />
          )}

          {activeTab === 'rooms' && settings && (
            <RoomsPage
              rooms={rooms}
              globalUpload={settings.upload}
              cookies={cookies}
              covers={covers}
              categoriesTree={categoriesTree}
              categoriesError={categoriesError}
              onRefresh={() => void loadCoreData()}
              onUploadCover={handleUploadCover}
              onOpenDryRunForRoom={(aliasKey) => {
                setDryRunAlias(aliasKey)
                setDryRunOpen(true)
              }}
            />
          )}

          {activeTab === 'settings' && settings && (
            <SettingsPage
              settings={settings}
              cookies={cookies}
              covers={covers}
              categoriesTree={categoriesTree}
              categoriesError={categoriesError}
              onRefreshAll={() => {
                void loadCoreData()
                void loadCategories()
              }}
              onUploadCover={handleUploadCover}
            />
          )}

          {activeTab === 'tasks' && <TasksPage onChanged={() => void loadCoreData()} />}

          {activeTab === 'system' && <SystemPage />}
        </main>
      </div>

      <DryRunModal
        open={dryRunOpen}
        initialAlias={dryRunAlias}
        rooms={rooms}
        onClose={() => setDryRunOpen(false)}
        onTriggeredSync={() => {
          void loadCoreData()
        }}
      />
    </div>
  )
}
export default App
