import clsx from "clsx";
import {
  FolderCog,
  Info,
  PackageCheck,
  Palette,
  SlidersHorizontal,
  Stethoscope,
  Wand2,
  Waypoints,
} from "lucide-react";
import type { ReactNode } from "react";
import type { Bootstrap } from "../lib/types";
import { settingsHash } from "../lib/router";
import { usePageMeta } from "../components/ui";
import { GeneralSettings, AppearanceSettings, AboutSettings } from "../components/settings/BasicSettings";
import { PathsSettings } from "../components/settings/PathsSettings";
import { EngineSettings } from "../components/settings/EngineSettings";
import { DependencySettings } from "../components/settings/DependencySettings";
import { PromptAssistantSettings } from "../components/settings/PromptAssistantSettings";
import { DiagnosticsSettings } from "../components/settings/DiagnosticsSettings";

interface TabDef {
  key: string;
  label: string;
  icon: ReactNode;
  title: string;
  description: string;
}

const TABS: TabDef[] = [
  {
    key: "general",
    label: "通用",
    icon: <SlidersHorizontal size={16} />,
    title: "通用设置",
    description: "语言、启动行为与首次向导。",
  },
  {
    key: "paths",
    label: "路径",
    icon: <FolderCog size={16} />,
    title: "路径与环境变量",
    description: "配置模型根、ComfyUI 复用、缓存与输出目录。",
  },
  {
    key: "engine",
    label: "引擎",
    icon: <Waypoints size={16} />,
    title: "引擎管理",
    description: "检查更新、安装、切换、回滚与能力探测。",
  },
  {
    key: "tools",
    label: "依赖",
    icon: <PackageCheck size={16} />,
    title: "运行时依赖",
    description: "llama.cpp 与 FFmpeg 的检测、一键安装与路径覆盖。",
  },
  {
    key: "prompt",
    label: "提示词助手",
    icon: <Wand2 size={16} />,
    title: "提示词助手",
    description: "云端自定义端点或本地 llama.cpp；生成 MiniMax H3 提示词。",
  },
  {
    key: "appearance",
    label: "外观",
    icon: <Palette size={16} />,
    title: "外观与可访问性",
    description: "主题、字号、动效与设计令牌。",
  },
  {
    key: "diagnostics",
    label: "诊断",
    icon: <Stethoscope size={16} />,
    title: "诊断",
    description: "体检、日志与可导出的诊断包。",
  },
  {
    key: "about",
    label: "关于",
    icon: <Info size={16} />,
    title: "关于 Tela Desktop",
    description: "版本、上游链接与隐私说明。",
  },
];

export function SettingsPage({
  tab,
  bootstrap,
  onNavigate,
}: {
  tab: string;
  bootstrap: Bootstrap;
  onNavigate: (hash: string) => void;
}) {
  const current = TABS.find((item) => item.key === tab) ?? TABS[0];
  usePageMeta("设置", current.title);

  const render = () => {
    switch (current.key) {
      case "paths":
        return <PathsSettings bootstrap={bootstrap} />;
      case "engine":
        return <EngineSettings bootstrap={bootstrap} />;
      case "tools":
        return <DependencySettings bootstrap={bootstrap} />;
      case "prompt":
        return <PromptAssistantSettings bootstrap={bootstrap} />;
      case "appearance":
        return <AppearanceSettings />;
      case "diagnostics":
        return <DiagnosticsSettings bootstrap={bootstrap} />;
      case "about":
        return <AboutSettings bootstrap={bootstrap} />;
      default:
        return <GeneralSettings bootstrap={bootstrap} />;
    }
  };

  return (
    <div className="page settings-page">
      <div className="settings-layout">
        <aside className="settings-nav" aria-label="设置分区">
          {TABS.map((item) => (
            <button
              key={item.key}
              type="button"
              className={clsx("settings-nav-item", item.key === current.key && "is-active")}
              onClick={() => onNavigate(settingsHash(item.key))}
              aria-current={item.key === current.key ? "page" : undefined}
            >
              <span className="settings-nav-icon">{item.icon}</span>
              <span>{item.label}</span>
            </button>
          ))}
          <div className="settings-nav-foot">
            <span className="muted small">tela {bootstrap.engine.active?.version ?? "—"}</span>
            <span className="muted small">v{bootstrap.app.version}</span>
          </div>
        </aside>
        <div className="settings-content">
          <header className="settings-head">
            <h2>{current.title}</h2>
            <p>{current.description}</p>
          </header>
          {render()}
        </div>
      </div>
    </div>
  );
}
