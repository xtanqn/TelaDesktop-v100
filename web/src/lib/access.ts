import { useQuery } from "@tanstack/react-query";
import { create } from "zustand";
import { api } from "./api";
import type { AccessInfo } from "./types";
import { toast } from "../stores/toasts";

/**
 * Local API access state.
 *
 * Two jobs:
 *  1. Fetch and describe how the API is reachable (`GET /api/system/access`).
 *  2. Own the "the request was rejected by the auth layer" state, so auth
 *     failures surface as a full page instead of a toast that scrolls away.
 */

/**
 * Codes that mean "this browser no longer holds a usable credential": the
 * whole page is replaced, because every action on the old page would fail.
 */
export const GATE_ERROR_CODES = ["ACCESS_DENIED", "AUTH_REQUIRED"] as const;

/**
 * 429 from the access gate. This is rate limiting, not an auth failure: it
 * expires on its own, so it must not tear the page down mid-edit.
 */
export const LOCKOUT_ERROR_CODE = "ACCESS_LOCKED";

/** Every error code the local API uses for rejected requests. */
export const AUTH_ERROR_CODES = [...GATE_ERROR_CODES, LOCKOUT_ERROR_CODE] as const;

export interface AuthErrorInfo {
  code: string;
  message: string;
  detail: string;
  status: number;
}

interface AuthGateState {
  error: AuthErrorInfo | null;
  report: (error: AuthErrorInfo) => void;
  clear: () => void;
}

/**
 * Auth gate. One error at a time: the newest rejection wins, because the
 * first one is usually just a symptom of the same broken credential.
 */
export const useAuthGate = create<AuthGateState>((set) => ({
  error: null,
  report: (error) => set({ error }),
  clear: () => set({ error: null }),
}));

export function isAuthErrorCode(code: string | null | undefined): boolean {
  return !!code && (AUTH_ERROR_CODES as readonly string[]).includes(code);
}

/**
 * Duck-typed check on the error code so callers do not have to import the
 * `ApiError` class (and so non-ApiError failures never trip the gate).
 */
export function isAuthError(error: unknown): boolean {
  if (!error || typeof error !== "object" || !("code" in error)) return false;
  const code = error.code;
  return typeof code === "string" && isAuthErrorCode(code);
}

/** Until when the current lockout toast has already been shown (epoch ms). */
let lockoutNoticeUntil = 0;

/**
 * Push an auth rejection into the right channel.
 *
 * 401/403 opens the blocking gate; 429 only raises one warning per lockout
 * window (the server keeps sending it for every request until the lock
 * expires). Non-auth errors are ignored.
 */
export function reportAuthError(error: unknown): void {
  if (!error || typeof error !== "object" || !("code" in error)) return;
  const code = error.code;
  if (typeof code !== "string" || !isAuthErrorCode(code)) return;
  const message = "message" in error && typeof error.message === "string" ? error.message : "";
  const detail = "detail" in error && typeof error.detail === "string" ? error.detail : "";
  const status = "status" in error && typeof error.status === "number" ? error.status : 0;

  if (code === LOCKOUT_ERROR_CODE) {
    const now = Date.now();
    if (now >= lockoutNoticeUntil) {
      const retryAfter =
        "retryAfter" in error && typeof error.retryAfter === "number" && error.retryAfter > 0
          ? error.retryAfter
          : 60;
      lockoutNoticeUntil = now + retryAfter * 1000;
      toast.warn(
        "访问尝试过于频繁，已临时锁定",
        `约 ${retryAfter} 秒后恢复；锁定期间请先不要重复尝试口令。`,
      );
    }
    return;
  }

  useAuthGate.getState().report({
    code,
    message: message || "请求被本地服务拒绝",
    detail,
    status,
  });
}

/** Short, human explanation per auth error code. */
export function describeAuthError(code: string): { title: string; hint: string } {
  switch (code) {
    case "ACCESS_DENIED":
      return {
        title: "需要局域网访问口令",
        hint: "这台机器上的本地 API 已对局域网开放，远程访问必须带访问口令。请重新打开带 ?k=<口令> 的地址，或在服务端设置 TELA_SHARED_SECRET。",
      };
    case "AUTH_REQUIRED":
      return {
        title: "会话凭据无效",
        hint: "本地 API 的会话凭据已失效（进程重启或 Cookie 丢失）。重新载入界面即可拿到新的会话。",
      };
    default:
      return {
        title: "请求被本地服务拒绝",
        hint: "本地 API 拒绝了这次请求，详情见下方。",
      };
  }
}

/**
 * Ask the API whether this browser now holds a usable credential again.
 *
 * Deliberately a bare `fetch` instead of a React Query call: going through the
 * cache would feed every failed probe back into the gate, so the page could
 * never recover on its own. A 401/403/429 simply means "keep waiting".
 */
export async function probeAccess(): Promise<boolean> {
  try {
    const response = await fetch("/api/system/access", {
      credentials: "same-origin",
      cache: "no-store",
    });
    return response.ok;
  } catch {
    return false;
  }
}

/** LAN access state of the local API. */
export function useAccessInfo(enabled: boolean = true) {
  return useQuery({
    queryKey: ["access"],
    queryFn: api.accessInfo,
    staleTime: 5_000,
    enabled,
  });
}

export type { AccessInfo };
