/**
 * Theme runtime shared by the shell, the appearance settings and the
 * pre-paint bootstrap script. The server's `ui.theme` is canonical; the
 * localStorage entry is only a first-paint cache so the window does not flash
 * the wrong skin before `/api/bootstrap` returns.
 */
export type Theme = "dark" | "light" | "cyber";

export const THEME_CACHE_KEY = "tela-theme";

export interface ThemeOption {
  id: Theme;
  name: string;
  subtitle: string;
  description: string;
  /** Measured WCAG ratios shown under the palette card. */
  contrast: string;
}

export const THEME_OPTIONS: readonly ThemeOption[] = [
  {
    id: "dark",
    name: "夜幕",
    subtitle: "深色 · 电影感工作台",
    description: "低亮度深蓝黑底与琥珀高光，适合夜间和沉浸式创作。",
    contrast: "正文 16.4:1 · 次要 7.8:1 · 控件边界 3.1:1 · 焦点 8.1:1",
  },
  {
    id: "light",
    name: "晨曦",
    subtitle: "浅色 · 暖纸工作台",
    description: "暖纸白底与深墨文字，降低长时间编辑时的视觉压力。",
    contrast: "正文 15.5:1 · 次要 6.2:1 · 控件边界 3.7:1 · 焦点 6.6:1",
  },
  {
    id: "cyber",
    name: "霓虹",
    subtitle: "赛博 · 霓虹终端",
    description: "深空靛蓝底与霓虹青高光，HUD 质感；正文保持冷白，霓虹只做强调。",
    contrast: "正文 15.6:1 · 次要 5.9:1 · 控件边界 3.9:1 · 焦点 9.6:1",
  },
];

export interface ThemePaletteEntry {
  token: string;
  label: string;
  value: string;
}

/** Mirrors the semantic tokens in styles.css; used only by the palette card. */
export const THEME_PALETTES: Record<Theme, readonly ThemePaletteEntry[]> = {
  dark: [
    { token: "bg", label: "应用底色", value: "#0B0E14" },
    { token: "surface-1", label: "面板", value: "#11151D" },
    { token: "surface-2", label: "卡片", value: "#161B24" },
    { token: "accent", label: "主操作", value: "#F0B45E" },
    { token: "success", label: "成功", value: "#3FB950" },
    { token: "danger", label: "错误", value: "#F85149" },
    { token: "focus", label: "焦点", value: "#7FA6FF" },
    { token: "muted", label: "次要文本", value: "#9AA6B8" },
  ],
  light: [
    { token: "bg", label: "应用底色", value: "#F3EFE6" },
    { token: "surface-1", label: "面板", value: "#FFFDF8" },
    { token: "surface-2", label: "卡片", value: "#F7F3EA" },
    { token: "accent", label: "主操作", value: "#955700" },
    { token: "success", label: "成功", value: "#18713A" },
    { token: "danger", label: "错误", value: "#C22A1E" },
    { token: "focus", label: "焦点", value: "#1D4ED8" },
    { token: "muted", label: "次要文本", value: "#59616E" },
  ],
  cyber: [
    { token: "bg", label: "应用底色", value: "#070A14" },
    { token: "surface-1", label: "面板", value: "#0C1322" },
    { token: "surface-2", label: "卡片", value: "#111A2C" },
    { token: "accent", label: "主操作", value: "#22D3EE" },
    { token: "success", label: "成功", value: "#34D399" },
    { token: "danger", label: "错误", value: "#FB7185" },
    { token: "focus", label: "焦点", value: "#22D3EE" },
    { token: "muted", label: "次要文本", value: "#7E99BC" },
  ],
};

/** Cycle order used by the top-bar shortcut. */
const THEME_ORDER: readonly Theme[] = ["dark", "light", "cyber"];

export function normalizeTheme(value: unknown): Theme {
  const next = String(value ?? "").trim().toLowerCase();
  if (next === "light" || next === "cyber") return next;
  return "dark";
}

export function nextTheme(theme: Theme): Theme {
  const index = THEME_ORDER.indexOf(theme);
  return THEME_ORDER[(index + 1) % THEME_ORDER.length] ?? "dark";
}

export function themeName(theme: Theme): string {
  return THEME_OPTIONS.find((option) => option.id === theme)?.name ?? "夜幕";
}

export function themeColor(theme: Theme): string {
  if (theme === "light") return "#f3efe6";
  if (theme === "cyber") return "#070a14";
  return "#0b0e14";
}

export function readCachedTheme(): Theme {
  try {
    return normalizeTheme(window.localStorage.getItem(THEME_CACHE_KEY));
  } catch {
    return "dark";
  }
}

export function cacheTheme(theme: Theme): void {
  try {
    window.localStorage.setItem(THEME_CACHE_KEY, theme);
  } catch {
    // Storage can be unavailable in hardened WebView profiles; the server
    // setting still persists the choice, only the no-flash hint is lost.
  }
}

export function applyTheme(theme: Theme): void {
  const root = document.documentElement;
  root.dataset.theme = theme;
  root.style.colorScheme = theme === "light" ? "light" : "dark";
  document
    .querySelector('meta[name="color-scheme"]')
    ?.setAttribute("content", theme === "light" ? "light" : "dark");
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", themeColor(theme));
}
