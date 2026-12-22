'use client'

import { useEffect, useRef, useState } from 'react'
import { PanelLeft } from 'lucide-react'
import { usePathname } from 'next/navigation'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import Sidebar from '@/components/layout/Sidebar'
import AuthGate from '@/components/AuthGate'
import { ToastProvider } from '@/components/shared/Toast'
import './globals.css'

export default function RootLayout({ children }: { children: React.ReactNode }) {
  const [sidebarOpen, setSidebarOpen] = useState(true)
  const pathname = usePathname()
  const [mobileNavPath, setMobileNavPath] = useState<string | null>(null)
  const mobileToggle = useRef<HTMLButtonElement>(null)
  const rail = useRef<HTMLDivElement>(null)
  const mobileNavOpen = mobileNavPath === pathname
  useEffect(() => {
    if (!mobileNavOpen) return
    const desktop = window.matchMedia('(min-width: 768px)')
    const resetOnDesktop = () => { if (desktop.matches) setMobileNavPath(null) }
    if (desktop.matches) {
      resetOnDesktop()
      return
    }
    rail.current?.querySelector<HTMLButtonElement>('button')?.focus()
    desktop.addEventListener('change', resetOnDesktop)
    return () => desktop.removeEventListener('change', resetOnDesktop)
  }, [mobileNavOpen])
  function closeMobileNav() {
    setMobileNavPath(null)
    mobileToggle.current?.focus()
  }


  useEffect(() => {
    const mediaQuery = window.matchMedia('(max-width: 767px)')
    const updateSidebar = () => setSidebarOpen(!mediaQuery.matches)
    updateSidebar()
    mediaQuery.addEventListener('change', updateSidebar)
    return () => mediaQuery.removeEventListener('change', updateSidebar)
  }, [])

  // React Query（2026-09-16 起）：轮询/缓存/去重统一收口，取代手写 setInterval。
  // refetchOnWindowFocus 开启 → 切回前台自动补一次刷新（此前手写在 gateway 页）。
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            retry: 1,
            refetchOnWindowFocus: true,
          },
        },
      }),
  )

  // /agent 走任务模式：全局控制台导航让位给页面自渲染的 TaskSidebar
  // （12 个业务入口在 TaskSidebar 上半区常驻，会话历史在下半区）。
  // 用精确匹配而非 startsWith —— /agent/tasks 仍走原控制台导航，避免扩大影响面。
  const isTaskMode = pathname === '/agent'
  // 登录页独立呈现：不渲染全局侧边栏（AuthGate 同样对其放行）
  const isLoginPage = pathname.startsWith('/login') || pathname === '/change-password'

  return (
    <html lang="zh-CN">
      <head>
        <title>Agent 管理端</title>
        <meta name="viewport" content="width=device-width, initial-scale=1" />
      </head>
      <body className="h-full flex bg-surface-root">
        <QueryClientProvider client={queryClient}>
          <AuthGate>
            {!isTaskMode && !isLoginPage && (
              <div
                ref={rail}
                className={`fixed inset-y-0 left-0 z-50 shrink-0 bg-surface-base md:static md:z-auto md:flex ${mobileNavOpen ? 'flex' : 'hidden'}`}
                onClick={(event) => {
                  if (mobileNavOpen && event.target instanceof Element && event.target.closest('a[href]')) {
                    setMobileNavPath(null)
                  }
                }}
                onKeyDown={(event) => {
                  if (mobileNavOpen && event.key === 'Escape') closeMobileNav()
                }}
              >
                <Sidebar
                  collapsed={!sidebarOpen && !mobileNavOpen}
                  onToggle={() => mobileNavOpen ? closeMobileNav() : setSidebarOpen((v) => !v)}
                />
              </div>
            )}
            <main className="flex-1 flex flex-col min-w-0">
              {!isTaskMode && !isLoginPage && (
                <div className="shrink-0 border-b border-border-subtle bg-surface-base px-3 md:hidden">
                  <button
                    ref={mobileToggle}
                    type="button"
                    aria-controls="admin-navigation"
                    aria-expanded={mobileNavOpen}
                    onClick={() => mobileNavOpen ? closeMobileNav() : setMobileNavPath(pathname)}
                    className="inline-flex min-h-11 items-center gap-2 px-1 text-sm text-text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                  >
                    <PanelLeft size={18} aria-hidden="true" />
                    导航
                  </button>
                </div>
              )}
              <ToastProvider>{children}</ToastProvider>
            </main>
          </AuthGate>
        </QueryClientProvider>
      </body>
    </html>
  )
}
