'use client'

import type { ComponentProps, ReactNode } from 'react'
import Link from 'next/link'
import { CalendarDays, Plane, Settings, Sparkles } from 'lucide-react'
import MobileAssistantDrawer from '@/components/layout/MobileAssistantDrawer'

/** 抽屉导航三项（决策 4：旅游首页/旅行灵感/我的行程 + 账号设置跳平台统一账号页）。 */
function travelDrawerNav(close: () => void, interactive: boolean): ReactNode {
  const items = [
    { href: '/travel', label: '旅游首页', Icon: Plane },
    { href: '/travel/templates', label: '旅行灵感', Icon: Sparkles },
    { href: '/travel/itineraries', label: '我的行程', Icon: CalendarDays },
    { href: '/settings', label: '账号设置', Icon: Settings },
  ]
  return items.map(({ href, label, Icon }) => (
    <Link
      key={href}
      href={href}
      onClick={close}
      tabIndex={interactive ? 0 : -1}
      className="flex min-h-11 items-center gap-3 rounded-xl px-3 text-sm font-medium text-text-primary
        transition-colors hover:bg-accent/5 hover:text-accent"
    >
      <Icon size={18} className="text-text-muted" aria-hidden />
      {label}
    </Link>
  ))
}

/**
 * 旅游页面共用的个人侧栏入口。顶栏和只带底导的页面挂的是同一个侧栏：
 * 底导「我的」只派发开门信号，页面里必须有一份这个组件，按钮才有响应。
 */
export default function TravelPersonalDrawer(
  props: Pick<ComponentProps<typeof MobileAssistantDrawer>, 'historyContent' | 'hideTrigger'>,
) {
  return <MobileAssistantDrawer navContent={travelDrawerNav} {...props} />
}
