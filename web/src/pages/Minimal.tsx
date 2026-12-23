import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { BookOpen, Play, TriangleAlert } from "lucide-react";
import { api, ApiError } from "../lib/api";
import type { Bootstrap, MinimalDependency, MinimalProfile, Spec } from "../lib/types";
import { useServe, useValidation } from "../lib/queries";
import {
  applyFix,
  dimensionsFor,
  framesForDuration,
  isAutoFixable,
  isNormalizationOf,
  mergeServerFixes,
  specKey,
  withSelfLift,
} from "../lib/spec";
import { queueHash } from "../lib/router";
import { toast } from "../stores/toasts";
import { Badge, Button, Card, CardBody, ConfirmDialog, Spinner, Tooltip, usePageMeta } from "../components/ui";
import { AssetSlots } from "../components/workbench/AssetSlots";
import { PromptEditor } from "../components/workbench/PromptEditor";
import { IssueModal, IssueSummary } from "../components/workbench/IssueList";
import { MinimalModePicker } from "../components/minimal/MinimalModePicker";
import { MinimalOutputFields } from "../components/minimal/MinimalOutputFields";
import { MinimalModelFields } from "../components/minimal/MinimalModelFields";
import { MinimalReadDialog } from "../components/minimal/MinimalReadDialog";

const DEBOUNCE_MS = 350;
const INITIAL_MODE = "ref2va-multi";

export function MinimalPage({
  bootstrap,
  onNavigate,
}: {
  bootstrap: Bootstrap;
  onNavigate: (hash: string) => void;
}) {
  usePageMeta("极简生成", "固定 8 步 · euler · SelfLift 2×");

  const [profile, setProfile] = useState<MinimalProfile | null>(null);
  const [spec, setSpecState] = useState<Spec | null>(null);
  const [loading, setLoading] = useState(true);
  const [initError, setInitError] = useState("");
  const [switching, setSwitching] = useState<string | null>(null);
  const [checkpointBusy, setCheckpointBusy] = useState<string | null>(null);
  const [debounced, setDebounced] = useState<Spec | null>(null);
  const [readOpen, setReadOpen] = useState(false);
  const [issueOpen, setIssueOpen] = useState(false);
  const [serveConflictOpen, setServeConflictOpen] = useState(false);
  const [starting, setStarting] = useState(false);

  const specRef = useRef<Spec | null>(null);
  const adoptingRef = useRef("");
  const startPending = useRef(false);

  const serveQuery = useServe();
  const serveOwner = String(serveQuery.data?.serve.owner || "manual");
  const serveRunning = Boolean(serveQuery.data?.serve.running);
  // A resident process started by the workbench is our hot-start executor,
  // not the manual serve that steals VRAM from a render.
  const manualServeRunning = serveRunning && serveOwner !== "workbench";
  const queryClient = useQueryClient();

  const applySpec = useCallback((next: Spec) => {
    specRef.current = next;
    setSpecState(next);
  }, []);

  const loadProfile = useCallback(
    async (mode: string, previous: Spec | null, checkpoint = "") => {
      const payload = await api.minimalProfile(mode, checkpoint);
      const base = payload.spec;
      const next = previous ? composeSpec(base, previous) : base;
      setProfile(payload.profile);
      applySpec(next);
      setDebounced(next);
      adoptingRef.current = "";
      return payload.profile;
    },
    [applySpec],
  );

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    loadProfile(INITIAL_MODE, null)
      .catch((error) => {
        if (!cancelled) {
          setInitError(error instanceof ApiError ? error.message : "无法读取极简生成配置");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [loadProfile]);

  useEffect(() => {
    if (!spec) return;
    const timer = window.setTimeout(() => setDebounced(spec), DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [spec]);

  const validation = useValidation(debounced);
  const issues = validation.data?.issues ?? [];
  const summary = validation.data?.summary;
  const validationStale = debounced === null || specKey(debounced) !== specKey(spec ?? null);
  const checking = validationStale || validation.isFetching;
  const effectiveSummary = validationStale ? undefined : summary;
  const blockCount = effectiveSummary?.block ?? 0;
  const modeLabel = profile?.modes.find((mode) => mode.id === spec?.mode)?.label ?? spec?.mode ?? "";

  // Adopt the server's normalization once per distinct verdict, exactly like
  // the workbench. The guard prevents a placeholder response for the previous
  // spec from reverting the edit that triggered it.
  useEffect(() => {
    if (validation.isPlaceholderData) return;
    const normalized = validation.data?.spec;
    const current = specRef.current;
    if (!normalized || !current || !debounced) return;
    if (specKey(debounced) !== specKey(current)) return;
    if (specKey(normalized) !== specKey(debounced) && !isNormalizationOf(normalized, debounced)) return;
    const incoming = specKey(normalized);
    if (incoming === specKey(current) || adoptingRef.current === incoming) return;
    adoptingRef.current = incoming;
    applySpec(mergeServerFixes(debounced, normalized, current));
  }, [applySpec, debounced, validation.data, validation.isPlaceholderData]);

  const modeMeta = profile?.modes.find((mode) => mode.id === spec?.mode);
  const audioMode = spec?.audio.mode ?? "generate";
  const selfLiftEnabled = spec?.latentUpscale?.enabled ?? true;
  const dependencyProblems = useMemo(
    () => blockingDependencies(profile?.dependencies ?? [], audioMode, selfLiftEnabled),
    [profile, audioMode, selfLiftEnabled],
  );
  const displayDependencies = useMemo(
    () =>
      (profile?.dependencies ?? []).filter(
        (dep) => dep.key !== "latentUpscaler" || selfLiftEnabled,
      ),
    [profile, selfLiftEnabled],
  );
  const materialIssue = spec ? missingMaterial(spec) : "";

  const switchMode = useCallback(
    async (mode: string) => {
      const current = specRef.current;
      if (!current || mode === current.mode || switching) return;
      setSwitching(mode);
      try {
        const nextProfile = await loadProfile(mode, current, current.model.checkpoint);
        const next = specRef.current;
        const cleared =
          next !== null &&
          (current.refs.length > next.refs.length ||
            (current.firstFrame !== "" && next.firstFrame === "") ||
            (current.lastFrame !== "" && next.lastFrame === ""));
        const label = nextProfile.modes.find((item) => item.id === mode)?.label ?? mode;
        toast.info(`已切换为${label}`, cleared ? "不兼容素材已清空" : undefined);
      } catch (error) {
        toast.error("切换模式失败", error instanceof ApiError ? error.message : String(error));
      } finally {
        setSwitching(null);
      }
    },
    [loadProfile, switching],
  );

  const selectCheckpoint = useCallback(
    async (value: string) => {
      const current = specRef.current;
      if (!current || value === current.model.checkpoint || checkpointBusy) return;
      setCheckpointBusy(value);
      try {
        await loadProfile(current.mode, current, value);
        toast.success("主模型已切换");
      } catch (error) {
        toast.error("切换主模型失败", error instanceof ApiError ? error.message : String(error));
      } finally {
        setCheckpointBusy(null);
      }
    },
    [checkpointBusy, loadProfile],
  );

  const fixIssue = useCallback(
    (issue: (typeof issues)[number]) => {
      const current = specRef.current;
      if (!current || !isAutoFixable(issue)) return;
      applySpec(applyFix(current, issue));
      toast.info("已应用修复", issue.fix?.label);
    },
    [applySpec],
  );

  const startJob = useCallback(
    async (options?: { ignoreServe?: boolean }) => {
      const current = specRef.current;
      if (!current || startPending.current) return;
      if (missingMaterial(current)) {
        toast.warn("素材还没准备好", missingMaterial(current));
        return;
      }
      if (manualServeRunning && !options?.ignoreServe) {
        setServeConflictOpen(true);
        return;
      }
      startPending.current = true;
      setStarting(true);
      try {
        // Re-read the profile at submit time: the checkpoint list and paths can
        // change after page load, and the user may have selected another model.
        const fresh = await api.minimalProfile(current.mode, current.model.checkpoint);
        setProfile(fresh.profile);
        const blocked = blockingDependencies(
          fresh.profile.dependencies,
          current.audio.mode,
          current.latentUpscale?.enabled ?? true,
        );
        if (blocked.length > 0) {
          toast.error(
            "固定依赖未就绪",
            blocked.map((dep) => `${dep.label}（${dep.state}）`).join(" · "),
          );
          return;
        }
        const merged: Spec = {
          ...current,
          model: fresh.spec.model,
          sampling: fresh.spec.sampling,
          latentUpscale: withSelfLift(fresh.spec, current.latentUpscale?.enabled ?? true),
          quant: fresh.spec.quant,
        };
        applySpec(merged);
        setDebounced(merged);
        const verdict = await api.validate(merged);
        queryClient.setQueryData(["validate", specKey(merged)], verdict);
        if ((verdict.summary?.block ?? 0) > 0) {
          setIssueOpen(true);
          toast.warn("还有阻断项", "修掉阻断项后才能开始生成");
          return;
        }
        const result = await api.createJob(merged, `极简生成 · ${modeLabel || merged.mode}`);
        toast.success("已加入队列", result.job.id);
        onNavigate(queueHash(result.job.id));
      } catch (error) {
        if (error instanceof ApiError) {
          toast.error("无法开始生成", error.detail ? `${error.message}：${error.detail}` : error.message);
        } else {
          toast.error("无法开始生成", String(error));
        }
      } finally {
        startPending.current = false;
        setStarting(false);
      }
    },
    [applySpec, modeLabel, onNavigate, queryClient, manualServeRunning],
  );

  const stopServeAndStart = useMutation({
    mutationFn: () => api.stopServe(),
    onSuccess: () => {
      setServeConflictOpen(false);
      toast.info("tela serve 已停止", "继续入队本次渲染");
      void startJob({ ignoreServe: true });
    },
    onError: (error) =>
      toast.error("无法停止 tela serve", error instanceof ApiError ? error.message : String(error)),
  });

  const startOnce = useCallback(() => {
    void startJob();
  }, [startJob]);

  if (loading) {
    return (
      <div className="page minimal-page">
        <div className="workbench-loading">
          <Spinner size={18} /> 正在读取极简生成配置…
        </div>
      </div>
    );
  }

  if (initError || !spec || !profile) {
    return (
      <div className="page minimal-page">
        <Card>
          <CardBody>
            <h2>极简生成无法初始化</h2>
            <p className="muted">{initError || "配置读取失败"}</p>
            <div className="row gap-2">
              <Button variant="primary" onClick={() => window.location.reload()}>
                重新加载
              </Button>
              <Button variant="ghost" onClick={() => onNavigate("#/settings/paths")}>
                检查模型路径
              </Button>
            </div>
          </CardBody>
        </Card>
      </div>
    );
  }

  const ctaBlocked = dependencyProblems.length > 0 || Boolean(materialIssue);
  const fixed = profile.fixed;

  return (
    <div className="page minimal-page">
      <div className="minimal-head">
        <div>
          <h2>极简生成</h2>
          <p className="muted small">
            模型、采样和 SelfLift 都已固定；只保留素材、提示词、画面尺寸与时长。
          </p>
        </div>
        <div className="row gap-2 wrap">
          <Badge tone="accent">{fixed.steps} 步</Badge>
          <Badge tone="neutral">{fixed.sampler}</Badge>
          <Badge tone="neutral">SelfLift {fixed.scale}×</Badge>
          {bootstrap.engine.active && <Badge tone="neutral">tela {bootstrap.engine.active.version}</Badge>}
          <Button
            variant="primary"
            className="minimal-read-trigger"
            icon={<BookOpen size={15} />}
            onClick={() => setReadOpen(true)}
          >
            必读
          </Button>
        </div>
      </div>

      <div className="minimal-fixed-bar" aria-label="固定依赖">
        {displayDependencies.map((dep) => (
          <Tooltip key={dep.key} content={dependencyTooltip(dep.name || dep.expected, dep.dir, dep.note)}>
            <span className={`minimal-fixed-chip is-${dep.state}`}>
              <span className={`status-dot is-${dep.state === "ok" ? "ok" : dep.state === "missing" ? "error" : "warn"}`} />
              {dep.label}
            </span>
          </Tooltip>
        ))}
      </div>

      {dependencyProblems.length > 0 && (
        <div className="minimal-warning">
          <TriangleAlert size={16} />
          <div className="minimal-warning-text">
            <strong>固定依赖未就绪</strong>
            <span className="muted small">
              {dependencyProblems
                .map((dep) => `${dep.label}（${stateText(dep.state)}）`)
                .join(" · ")}
            </span>
          </div>
          <span className="spacer" />
          <Button variant="ghost" size="sm" onClick={() => setReadOpen(true)}>
            查看必读
          </Button>
          <Button variant="secondary" size="sm" onClick={() => onNavigate("#/assets")}>
            打开资产页
          </Button>
        </div>
      )}

      <div className="minimal-stack">
        <MinimalModePicker
          modes={profile.modes}
          current={spec.mode}
          pending={switching}
          disabled={Boolean(switching) || starting}
          onSelect={(mode) => void switchMode(mode)}
        />

        <MinimalModelFields
          profile={profile}
          spec={spec}
          busyCheckpoint={checkpointBusy}
          onChange={applySpec}
          onCheckpointChange={(value) => void selectCheckpoint(value)}
        />

        <MinimalOutputFields spec={spec} fixed={fixed} onChange={applySpec} />

        <AssetSlots
          spec={spec}
          onChange={applySpec}
          inputs={modeMeta?.inputs ?? null}
          modeLabel={modeMeta?.label ?? ""}
          frames={modeMeta?.frames}
          promptRefs={false}
          getLatestSpec={() => specRef.current ?? undefined}
          layout="cards"
          defaultSizeExpr={fixed.refSizeExpr}
        />

        <PromptEditor
          spec={spec}
          onChange={applySpec}
          getLatestSpec={() => specRef.current ?? undefined}
          showToolbar={false}
          showNegative={false}
          showMeta={false}
          showOptimize
          rows={12}
        />
      </div>

      <div className="workbench-footer minimal-footer">
        <IssueSummary
          block={blockCount}
          warn={effectiveSummary?.warn ?? 0}
          info={effectiveSummary?.info ?? 0}
          ok={effectiveSummary?.ok ?? false}
          onOpen={() => setIssueOpen(true)}
        />
        {checking && <Spinner size={13} />}
        {materialIssue ? (
          <span className="warn-text small">{materialIssue}</span>
        ) : (
          <span className="muted small">
            {validationStale ? "正在校验当前参数…" : "阻断项为 0 时才允许出片"}
          </span>
        )}
        <span className="spacer" />
        {validation.data?.estimate && (
          <Tooltip content={validation.data.estimate.notes.join(" · ")}>
            <span className={`estimate-chip is-${validation.data.estimate.level}`}>
              ≈ {(validation.data.estimate.vramPeakMb / 1024).toFixed(1)} GB ·{" "}
              {estimateSeconds(validation.data.estimate.seconds)}
            </span>
          </Tooltip>
        )}
        <Tooltip
          content={
            dependencyProblems.length > 0
              ? "先补齐固定依赖模型"
              : materialIssue
                ? materialIssue
                : blockCount > 0
                  ? "先修掉阻断项"
                  : "入队并跳到任务队列"
          }
        >
          <span>
            <Button
              variant="primary"
              icon={starting ? <Spinner size={14} /> : <Play size={15} />}
              onClick={startOnce}
              disabled={ctaBlocked || blockCount > 0 || starting}
            >
              开始生成
            </Button>
          </span>
        </Tooltip>
      </div>

      <p className="muted small row gap-1">
        <TriangleAlert size={12} />
        页面每次打开都会重置为默认参数；切换模式会保留提示词与基础信息，并清空不兼容素材。
      </p>

      <MinimalReadDialog
        open={readOpen}
        onOpenChange={setReadOpen}
        profile={profile}
        onOpenAssets={() => onNavigate("#/assets")}
      />

      <IssueModal
        open={issueOpen}
        onOpenChange={setIssueOpen}
        issues={issues}
        onFix={fixIssue}
        onNavigate={onNavigate}      />

      <ConfirmDialog
        open={serveConflictOpen}
        onOpenChange={setServeConflictOpen}
        title="tela serve 正在运行"
        description="本地渲染和 serve 会争抢同一块显存。停止服务再入队本次任务？正在执行的 API 请求会中断。"
        confirmLabel="停止 serve 并继续"
        tone="danger"
        loading={stopServeAndStart.isPending}
        onConfirm={() => stopServeAndStart.mutate()}
      />
    </div>
  );
}

/** Merge the new profile's fixed fields over the user's editable state. */
function composeSpec(base: Spec, previous: Spec): Spec {
  const frames = base.mode === "i2v" || base.mode === "fl2va-keyframes";
  const refs = base.mode === "ref2va-multi" ? previous.refs : [];
  const firstFrame = frames ? previous.firstFrame : "";
  const lastFrame = base.mode === "fl2va-keyframes" ? previous.lastFrame : "";

  const aspect = previous.output.aspect ?? base.output.aspect;
  const megapixels = previous.output.megapixels ?? base.output.megapixels;
  const durationS = previous.output.durationS ?? base.output.durationS;
  const dims =
    aspect && megapixels ? dimensionsFor(aspect, megapixels) : null;
  const output = {
    ...base.output,
    ...(aspect ? { aspect } : {}),
    ...(megapixels ? { megapixels } : {}),
    ...(durationS ? { durationS, frames: framesForDuration(durationS) } : {}),
    ...(dims ? { width: dims.width, height: dims.height } : {}),
  };

  return {
    ...base,
    refs,
    firstFrame,
    lastFrame,
    output,
    audio: {
      ...base.audio,
      mode: previous.audio?.mode ?? base.audio.mode,
      path: previous.audio?.path ?? base.audio.path,
    },
    latentUpscale: withSelfLift(
      base,
      previous.latentUpscale?.enabled ?? base.latentUpscale?.enabled ?? true,
    ),
    prompt: { ...base.prompt, text: previous.prompt.text },
  };
}

function blockingDependencies(
  dependencies: MinimalDependency[],
  audioMode: string,
  selfLiftEnabled = true,
): MinimalDependency[] {
  return dependencies.filter((dep) => {
    if (!dep.required) return false;
    if (dep.state === "ok") return false;
    if (dep.key === "latentUpscaler" && !selfLiftEnabled) return false;
    // Audio VAE is only consumed when the render produces or reuses audio.
    if (dep.key === "audioVae" && audioMode === "none") return false;
    return true;
  });
}

function missingMaterial(spec: Spec): string {
  if (spec.mode === "i2v" && !spec.firstFrame) return "首帧生视频需要首帧图";
  if (spec.mode === "fl2va-keyframes" && (!spec.firstFrame || !spec.lastFrame)) {
    return "首尾帧生视频需要首帧和尾帧";
  }
  if (
    spec.mode === "ref2va-multi" &&
    !spec.refs.some((ref) => ref.kind === "image" || ref.kind === "video")
  ) {
    return "全能参考至少需要 1 个图片或视频参考";
  }
  return "";
}

function stateText(state: string): string {
  switch (state) {
    case "missing":
      return "缺失";
    case "unsupported":
      return "布局不支持";
    case "unreachable":
      return "目录层级不对";
    case "external":
      return "不在主模型根";
    default:
      return state;
  }
}

function dependencyTooltip(name: string, dir: string, note: string): string {
  return `${name}${dir ? ` · ${dir}/` : ""}${note ? ` · ${note}` : ""}`;
}

function estimateSeconds(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return "—";
  if (seconds < 60) return `${Math.round(seconds)}s`;
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds % 60);
  return `${minutes}m${String(rest).padStart(2, "0")}s`;
}
