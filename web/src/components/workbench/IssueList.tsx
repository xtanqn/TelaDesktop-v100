import clsx from "clsx";
import { AlertTriangle, ChevronRight, CircleCheck, Terminal, XCircle } from "lucide-react";
import { useMemo } from "react";
import type { SpecIssue } from "../../lib/types";
import { isAutoFixable } from "../../lib/spec";
import { Badge, Button, Modal } from "../ui";

const LEVEL_ORDER: Record<SpecIssue["level"], number> = { block: 0, warn: 1, info: 2 };

const LEVEL_LABEL: Record<SpecIssue["level"], string> = {
  block: "阻断",
  warn: "警告",
  info: "提示",
};

export function IssueList({
  issues,
  onFix,
  onNavigate,
  compact = false,
}: {
  issues: SpecIssue[];
  onFix?: (issue: SpecIssue) => void;
  onNavigate?: (hash: string) => void;
  compact?: boolean;
}) {
  const ordered = useMemo(
    () => [...issues].sort((a, b) => LEVEL_ORDER[a.level] - LEVEL_ORDER[b.level] || a.ruleId - b.ruleId),
    [issues],
  );

  if (ordered.length === 0) {
    return (
      <div className="issue-empty">
        <CircleCheck size={15} />
        <span>没有发现问题</span>
      </div>
    );
  }

  const focusField = (field?: string) => {
    if (!field) return;
    const selector = `[data-field="${field}"]`;
    const target = document.querySelector(selector);
    if (!(target instanceof HTMLElement)) return;
    target.scrollIntoView({ behavior: "smooth", block: "center" });
    target.classList.add("is-flash");
    window.setTimeout(() => target.classList.remove("is-flash"), 1600);
  };

  return (
    <ul className={clsx("issue-list", compact && "is-compact")}>
      {ordered.map((issue) => {
        const autoFixable = isAutoFixable(issue);
        const needsRoute =
          issue.fix &&
          (issue.fix.kind === "openSettings" || issue.fix.kind === "switchMode" || issue.fix.kind === "download");
        return (
          <li key={`${issue.code}-${issue.field ?? ""}-${issue.message}`} className={clsx("issue-row", `is-${issue.level}`)}>
            <span className="issue-level" aria-label={LEVEL_LABEL[issue.level]}>
              {issue.level === "block" ? <XCircle size={14} /> : issue.level === "warn" ? <AlertTriangle size={14} /> : <CircleCheck size={14} />}
            </span>
            <div className="issue-body">
              <div className="issue-head">
                <Badge tone={issue.level === "block" ? "danger" : issue.level === "warn" ? "warn" : "neutral"}>
                  R{issue.ruleId}
                </Badge>
                <span className="issue-message">{issue.message}</span>
              </div>
              {issue.hint && <div className="issue-hint">{issue.hint}</div>}
              {issue.field && (
                <button type="button" className="issue-field mono" onClick={() => focusField(issue.field)}>
                  {issue.field}
                </button>
              )}
            </div>
            <div className="issue-actions">
              {autoFixable && onFix && (
                <Button variant="ghost" size="sm" onClick={() => onFix(issue)}>
                  {issue.fix?.label ?? "修复"}
                </Button>
              )}
              {needsRoute && issue.fix?.route && onNavigate && (
                <Button
                  variant="ghost"
                  size="sm"
                  icon={<ChevronRight size={13} />}
                  onClick={() => onNavigate(issue.fix!.route!)}
                >
                  {issue.fix.label}
                </Button>
              )}
            </div>
          </li>
        );
      })}
    </ul>
  );
}

export function IssueSummary({
  block,
  warn,
  info,
  ok,
  onOpen,
}: {
  block: number;
  warn: number;
  info: number;
  ok: boolean;
  onOpen: () => void;
}) {
  return (
    <button type="button" className={clsx("issue-summary", ok ? "is-ok" : block > 0 ? "is-block" : "is-warn")} onClick={onOpen}>
      {ok ? <CircleCheck size={14} /> : block > 0 ? <XCircle size={14} /> : <AlertTriangle size={14} />}
      <span>
        {ok ? "校验通过" : block > 0 ? `${block} 项阻断` : `${warn} 项警告`}
        {block > 0 && warn > 0 ? ` · ${warn} 警告` : ""}
        {info > 0 ? ` · ${info} 提示` : ""}
      </span>
    </button>
  );
}

export function IssueModal({
  open,
  onOpenChange,
  issues,
  onFix,
  onNavigate,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  issues: SpecIssue[];
  onFix?: (issue: SpecIssue) => void;
  onNavigate?: (hash: string) => void;
}) {
  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title="校验结果"
      description="以本机引擎能力与模型目录为准。阻断项需处理后才能入队，警告不影响入队。"
      size="lg"
      footer={
        <Button variant="secondary" onClick={() => onOpenChange(false)}>
          关闭
        </Button>
      }
    >
      <IssueList issues={issues} onFix={onFix} onNavigate={onNavigate} />
    </Modal>
  );
}

export function CommandModal({
  open,
  onOpenChange,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  children: React.ReactNode;
}) {
  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title={
        <span className="row gap-2">
          <Terminal size={16} /> 命令预览
        </span>
      }
      description="与 tela CLI 一致的 argv；提示词始终以 @file 传入。"
      size="xl"
      footer={
        <Button variant="secondary" onClick={() => onOpenChange(false)}>
          关闭
        </Button>
      }
    >
      {children}
    </Modal>
  );
}
