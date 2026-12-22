"use client";

/**
 * AuthGate — 全局路由守卫（客户端方案，未引入 middleware）
 *
 * 规则：
 * - /login、/register、/（统一门户主页）为公开页，直接放行；
 * - 其余路径：有 access token → 放行；无 token 时先试 HttpOnly Cookie
 *   静默续期（tryRefreshOnce，single-flight），仍失败 → 跳 / 统一门户，
 *   由门户引导进对应端登录（产品口径：未登录一律回门户；登录页无
 *   redirect 参数时默认进 /agent，闭环不受影响）。
 * - 检查期间渲染 null，避免受保护内容闪烁。
 *
 * 复用 lib/auth 的既有约定：token 存 sessionStorage（agent.access_token），
 * 401 时的兜底拦截仍在 `@/api/client` 的 handleAuthFailure，两者互补：
 * 这里拦"进入页面时就没有 token"，那里拦"请求中途 token 失效"。
 */
import { useEffect, useState, type ReactNode } from "react";
import { usePathname } from "next/navigation";
import { getAccessToken, tryRefreshOnce } from "@/lib/auth";

interface AuthGrant {
  pathname: string;
  accessToken: string;
}

export default function AuthGate({ children }: { children: ReactNode }) {
  const pathname = usePathname() || "/";
  // 公开页：登录、注册、统一门户主页（/）、SSO 回调页和单段分享页无需登录。
  // 回调页要用 code 换 token，此时必然还没有 token；若被守卫拦截会在
  // completeSsoLogin 之前被弹回门户，扫码登录闭环直接断裂。
  // 分享页只放开页面壳；分享内容仍必须由后端校验 X-Travel-Share-Token。
  const isTravelSharePage = /^\/travel\/share\/[^/]+\/?$/.test(pathname);
  const isPublic =
    pathname === "/login" ||
    pathname === "/register" ||
    pathname === "/login/sso/callback" ||
    pathname === "/" ||
    isTravelSharePage;
  const currentToken = isPublic ? null : getAccessToken();
  const [grant, setGrant] = useState<AuthGrant | null>(null);

  useEffect(() => {
    if (isPublic) {
      setGrant(null);
      return;
    }
    if (currentToken) {
      setGrant({ pathname, accessToken: currentToken });
      return;
    }
    setGrant(null);
    let cancelled = false;
    tryRefreshOnce().then((ok) => {
      if (cancelled) return;
      const refreshedToken = getAccessToken();
      if (ok && refreshedToken) {
        setGrant({ pathname, accessToken: refreshedToken });
      } else {
        // 未登录兜底：弹回统一门户，由用户选择助手入口进入带目标页的登录/注册流程。
        window.location.assign("/");
      }
    });
    return () => {
      cancelled = true;
    };
  }, [pathname, isPublic, currentToken]);

  // 授权结果绑定当前路径与会话令牌；旧路径上的 ok 状态不能放行新页面。
  const hasCurrentGrant = isPublic || (
    grant?.pathname === pathname && grant.accessToken === currentToken
  );
  if (isPublic) return <>{children}</>;
  if (!hasCurrentGrant) return null;
  return <>{children}</>;
}
