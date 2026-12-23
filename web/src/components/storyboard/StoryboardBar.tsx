import { AlertTriangle, Clapperboard, Save, XCircle } from "lucide-react";
import type { StoryboardPreflight } from "../../lib/types";
import { Badge, Button, Spinner } from "../ui";

/**
 * Sticky footer for the editor: what the board would do right now and the two
 * actions that leave the page.
 *
 * `totalFrames` / `totalSeconds` come from the preflight and are a *sum over
 * shots*, not the engine's own total — under `--shots` tela never sums. The
 * badge is worded 估算 so the footer does not claim a precision we do not have.
 *
 * `preflight === null` means "no verdict for what is on screen yet", not "ok":
 * the 可渲染 badge and the total are withheld in that case, and only a *known*
 * block count disables 渲染整板 (`loading` already does).
 */
export function StoryboardBar({
  preflight,
  loading,
  saving,
  dirty,
  saveError,
  shotCount,
  onRender,
  rendering,
  onOpenQueue,
}: {
  preflight: StoryboardPreflight | null;
  loading: boolean;
  saving: boolean;
  dirty: boolean;
  saveError?: string;
  shotCount: number;
  onRender: () => void;
  rendering: boolean;
  onOpenQueue: () => void;
}) {
  const block = preflight?.summary.block ?? 0;
  const warn = preflight?.summary.warn ?? 0;
  // Only a verdict that is present *and* not superseded may claim 可渲染.
  const renderable = !loading && preflight !== null && block === 0;
  return (
    <footer className="storyboard-bar">
      <span className="row gap-2 wrap">
        <Badge tone="neutral">{shotCount} 镜</Badge>
        {preflight && (
          <Badge tone="neutral">
            估算 {preflight.totalFrames} 帧 ≈ {preflight.totalSeconds.toFixed(1)}s
          </Badge>
        )}
        {block > 0 && <Badge tone="danger">{block} 个阻断</Badge>}
        {warn > 0 && <Badge tone="warn">{warn} 个提示</Badge>}
        {renderable && <Badge tone="success">可渲染</Badge>}
        {loading && (
          <span className="muted small row gap-1">
            <Spinner size={12} /> 正在预检…
          </span>
        )}
      </span>
      <span
        className={saveError ? "row gap-2 small danger-text" : "row gap-2 muted small"}
        aria-live="polite"
      >
        {saveError ? (
          <>
            <XCircle size={12} /> 保存失败：{saveError}
          </>
        ) : saving ? (
          <>
            <Spinner size={12} /> 保存中…
          </>
        ) : dirty ? (
          <>
            <Save size={12} /> 未保存的修改
          </>
        ) : (
          "已保存"
        )}
      </span>
      <span className="spacer" />
      <Button variant="ghost" size="sm" onClick={onOpenQueue}>
        查看队列
      </Button>
      <Button
        variant="primary"
        size="sm"
        icon={block > 0 ? <AlertTriangle size={13} /> : <Clapperboard size={13} />}
        onClick={onRender}
        loading={rendering}
        disabled={loading || block > 0 || shotCount === 0}
      >
        渲染整板
      </Button>
    </footer>
  );
}
