import clsx from "clsx";
import { AlertTriangle, Download, FileCode2, Terminal } from "lucide-react";
import { useMemo, useState } from "react";
import type { CommandPreview, PreviewResult, Spec } from "../../lib/types";
import { exportCommandScript } from "../../lib/exportCommand";
import { Button, CopyButton, Spinner } from "../ui";

type Format = "display" | "ps1" | "bat";

const TABS: { key: Format; label: string }[] = [
  { key: "display", label: "命令行" },
  { key: "ps1", label: "PowerShell" },
  { key: "bat", label: "批处理" },
];

export function CommandPreviewPanel({
  result,
  loading,
  spec,
}: {
  result: PreviewResult | undefined;
  loading: boolean;
  spec?: Spec;
}) {
  const [format, setFormat] = useState<Format>("display");
  const [exporting, setExporting] = useState<"ps1" | "bat" | null>(null);
  const preview: CommandPreview | undefined = result?.preview;

  const argv = preview?.argv ?? [];
  const value = preview ? preview[format] : "";
  const body = useMemo(() => renderArgv(argv), [argv]);

  const runExport = async (kind: "ps1" | "bat") => {
    if (!spec) return;
    setExporting(kind);
    try {
      await exportCommandScript({ spec, format: kind });
    } finally {
      setExporting(null);
    }
  };

  if (loading && !preview) {
    return (
      <div className="cmd-loading">
        <Spinner size={14} /> 正在生成命令…
      </div>
    );
  }

  if (!preview) {
    return <div className="cmd-loading muted">尚无可预览的命令</div>;
  }

  return (
    <div className="cmd-panel">
      <div className="row gap-2 wrap cmd-toolbar">
        <div className="segmented" role="tablist" aria-label="命令格式">
          {TABS.map((tab) => (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={format === tab.key}
              className={clsx(format === tab.key && "is-active")}
              onClick={() => setFormat(tab.key)}
            >
              {tab.label}
            </button>
          ))}
        </div>
        <span className="spacer" />
        <CopyButton value={value} label="复制命令" />
        <Button
          variant="ghost"
          size="sm"
          icon={<Download size={13} />}
          onClick={() => void runExport("ps1")}
          loading={exporting === "ps1"}
          disabled={!spec || exporting !== null}
        >
          导出 .ps1
        </Button>
        <Button
          variant="ghost"
          size="sm"
          icon={<Download size={13} />}
          onClick={() => void runExport("bat")}
          loading={exporting === "bat"}
          disabled={!spec || exporting !== null}
        >
          导出 .bat
        </Button>
      </div>

      {format === "display" ? (
        <pre className="cmd-block" aria-label="argv 预览">
          {body.map((token, index) => (
            <span key={`${token.text}-${index}`} className={clsx("cmd-token", `is-${token.kind}`)}>
              {token.text}
              {index < body.length - 1 ? " " : ""}
            </span>
          ))}
        </pre>
      ) : (
        <pre className="cmd-block mono">{value}</pre>
      )}

      <dl className="cmd-meta">
        <div>
          <dt>prompt</dt>
          <dd className="mono">{preview.promptPath}</dd>
        </div>
        <div>
          <dt>output</dt>
          <dd className="mono">{preview.outputPath ?? "未设置输出目录"}</dd>
        </div>
        <div>
          <dt>argv 长度</dt>
          <dd>{preview.argv.length} 项</dd>
        </div>
      </dl>

      <p className="muted small row gap-1">
        <AlertTriangle size={12} />
        导出会保存可执行脚本，并把提示词写成同名的 <code>.prompt.txt</code>；预览里的 <code>&lt;jobDir&gt;</code> 在脚本中使用真实路径。
      </p>
    </div>
  );
}

type Token = { text: string; kind: "exe" | "cmd" | "flag" | "value" };

function renderArgv(argv: string[]): Token[] {
  return argv.map((text, index) => {
    if (index === 0) return { text, kind: "exe" as const };
    if (index === 1) return { text, kind: "cmd" as const };
    if (text.startsWith("-")) return { text, kind: "flag" as const };
    return { text, kind: "value" as const };
  });
}

export function CommandHint({ argv }: { argv: string[] }) {
  return (
    <span className="row gap-1 muted small">
      <FileCode2 size={12} />
      {argv.length > 0 ? `${argv.length} 项参数` : "等待校验通过"}
    </span>
  );
}

export function CommandIcon() {
  return <Terminal size={14} />;
}
