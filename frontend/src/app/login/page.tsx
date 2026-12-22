"use client";

/**
 * /login — 用户端登录页（统一门户视觉体系 · 分屏 + 毛玻璃卡）
 *
 * - 绿色主题，复用既有登录态逻辑：redirect 回跳、默认记住账号、
 *   会话过期标记（consumeExpiredFlag），并展示企业扫码登录状态。
 * - 客服工作台登录由独立应用 frontend-cs（:3300）处理；用户选择智能客服助手时，
 *   仍复用此登录页，并在登录后跳转到独立的用户客服对话页。
 * - 注册入口移到独立 /register 页（见设计稿 02）。
 */
import { Suspense, useEffect, useRef, useState, type FormEvent } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import {
  clearSavedUsername,
  consumeExpiredFlag,
  consumePendingLoginCredentials,
  getSsoProviders,
  getSavedUsername,
  login,
  navigateAfterLogin,
  safeRedirectPath,
  saveUsername,
  startSsoLogin,
  type SsoProvider,
  type SsoProviderOption,
} from "@/lib/auth";
import AuthShell, { AuthNav } from "@/components/auth/AuthShell";
import AuthInput from "@/components/auth/AuthInput";

const THEME = {
  accent: "#1F7A4D",
  accentHover: "#17633d",
  fog: [
    "radial-gradient(circle at 30% 30%, rgba(80,160,110,0.55), transparent 70%)",
    "radial-gradient(circle at 72% 18%, rgba(120,195,150,0.45), transparent 70%)",
    "radial-gradient(circle at 82% 82%, rgba(50,110,75,0.5), transparent 70%)",
    "radial-gradient(circle at 8% 92%, rgba(200,225,205,0.6), transparent 70%)",
  ] as [string, string, string, string],
};

// 仓库提供的三组演示订单账号；普通新账号仍使用 11 位数字登录。
const DEMO_LOGIN_USERNAMES = new Set(["demo_fuzhou", "demo_li", "demo_wang"]);
const SSO_PROVIDER_OPTIONS: SsoProviderOption[] = [
  { provider: "feishu", name: "飞书" },
  { provider: "wecom", name: "企业微信" },
  { provider: "dingtalk", name: "钉钉" },
];

function LoginForm() {
  const router = useRouter();
  const searchParams = useSearchParams();
  // S6 审计修复：协议相对（//evil）、外域绝对 URL 与反斜杠变体一律回退默认页
  const redirect = safeRedirectPath(searchParams.get("redirect"), "/agent");
  const selectedAssistant = redirect.startsWith("/customer-service")
    ? "智能客服"
    : redirect.startsWith("/travel")
      ? "旅游平台"
      : "企业助手";
  const registerHref = `/register?redirect=${encodeURIComponent(redirect)}`;
  const registrationComplete = searchParams.get("registered") === "1";
  const theme = THEME;

  const [account, setAccount] = useState("");
  const [password, setPassword] = useState("");
  const [remember, setRemember] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(false);
  const [ssoProviders, setSsoProviders] = useState<SsoProviderOption[]>([]);
  const [ssoStatus, setSsoStatus] = useState<"checking" | "ready" | "unavailable">("checking");
  const credentialsHydrated = useRef(false);
  const isDemoAccount = DEMO_LOGIN_USERNAMES.has(account.trim());
  const isNumericAccount = /^\d*$/.test(account.trim());
  useEffect(() => {
    if (credentialsHydrated.current) return;
    credentialsHydrated.current = true;
    const pendingCredentials = consumePendingLoginCredentials();
    const saved = getSavedUsername();
    const username = pendingCredentials?.username || saved;
    // S7 审计修复：localStorage 明文凭据已废除，密码只在注册回访的
    // sessionStorage 一次性通道（pendingCredentials）里预填，其余情形
    // 由浏览器密码管理器自动填充。
    const savedPassword = pendingCredentials?.password;
    if (username) {
      setAccount(username);
      setRemember(true);
    }
    if (savedPassword) setPassword(savedPassword);
    if (consumeExpiredFlag()) {
      setNotice("登录已失效，请重新登录");
    } else if (registrationComplete) {
      setNotice("注册成功，请核对账号密码后登录");
    }
  }, [registrationComplete]);

  useEffect(() => {
    let active = true;
    getSsoProviders()
      .then((providers) => {
        if (active) {
          setSsoProviders(providers);
          setSsoStatus("ready");
        }
      })
      .catch(() => {
        if (active) {
          setSsoProviders([]);
          setSsoStatus("unavailable");
        }
      });
    return () => { active = false; };
  }, []);

  const goNext = () => {
    navigateAfterLogin(
      redirect,
      (target) => router.replace(target),
      (target) => window.location.assign(target),
    );
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (loading) return;
    setError("");
    setNotice("");
    if (!account.trim()) {
      setError("请输入账号");
      return;
    }
    if (!password) {
      setError("请输入登录密码");
      return;
    }
    setLoading(true);
    try {
      const result = await login(account.trim(), password);
      // 临时密码首次登录（P6.3/TD-04）：先改密，改完由改密页进 /agent
      if (result.mustChangePassword) {
        if (remember) saveUsername(account.trim());
        else clearSavedUsername();
        router.replace("/change-password");
        return;
      }
      // S7 审计修复：只记账号，密码永不落 localStorage（同管理端/客服端收口）
      if (remember) saveUsername(account.trim());
      else clearSavedUsername();
      goNext();
    } catch (err) {
      setError(err instanceof Error ? err.message : "登录失败，请稍后重试");
      setLoading(false);
    }
  };

  const handleSsoLogin = async (provider: SsoProvider) => {
    if (loading) return;
    setError("");
    setNotice("");
    setLoading(true);
    try {
      const authorizationUrl = await startSsoLogin(provider, redirect);
      window.location.assign(authorizationUrl);
    } catch (err) {
      setError(err instanceof Error ? err.message : "暂时无法发起扫码登录");
      setLoading(false);
    }
  };

  const left = (
    <div className="max-w-[520px]">
      <span
        className="inline-flex items-center rounded-full border border-black/10 bg-white/70 px-3.5 py-1.5 text-[13px] text-[#4A544F]"
      >
        即将进入：{selectedAssistant}
      </span>
      <h1
        className="mt-7 whitespace-pre-line text-[56px] font-bold leading-[68px] tracking-[-1.5px] text-[#16191A]"
      >
        {"回来继续，\n助手已经就位"}
      </h1>
      <p className="mt-6 max-w-[470px] text-[16px] leading-7 text-[#6E7873]">
        登录后直达{selectedAssistant}，接着处理眼前的事。
      </p>
      <Link
        href={registerHref}
        className="mt-8 inline-flex items-center gap-2 rounded-full bg-[#16191A] px-6 py-3.5 text-[15px] font-medium text-white transition-opacity hover:opacity-90"
      >
        还没有账号？免费注册
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
          <path d="M2.6 8H13.2" stroke="#fff" strokeWidth="1.6" strokeLinecap="round" />
          <path
            d="M8.8 3.6L13.2 8L8.8 12.4"
            stroke="#fff"
            strokeWidth="1.6"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      </Link>
    </div>
  );

  return (
    <AuthShell
      accent={theme.accent}
      accentHover={theme.accentHover}
      fog={theme.fog}
      nav={
        <AuthNav
          brand={"智能助手平台"}
          links={[{ label: "返回门户", href: "/" }]}
          badge="统一入口"
        />
      }
      left={left}
    >
      <div className="mb-5 lg:mb-6">
        <span className="mb-3 inline-flex items-center rounded-full border border-black/10 bg-white/70 px-3 py-1 text-[12px] text-[#4A544F] lg:hidden">
          即将进入：{selectedAssistant}
        </span>
        <h2 className="text-[22px] font-semibold text-[#16191A] sm:text-[24px] lg:text-[26px]">
          登录你的账号
        </h2>
        <p className="mt-1.5 text-[13px] text-[#7A8480]">
          使用注册账号登录，直达{selectedAssistant}
        </p>
      </div>

      {notice && (
        <div
          className="mb-4 rounded-lg bg-[#FAEEDA] px-3 py-2.5 text-[12px] text-[#633806]"
        >
          {notice}
        </div>
      )}
      {error && (
        <div
          className="mb-4 rounded-lg bg-[#FCEBEB] px-3 py-2.5 text-[12px] text-[#791F1F]"
        >
          {error}
        </div>
      )}

      <form onSubmit={handleSubmit} noValidate>
        <div className="space-y-4">
          <AuthInput
            label={isDemoAccount ? "演示账号" : "账号"}
            accent={theme.accent}
            type={isNumericAccount ? "tel" : "text"}
            name="username"
            autoComplete="username"
            inputMode={isNumericAccount ? "numeric" : "text"}
            maxLength={32}
            placeholder={isDemoAccount ? "请输入演示账号" : "请输入账号（11 位数字或管理员分配账号）"}
            value={account}
            onChange={(e) => setAccount(e.target.value)}
          />
          <AuthInput
            label="登录密码"
            accent={theme.accent}
            type="password"
            name="password"
            autoComplete="current-password"
            placeholder="请输入登录密码"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            trailing={
              <Link
                href={registerHref}
                className="shrink-0 pl-3 text-[13px] font-medium"
                style={{ color: theme.accent }}
              >
                去注册
              </Link>
            }
          />
        </div>

        <label className="mt-4 flex cursor-pointer items-center gap-2 text-[13px] text-[#5C6662]">
          <input
            type="checkbox"
            checked={remember}
          onChange={(e) => {
            const checked = e.target.checked;
            setRemember(checked);
            if (!checked) clearSavedUsername();
          }}
            style={{ accentColor: theme.accent }}
          />
          记住账号，下次自动填充
        </label>
        <p className="mt-1.5 pl-6 text-[11px] leading-5 text-[#7A8480]">
          平台只记住账号，不保存明文密码；可用浏览器密码管理器自动填充。
        </p>

        <button
          type="submit"
          disabled={loading}
          className="mt-6 w-full rounded-xl py-3.5 text-[16px] font-medium text-white transition-colors disabled:cursor-not-allowed disabled:opacity-60"
          style={{ background: theme.accent }}
          onMouseEnter={(e) => {
            if (!loading) e.currentTarget.style.background = theme.accentHover;
          }}
          onMouseLeave={(e) => {
            e.currentTarget.style.background = theme.accent;
          }}
        >
          {loading ? "处理中…" : `进入${selectedAssistant}`}
        </button>

        <div>
          <div className="my-5 flex items-center gap-3 text-[12px] text-[#98A29D]">
            <span className="h-px flex-1 bg-[#E4EAE6]" />
            或使用企业账号扫码登录
            <span className="h-px flex-1 bg-[#E4EAE6]" />
          </div>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
            {SSO_PROVIDER_OPTIONS.map(({ provider, name }) => {
              const enabled = ssoStatus === "ready"
                && ssoProviders.some((item) => item.provider === provider);
              const label = ssoStatus === "checking"
                ? `${name}（检查中）`
                : ssoStatus === "unavailable"
                  ? `${name}（暂不可用）`
                  : enabled ? `${name}扫码登录` : `${name}（未配置）`;
              return (
                <button
                  key={provider}
                  type="button"
                  disabled={loading || !enabled}
                  onClick={() => handleSsoLogin(provider)}
                  className="h-11 rounded-xl border border-[#D8E3DC] bg-white/90 text-[13px] font-medium text-[#31513F] transition-colors hover:border-[#1F7A4D] hover:bg-[#F5FAF6] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1F7A4D] disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {loading && enabled ? "正在跳转…" : label}
                </button>
              );
            })}
          </div>
          <p className="mt-2 text-center text-[11px] leading-5 text-[#7A8480]">
            {ssoStatus === "checking"
              ? "正在检查企业登录入口"
              : ssoStatus === "unavailable"
                ? "企业登录状态暂不可用，请刷新页面或联系管理员"
                : ssoProviders.length > 0
                  ? "仅已绑定本平台账号的企业成员可以登录"
                  : "管理员配置企业应用并绑定账号后，即可使用扫码登录"}
          </p>
        </div>
        <p className="mt-5 text-center text-[12px] text-[#98A29D] lg:mt-5">
          登录即代表你同意《服务条款》与《隐私政策》
        </p>

        {/* 注册入口（2026-10-07 手机端补）：原入口在左侧品牌区，≤lg 整块隐藏
            导致手机端没有可点的注册路径——移一条进表单卡，两端可见 */}
        <Link
          href={registerHref}
          className="mt-3 flex w-full items-center justify-center gap-1.5 rounded-xl border border-[#1F7A4D]/15 bg-[#1F7A4D]/[0.06] py-3 text-[14px] font-medium text-[#1F7A4D] transition-colors hover:bg-[#1F7A4D]/[0.12]"
        >
          还没有账号？免费注册
          <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden>
            <path d="M2.6 8H13.2" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            <path d="M8.8 3.6L13.2 8L8.8 12.4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </Link>
      </form>
    </AuthShell>
  );
}

export default function LoginPage() {
  return (
    <Suspense fallback={null}>
      <LoginForm />
    </Suspense>
  );
}
