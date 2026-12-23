import { useMutation } from "@tanstack/react-query";
import { Check, Copy, Settings2, Sparkles, Wand2 } from "lucide-react";
import { useState } from "react";
import { api, ApiError } from "../../lib/api";
import { normalizePromptLanguage, promptLanguageLabel } from "../../lib/promptLanguage";
import { useBootstrap, useLlmStatus } from "../../lib/queries";
import type { PromptLanguage, PromptOptimizeResult, Spec } from "../../lib/types";
import { toast } from "../../stores/toasts";
import { Badge, Button, InlineAlert, Modal, Spinner } from "../ui";
import { PromptLanguageSelect } from "../prompt/PromptLanguageField";

/**
 * FaceFix / localized-inpaint prompt rewrite.
 *
 * The inpaint page hides the generic prompt-assistant dialog because the
 * backend dispatches `spec.mode === "inpaint"` to a FaceFix-specific system
 * prompt. This dialog keeps the same single input → single result flow as the
 * dub dialog: draft → 生成 → preview → 复制 / 应用到提示词.
 */
export function FaceFixPromptDialog({
  spec,
  onClose,
  onApply,
}: {
  spec: Spec;
  onClose: () => void;
  onApply: (text: string) => void;
}) {
  const statusQuery = useLlmStatus();
  const bootstrapQuery = useBootstrap();
  const status = statusQuery.data;
  const [source, setSource] = useState(() => spec.prompt.text || "");
  const [language, setLanguage] = useState<PromptLanguage>(() =>
    normalizePromptLanguage(
      bootstrapQuery.data?.settings.settings.promptAssistant.defaults.language,
    ),
  );
  const [result, setResult] = useState<PromptOptimizeResult | null>(null);
  const [error, setError] = useState("");

  const providerLabel =
    status?.provider === "local"
      ? `本地 · ${status.local.modelLabel || status.local.state}`
      : status?.provider === "cloud"
        ? `云端 · ${status.cloud.model || "未配置"}`
        : "未启用";

  const optimize = useMutation({
    mutationFn: () =>
      api.optimizePrompt({
        spec,
        brief: source,
        action: "polish",
        options: { existingPrompt: source, outputLanguage: language },
      }),
    onMutate: () => {
      setError("");
      setResult(null);
    },
    onSuccess: (data) => setResult(data),
    onError: (err) =>
      setError(
        err instanceof ApiError
          ? `${err.message}${err.detail ? ` · ${err.detail}` : ""}`
          : String(err),
      ),
  });

  const copy = async () => {
    if (!result) return;
    try {
      await navigator.clipboard.writeText(result.prompt.text);
      toast.success("已复制提示词");
    } catch {
      toast.error("复制失败", "请手动选择文本复制");
    }
  };

  const pending = optimize.isPending;

  return (
    <Modal
      open
      onOpenChange={(next) => {
        if (!next && !pending) onClose();
      }}
      title={
        <span className="row gap-2">
          <Wand2 size={18} /> AI 优化人脸修复提示词
        </span>
      }
      description="按 tela 官方示例的写法改写：一句「细节 + matching …」短语，只描述遮罩区域内要出现的内容（身份、五官、自然皮肤纹理），匹配画布光照 / 色温 / 颗粒；不要写运镜、背景、遮罩或 before/after。输出语言可选中文或 English；FaceFix 官方配方用 --denoise 0.65。"
      size="lg"
      preventClose={pending}
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={pending}>
            关闭
          </Button>
          <span className="spacer" />
          <Button
            variant="primary"
            icon={<Check size={14} />}
            disabled={!result || pending}
            onClick={() => result && onApply(result.prompt.text)}
          >
            应用到提示词
          </Button>
        </>
      }
    >
      <div className="dub-ai">
        <div className="row gap-2 wrap">
          <Badge tone={status?.canOptimize ? "success" : "warn"}>{providerLabel}</Badge>
          {status?.provider === "local" && status.local.modelPendingRestart && (
            <>
              <Badge tone="warn">重启后生效</Badge>
              <span className="muted small">
                运行中：{status.local.runningModelLabel || "旧模型"}
              </span>
            </>
          )}
          {status?.reason && <span className="muted small">{status.reason}</span>}
          <span className="spacer" />
          <Button
            variant="ghost"
            size="sm"
            icon={<Settings2 size={13} />}
            onClick={() => {
              window.location.hash = "#/settings/prompt";
            }}
          >
            设置
          </Button>
        </div>

        <label className="field">
          <span className="field-label">重绘描述</span>
          <textarea
            className="input textarea"
            rows={7}
            value={source}
            onChange={(event) => setSource(event.target.value)}
            placeholder="只描述遮罩区域内应该出现什么，例如人物五官、皮肤与光照；不要写镜头运动或背景变化。"
            spellCheck={false}
          />
          <span className="field-hint">
            取自提示词输入框，可先改后生成；结果不会自动覆盖，确认后再应用。
          </span>
          <span className="field-hint">
            官方示例：<code className="mono">Sharp natural eyes, lips, and skin texture matching her exact likeness.</code>{" "}
            / <code className="mono">Sharp natural skin texture and eyes matching &lt;Picture 1&gt;.</code>
          </span>
        </label>

        <div className="row gap-2 wrap">
          <PromptLanguageSelect
            value={language}
            onChange={setLanguage}
            disabled={pending}
            title="FaceFix 提示词输出语言；<Picture N> 等标签保持原格式"
          />
          <Button
            variant="primary"
            icon={pending ? <Spinner size={14} /> : <Sparkles size={14} />}
            loading={pending}
            disabled={pending || !status?.canOptimize || !source.trim()}
            onClick={() => optimize.mutate()}
          >
            {pending ? "生成中…" : "生成"}
          </Button>
          {!status?.canOptimize && (
            <span className="muted small">在 设置 → 提示词助手 配置云端或本地模型后可用</span>
          )}
        </div>

        {error && (
          <InlineAlert tone="danger" title="优化失败">
            {error}
          </InlineAlert>
        )}

        {result && (
          <>
            <div className="pa-meta muted small">
              <span>{result.meta.model || result.meta.provider}</span>
              <span>{result.meta.elapsedMs} ms</span>
              <span>{result.prompt.charCount} 字符</span>
              <span>
                输出 {promptLanguageLabel(normalizePromptLanguage(result.meta.outputLanguage))}
              </span>
              {result.meta.repaired && <Badge tone="warn">已修复</Badge>}
            </div>
            <pre className="preformatted small dub-ai-result">{result.prompt.text}</pre>
            {result.prompt.warnings.length > 0 && (
              <ul className="plain-list small warn-text">
                {result.prompt.warnings.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            )}
            <div className="row gap-2">
              <Button variant="secondary" size="sm" icon={<Copy size={13} />} onClick={() => void copy()}>
                复制
              </Button>
            </div>
          </>
        )}
      </div>
    </Modal>
  );
}
