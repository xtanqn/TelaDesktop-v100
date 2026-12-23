import clsx from "clsx";
import type { ReactNode } from "react";
import type { Bootstrap } from "../lib/types";
import type { Route } from "../lib/router";
import { Sidebar } from "./Sidebar";
import { TopStatusBar } from "./TopStatusBar";
import { useUiStore } from "../stores/ui";

export function AppShell({
  bootstrap,
  route,
  onNavigate,
  children,
}: {
  bootstrap: Bootstrap;
  route: Route;
  onNavigate: (hash: string) => void;
  children: ReactNode;
}) {
  const collapsed = useUiStore((state) => state.sidebarCollapsed);
  return (
    <div className={clsx("app-shell", collapsed && "is-collapsed")}>
      <Sidebar route={route} bootstrap={bootstrap} onNavigate={onNavigate} />
      <div className="main-column">
        <TopStatusBar bootstrap={bootstrap} onNavigate={onNavigate} />
        <main className="content" id="main">
          {children}
        </main>
      </div>
    </div>
  );
}
