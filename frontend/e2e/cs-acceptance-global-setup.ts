import { loadAcceptanceProfile } from './cs-acceptance-profile'

export default async function csAcceptancePreflight(): Promise<void> {
  // 必须先核对非生产目标、同租户三角色、外置登录态与发布版本，再启动 Chromium。
  // 加载过程不会打印登录态、Cookie 或令牌。
  loadAcceptanceProfile()
}
