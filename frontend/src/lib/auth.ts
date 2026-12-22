/**
 * lib/auth.ts — 登录态管理（对接网关 + auth-service JWT 体系）
 *
 * 身份契约见 docs/contracts/identity-header-protocol.md；实现导航见 docs/auth/README.md。
 * - POST /api/auth/login  {username, password, deviceId?} → Result{data: LoginVO}
 *   LoginVO: { token, refreshToken(始终为 null，改走 HttpOnly Cookie),
 *              tokenType: "Bearer", expiresIn(ms), userInfo }
 * - POST /api/auth/refresh 凭 HttpOnly Cookie refresh_token_web 换新 token（令牌轮换）
 * - POST /api/auth/logout 吊销 web refresh Cookie 并写入网关黑名单
 *
 * Access token 策略：模块内存为主 + sessionStorage 兜底（刷新页面不丢，
 * 关闭标签页即失效；refresh_token 本身就在 HttpOnly Cookie 里，可静默续期）。
 */

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "";

const TOKEN_KEY = "agent.access_token";
const USER_KEY = "agent.user_info";
const DEVICE_KEY = "agent.device_id";
const EXPIRED_KEY = "agent.session_expired";
const SSO_PENDING_KEY = "agent.sso.pending";
const CLIENT_APP = "web";

export interface LoginResult {
  token: string;
  expiresIn?: number;
  /** 临时密码首次登录标记（P6.3）：true → 前端必须先进改密流程（TD-04） */
  mustChangePassword?: boolean;
  userInfo?: {
    userId?: string;
    username?: string;
    realName?: string;
    phone?: string;
    [k: string]: unknown;
  } | null;
}

export type SsoProvider = "feishu" | "wecom" | "dingtalk";

export interface SsoProviderOption {
  provider: SsoProvider;
  name: string;
}

let accessToken: string | null = null;
let loaded = false;

function isBrowser(): boolean {
  return typeof window !== "undefined";
}

/** 模块级 token 初始化（首次访问时从 sessionStorage 恢复） */
function ensureLoaded(): void {
  if (loaded || !isBrowser()) return;
  try {
    accessToken = sessionStorage.getItem(TOKEN_KEY);
  } catch {
    accessToken = null;
  }
  loaded = true;
}

export function getAccessToken(): string | null {
  ensureLoaded();
  return accessToken;
}

function setAccessToken(token: string | null): void {
  accessToken = token;
  if (!isBrowser()) return;
  try {
    if (token) sessionStorage.setItem(TOKEN_KEY, token);
    else sessionStorage.removeItem(TOKEN_KEY);
  } catch {
    /* 隐私模式等场景下静默降级为纯内存 */
  }
}

export function getCachedUser(): LoginResult["userInfo"] {
  if (!isBrowser()) return null;
  try {
    const raw = sessionStorage.getItem(USER_KEY);
    return raw ? (JSON.parse(raw) as LoginResult["userInfo"]) : null;
  } catch {
    return null;
  }
}

/** 设备 ID：前端生成并持久化，登录时携带（旧系统风控字段） */
export function getDeviceId(): string {
  if (!isBrowser()) return "";
  try {
    let id = localStorage.getItem(DEVICE_KEY);
    if (!id) {
      id =
        typeof crypto !== "undefined" && "randomUUID" in crypto
          ? crypto.randomUUID()
          : `dev-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
      localStorage.setItem(DEVICE_KEY, id);
    }
    return id;
  } catch {
    return "";
  }
}

/** 解析旧系统 Result 包裹：{code, message, data, timestamp} */
function unwrapResult<T>(body: { code?: number; message?: string; data?: T } | null): T {
  if (body && typeof body.code === "number" && body.code !== 200) {
    throw new Error(body.message || `认证失败（code=${body.code}）`);
  }
  if (!body || body.data == null) {
    throw new Error(body?.message || "认证响应缺少 data 字段");
  }
  return body.data;
}

/** 登录：成功后保存 access token 与用户信息（refresh_token 由后端种 HttpOnly Cookie） */
export async function login(username: string, password: string): Promise<LoginResult> {
  const res = await fetch(`${API_BASE}/api/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Client-App": CLIENT_APP },
    credentials: "include",
    body: JSON.stringify({ username, password, deviceId: getDeviceId(), clientId: CLIENT_APP }),
  });
  const body = await res.json().catch(() => null);
  const data = unwrapResult<LoginResult & { refreshToken?: string | null }>(body);
  if (!data.token) throw new Error("登录响应缺少 token");
  setAccessToken(data.token);
  if (isBrowser()) {
    try {
      sessionStorage.setItem(USER_KEY, JSON.stringify(data.userInfo ?? null));
      sessionStorage.removeItem(EXPIRED_KEY);
    } catch {
      /* ignore */
    }
  }
  return data;
}

/** 读取当前租户启用的扫码登录入口；未配置时返回空列表。 */
export async function getSsoProviders(): Promise<SsoProviderOption[]> {
  const res = await fetch(`${API_BASE}/api/auth/sso/providers`, {
    method: "GET",
    headers: { "X-Client-App": CLIENT_APP },
    credentials: "include",
  });
  const body = await res.json().catch(() => null);
  const data = unwrapResult<SsoProviderOption[]>(body);
  return Array.isArray(data)
    ? data.filter((item) => ["feishu", "wecom", "dingtalk"].includes(item.provider))
    : [];
}

function createSsoBrowserNonce(): string {
  if (!isBrowser() || typeof window.crypto?.getRandomValues !== "function") {
    throw new Error("当前浏览器无法安全发起扫码登录");
  }
  const bytes = window.crypto.getRandomValues(new Uint8Array(32));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function consumeSsoBrowserNonce(provider: SsoProvider): string | null {
  if (!isBrowser()) return null;
  try {
    const raw = sessionStorage.getItem(SSO_PENDING_KEY);
    sessionStorage.removeItem(SSO_PENDING_KEY);
    if (!raw) return null;
    const pending = JSON.parse(raw) as { provider?: unknown; nonce?: unknown };
    return pending.provider === provider
      && typeof pending.nonce === "string"
      && /^[0-9a-f]{64}$/.test(pending.nonce)
      ? pending.nonce
      : null;
  } catch {
    return null;
  }
}

/** 创建一次性扫码状态并取得平台授权地址。 */
export async function startSsoLogin(
  provider: SsoProvider,
  redirectTo: string,
): Promise<string> {
  const browserNonce = createSsoBrowserNonce();
  const res = await fetch(`${API_BASE}/api/auth/sso/${provider}/start`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Client-App": CLIENT_APP },
    credentials: "include",
    body: JSON.stringify({
      redirect_to: redirectTo,
      device_id: getDeviceId(),
      browser_nonce: browserNonce,
    }),
  });
  const body = await res.json().catch(() => null);
  const data = unwrapResult<{ authorizationUrl?: string }>(body);
  if (!data.authorizationUrl) throw new Error("登录链接缺少授权地址");
  try {
    sessionStorage.setItem(
      SSO_PENDING_KEY,
      JSON.stringify({ provider, nonce: browserNonce }),
    );
  } catch {
    throw new Error("当前浏览器无法安全保存扫码状态，请检查浏览器存储设置");
  }
  return data.authorizationUrl;
}

/** 用回调的一次性 code/state 登录本地账号并保存本地 access token。 */
export async function completeSsoLogin(
  provider: SsoProvider,
  code: string,
  state: string,
): Promise<{ redirectTo: string; login: LoginResult }> {
  const browserNonce = consumeSsoBrowserNonce(provider);
  if (!browserNonce) {
    throw new Error("扫码登录请求与当前浏览器不匹配，请返回登录页重新扫码");
  }
  const res = await fetch(`${API_BASE}/api/auth/sso/${provider}/callback`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Client-App": CLIENT_APP },
    credentials: "include",
    body: JSON.stringify({ code, state, browser_nonce: browserNonce }),
  });
  const body = await res.json().catch(() => null);
  const data = unwrapResult<LoginResult & { redirectTo?: string }>(body);
  if (!data.token) throw new Error("扫码登录响应缺少本地登录凭据");
  setAccessToken(data.token);
  if (isBrowser()) {
    try {
      sessionStorage.setItem(USER_KEY, JSON.stringify(data.userInfo ?? null));
      sessionStorage.removeItem(EXPIRED_KEY);
    } catch {
      /* ignore */
    }
  }
  return { redirectTo: data.redirectTo || "/agent", login: data };
}

/**
 * 修改密码（临时密码首次登录强制流程的唯一出路，TD-04）。
 * 后端契约（auth_local.py /auth/change-password）：
 *   {oldPassword, newPassword} → Result{data:{token,...}}（全新正常 token，
 *   旧会话全部撤销）；新 token 立即替换本地存储。
 */
export async function changePassword(
  oldPassword: string,
  newPassword: string,
): Promise<void> {
  const token = getAccessToken();
  if (!token) throw new Error("登录状态缺失，请重新登录");
  const res = await fetch(`${API_BASE}/api/auth/change-password`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Client-App": CLIENT_APP,
      ...bearerHeaders(),
    },
    credentials: "include",
    body: JSON.stringify({ oldPassword, newPassword }),
  });
  const body = await res.json().catch(() => null);
  const data = unwrapResult<{ token?: string }>(body);
  if (!data?.token) throw new Error("改密响应缺少新 token");
  setAccessToken(data.token);
}

/** 刷新（single-flight）：并发 401 只触发一次 refresh 请求 */
let refreshInFlight: Promise<boolean> | null = null;

export function tryRefreshOnce(): Promise<boolean> {
  if (!refreshInFlight) {
    refreshInFlight = (async () => {
      try {
        const res = await fetch(`${API_BASE}/api/auth/refresh`, {
          method: "POST",
          headers: { "X-Client-App": CLIENT_APP },
          credentials: "include",
        });
        if (!res.ok) return false;
        const body = await res.json().catch(() => null);
        const data = unwrapResult<LoginResult>(body);
        if (!data.token) return false;
        setAccessToken(data.token);
        return true;
      } catch {
        return false;
      } finally {
        // 微任务结束后清空，避免把 single-flight 标记泄漏给下一轮 401
        setTimeout(() => {
          refreshInFlight = null;
        }, 0);
      }
    })();
  }
  return refreshInFlight;
}

/** 登出：尽力通知后端吊销，无论成败都清本地登录态 */
export async function logout(): Promise<void> {
  const token = getAccessToken();
  try {
    await fetch(`${API_BASE}/api/auth/logout`, {
      method: "POST",
      credentials: "include",
      headers: {
        "X-Client-App": CLIENT_APP,
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
    });
  } catch {
    /* ignore */
  }
  setAccessToken(null);
  if (isBrowser()) {
    try {
      sessionStorage.removeItem(USER_KEY);
    } catch {
      /* ignore */
    }
  }
}

/**
 * 认证彻底失败（refresh 也失败）：清态 + 打过期标记 + 跳登录页。
 * 登录页读取 EXPIRED_KEY 显示"登录已过期"，登录成功后跳回 redirect 参数页。
 */
export function handleAuthFailure(): void {
  if (!isBrowser()) return;
  setAccessToken(null);
  try {
    sessionStorage.setItem(EXPIRED_KEY, "1");
  } catch {
    /* ignore */
  }
  const { pathname, search } = window.location;
  if (pathname.startsWith("/login")) return;
  const redirect = encodeURIComponent(pathname + search);
  window.location.assign(`/login?redirect=${redirect}`);
}

/** 请求头注入：业务请求统一带 Bearer（X-API-Key 由 @/api/client 保留） */
export function bearerHeaders(): Record<string, string> {
  const token = getAccessToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

/** 登录页用：是否有"被踢回"标记 */
export function consumeExpiredFlag(): boolean {
  if (!isBrowser()) return false;
  try {
    const v = sessionStorage.getItem(EXPIRED_KEY);
    sessionStorage.removeItem(EXPIRED_KEY);
    return v === "1";
  } catch {
    return false;
  }
}

/* ────────────────────────────────────────────────────────────
 * 开发者注册 + 登录凭据记忆
 * ──────────────────────────────────────────────────────────── */

const USERNAME_KEY = "agent.saved_username";
const SAVED_CREDENTIALS_KEY = "agent.saved_credentials_v1";
const PENDING_CREDENTIALS_KEY = "agent.pending_login_credentials";
// 历史版本的明文凭据键（{username, password}），读到即清除
const LEGACY_CREDS_KEY = "agent.saved_credentials";

export interface SavedCredentials {
  username: string;
  password: string;
}

/** 注册成功后临时带到登录页，仅留在当前标签页会话中 */
export function setPendingLoginCredentials(username: string, password: string): void {
  if (!isBrowser()) return;
  try {
    sessionStorage.setItem(PENDING_CREDENTIALS_KEY, JSON.stringify({ username, password }));
  } catch {
    /* ignore */
  }
}

export function consumePendingLoginCredentials(): SavedCredentials | null {
  if (!isBrowser()) return null;
  try {
    const raw = sessionStorage.getItem(PENDING_CREDENTIALS_KEY);
    sessionStorage.removeItem(PENDING_CREDENTIALS_KEY);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (
      typeof parsed === "object" && parsed !== null &&
      "username" in parsed && typeof parsed.username === "string" &&
      "password" in parsed && typeof parsed.password === "string"
    ) {
      return { username: parsed.username, password: parsed.password };
    }
    return null;
  } catch {
    return null;
  }
}

export interface RegisterResult {
  userId?: number;
  username?: string;
  realName?: string;
  message?: string;
}

export interface RegisterCaptcha {
  ticket: string;
  /** 后端手绘 SVG 字符串，前端以 data-URI 内联渲染 */
  svg: string;
}

/**
 * GET /api/sys/users/captcha — 注册页图形验证码签发（4 位纯数字）。
 * ticket 一次性：随注册提交，错/对都作废，前端需换图重填。
 */
export async function fetchRegisterCaptcha(): Promise<RegisterCaptcha> {
  const res = await fetch(`${API_BASE}/api/sys/users/captcha`);
  const body = await res.json().catch(() => null);
  return unwrapResult<RegisterCaptcha>(body);
}

/**
 * 注册开发者账号：走网关 /api/sys/** → system-service（context-path /system）
 * 用户名 3-20 字符、密码 6-20 字符（后端 @Size 校验）。
 * 需携带图形验证码（ticket + 4 位数字答案），后端一码一用校验。
 */
export async function register(
  username: string,
  password: string,
  confirmPassword: string,
  realName?: string,
  captcha?: { ticket: string; code: string },
  /** 回访手机号（2026-10-08）：转人工超时降级话术按此确认；与 username 解耦存储 */
  phone?: string,
): Promise<RegisterResult> {
  const res = await fetch(`${API_BASE}/api/sys/users/register`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      username,
      password,
      confirmPassword,
      ...(realName ? { realName } : {}),
      ...(phone ? { phone } : {}),
      ...(captcha ? { captchaTicket: captcha.ticket, captchaCode: captcha.code } : {}),
    }),
  });
  const body = await res.json().catch(() => null);
  // Result 包裹（同登录）：code!=200 抛 message
  return unwrapResult<RegisterResult>(body);
}

/** 清除历史明文凭据残留（幂等，随 getSavedUsername/clear 一并触发）。
 * S7 审计修复：明文密码不再落 localStorage（任意同源脚本/浏览器 profile
 * 读取即可复用），登录页只保留非敏感用户名偏好，凭据记忆交给浏览器
 * 密码管理器；两代历史明文键在首次访问登录态时清除。 */
function purgeLegacyCredentials(): void {
  try {
    localStorage.removeItem(LEGACY_CREDS_KEY);
    localStorage.removeItem(SAVED_CREDENTIALS_KEY);
  } catch {
    /* ignore */
  }
}

/**
 * 登录回跳目标白名单化（S6 审计修复）：只接受本站路径。
 * 协议相对（//evil.example）、绝对外域（https://evil.example）与反斜杠
 * 变体（/\evil.example——浏览器把 \ 归一为 /，等价协议相对）一律回退
 * 默认页；空值/异常同样回退。三端登录页共用同一语义，实现随端各自维护。
 */
export function safeRedirectPath(
  target: string | null | undefined, fallback: string,
): string {
  if (!target) return fallback;
  if (target.includes("\\")) return fallback;
  if (!target.startsWith("/") || target.startsWith("//")) return fallback;
  return target;
}

/** MCP OAuth 登录后必须整页跳转，才能跟随授权端返回给客户端的 303。 */
export function isMcpOAuthAuthorizationRedirect(target: string): boolean {
  const pathname = target.split(/[?#]/, 1)[0];
  return pathname === "/api/auth/oauth/authorize";
}

/** 登录成功后统一选择 SPA 导航或 OAuth 所需的整页跳转。 */
export function navigateAfterLogin(
  target: string | null | undefined,
  replace: (path: string) => void,
  assign: (path: string) => void,
): void {
  const destination = safeRedirectPath(target, "/agent");
  if (isMcpOAuthAuthorizationRedirect(destination)) {
    assign(destination);
    return;
  }
  replace(destination);
}

/** 兼容只记账号的流程，例如首次登录需要先修改临时密码 */
export function saveUsername(username: string): void {
  if (!isBrowser()) return;
  try {
    localStorage.setItem(USERNAME_KEY, username);
  } catch {
    /* ignore */
  }
}

export function getSavedUsername(): string | null {
  if (!isBrowser()) return null;
  purgeLegacyCredentials();
  try {
    return localStorage.getItem(USERNAME_KEY) || null;
  } catch {
    return null;
  }
}

/** 忘记已保存的账号和密码（下次登录改回手动输入） */
export function clearSavedUsername(): void {
  if (!isBrowser()) return;
  purgeLegacyCredentials();
  try {
    localStorage.removeItem(USERNAME_KEY);
    localStorage.removeItem(SAVED_CREDENTIALS_KEY);
  } catch {
    /* ignore */
  }
}
