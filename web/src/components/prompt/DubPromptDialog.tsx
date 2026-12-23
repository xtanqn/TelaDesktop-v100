import { useMutation } from "@tanstack/react-query";
import { Check, Copy, Settings2, Sparkles, Wand2 } from "lucide-react";
import { useState } from "react";
import { api, ApiError } from "../../lib/api";
import { normalizePromptLanguage, promptLanguageLabel } from "../../lib/promptLanguage";
import { useBootstrap, useLlmStatus } from "../../lib/queries";
import type { PromptLanguage, PromptOptimizeResult, Spec } from "../../lib/types";
import { toast } from "../../stores/toasts";
import { Badge, Button, InlineAlert, Modal, Spinner } from "../ui";
import { PromptLanguageSelect } from "./PromptLanguageField";

/**
 * `--dub` soundtrack prompt rewrite.
 *
 * The dub page has no H3 fields or reference slots, so this dialog is a single
 * input → single result flow: take what the user already wrote in the prompt
 * box, rewrite it into the tela `--dub` spec (sound layer only, `<d>[Language]`
 * lines, 2–3 spoken words per second), then apply it back to the textarea.
 */
export function DubPromptDialog({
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
        spec: { ...spec, prompt: { ...spec.prompt, text: source } },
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
          <Wand2 size={18} /> AI 优化配音提示词
        </span>
      }
      description="按 tela --dub 规范改写：只写声音层，台词用 <d>[语言] … </d>，每秒 2–3 个词；输出语言可选中文或 English。"
      size="lg"
      preventClose={pending}
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={pending}>
            取消
          </Button>
          <span className="spacer" />
          <Button
            variant="primary"
            icon={<Check size={14} />}
            disabled={!result || pending}
            onClick={() => result && onApply(result.prompt.text)}
          >
            应用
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
          <span className="field-label">现有描述</span>
          <textarea
            className="input textarea"
            rows={6}
            value={source}
            onChange={(event) => setSource(event.target.value)}
            placeholder="描述画面里应该出现的声音、台词、环境声与音乐；也可以只写一句大意。"
            spellCheck={false}
          />
          <span className="field-hint">
            取自提示词输入框，可先删减；改写后仍写回该框。台词请保留原话，模型不会替你编台词。
          </span>
        </label>

        <div className="row gap-2 wrap">
          <PromptLanguageSelect
            value={language}
            onChange={setLanguage}
            disabled={pending}
            title="配音提示词输出语言；<d> 台词标签与语言名保持原格式"
          />
          <Button
            variant="primary"
            icon={pending ? <Spinner size={14} /> : <Sparkles size={14} />}
            loading={pending}
            disabled={pending || !status?.canOptimize || !source.trim()}
            onClick={() => optimize.mutate()}
          >
            {pending ? "优化中…" : "生成优化提示词"}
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
              {result.meta.repaired && <Badge tone="warn">已补齐台词标签</Badge>}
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
