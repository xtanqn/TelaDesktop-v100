import { useEffect } from "react";
import { QueryClient, useQueryClient } from "@tanstack/react-query";
import { api } from "./api";
import type { Job, JobPreview, JobProgress } from "./types";
import { toast } from "../stores/toasts";
import { useLiveStore } from "../stores/live";

interface EngineEventPayload {
  state?: string;
  phase?: string | null;
  message?: string;
  pct?: number | null;
  version?: string | null;
  operation?: string | null;
  active?: { version?: string } | null;
  error?: { code?: string; message?: string; detail?: string } | null;
}

interface JobEventPayload {
  jobId?: string;
  status?: string;
  pct?: number | null;
  step?: number | null;
  total?: number | null;
  phase?: string | null;
  activityAt?: string | null;
  seq?: number;
  width?: number;
  height?: number;
  source?: string | null;
  transport?: string | null;
  fps?: number | null;
  at?: string | null;
  error?: { code?: string; message?: string; detail?: string; hint?: string } | null;
  durationS?: number | null;
}

/**
 * Merge one SSE payload into a cached ``JobProgress``.
 *
 * ``job.finished`` moves the block to its terminal 100 % state: the runner stops
 * emitting the moment the engine exits, so the cached block would otherwise keep
 * describing the last live phase (usually ``saving``) forever.
 */
function patchProgress(
  current: JobProgress | null | undefined,
  name: string,
  payload: JobEventPayload,
): JobProgress | null {
  if (name === "job.finished") {
    return {
      phase: "done",
      step: current?.step ?? null,
      total: current?.total ?? null,
      pct: 100,
      activityAt: payload.activityAt ?? current?.activityAt ?? null,
    };
  }
  if (name === "job.failed" || name === "job.cancelled" || name === "job.created") {
    // Failed and cancelled jobs keep the phase they died in; the detail card is
    // only rendered for running/succeeded, so nothing stale stays on screen.
    return current ?? null;
  }
  if (name === "job.started") {
    return { phase: "starting", step: null, total: null, pct: null, activityAt: payload.activityAt ?? null };
  }
  if (name !== "job.progress") return current ?? null;
  return {
    phase: typeof payload.phase === "string" ? payload.phase : (current?.phase ?? "running"),
    step: typeof payload.step === "number" ? payload.step : null,
    total: typeof payload.total === "number" ? payload.total : null,
    pct: typeof payload.pct === "number" ? payload.pct : null,
    activityAt: typeof payload.activityAt === "string" ? payload.activityAt : (current?.activityAt ?? null),
  };
}

/** Monotonic logical clock shared by SSE patches and polling responses. */
let eventSeq = 0;

/** Logical time of the progress block currently cached for each job. */
const progressSeq = new Map<string, number>();

function nextEventSeq(): number {
  eventSeq += 1;
  return eventSeq;
}

/**
 * Store ``next`` as a job's progress unless a later write already landed.
 *
 * The queue list refetches every 2 s and the open detail every 3 s; a fetch that
 * started before an SSE event resolves after it and would otherwise write the
 * older progress back, making the detail freeze or jump backwards while the list
 * kept advancing. Every write therefore carries the logical time it was
 * *produced* at (request start for a poll, event time for SSE) and the newest
 * one wins.
 *
 * The stamp lives per job rather than per progress object so that a response
 * which dropped the block (``null``) can win too — otherwise the first SSE block
 * ever stamped would shadow every later poll for the rest of the session, which
 * is what pinned the card to a finished job's last phase.
 */
export function mergeNewerProgress(
  jobId: string,
  current: JobProgress | null | undefined,
  next: JobProgress | null | undefined,
  seq: number,
): JobProgress | null {
  if (seq < (progressSeq.get(jobId) ?? 0)) return current ?? null;
  progressSeq.set(jobId, seq);
  return next ?? null;
}

/**
 * Fetch one job for polling, keeping SSE progress that arrived mid-flight.
 *
 * The logical time is taken *before* the request, so an SSE event received while
 * it is in flight gets a higher one and wins the merge; anything else lets the
 * freshly fetched block (including its terminal ``done``) through.
 */
export async function fetchJobPreservingProgress(queryClient: QueryClient, id: string): Promise<Job> {
  const seq = nextEventSeq();
  const { job } = await api.job(id);
  const current = queryClient.getQueryData<Job>(["job", id]);
  // Preview frames are sequenced too: a poll that started before an SSE frame
  // arrived must not put the older URL back on the canvas.
  const preview =
    current?.preview && (!job.preview || current.preview.seq > job.preview.seq)
      ? current.preview
      : job.preview;
  return {
    ...job,
    preview,
    progress: mergeNewerProgress(id, current?.progress ?? null, job.progress, seq),
  };
}

function patchJobProgressQueries(queryClient: QueryClient, payload: JobEventPayload, name: string): void {
  const jobId = payload.jobId;
  if (!jobId) return;
  const seq = nextEventSeq();
  // ``patchProgress`` reads the cached block so a terminal event can keep the
  // step counter the job reached; each cache entry therefore patches from its
  // own current value rather than from a payload-only placeholder.
  const apply = (current: Job | undefined): Job | undefined => {
    if (!current) return current;
    const next = patchProgress(current.progress, name, payload);
    return { ...current, progress: mergeNewerProgress(jobId, current.progress, next, seq) };
  };
  queryClient.setQueryData<Job>(["job", jobId], apply);
  queryClient.setQueriesData<{ jobs: Job[] }>({ queryKey: ["jobs"] }, (current) => {
    if (!current?.jobs) return current;
    let changed = false;
    const jobs = current.jobs.map((job) => {
      if (job.id !== jobId) return job;
      changed = true;
      return apply(job) as Job;
    });
    return changed ? { ...current, jobs } : current;
  });
}

/** Patch only the preview block; ``job.preview`` is not a status transition. */
function patchJobPreviewQueries(queryClient: QueryClient, payload: JobEventPayload): void {
  const jobId = payload.jobId;
  if (!jobId || typeof payload.seq !== "number") return;
  const preview: JobPreview = {
    seq: payload.seq,
    step: typeof payload.step === "number" ? payload.step : null,
    total: typeof payload.total === "number" ? payload.total : null,
    width: typeof payload.width === "number" ? payload.width : 0,
    height: typeof payload.height === "number" ? payload.height : 0,
    source: typeof payload.source === "string" ? payload.source : "",
    transport: typeof payload.transport === "string" ? payload.transport : "",
    fps: typeof payload.fps === "number" ? payload.fps : 0,
    at: typeof payload.at === "string" ? payload.at : null,
  };
  const apply = (job: Job | undefined): Job | undefined => {
    if (!job) return job;
    // Replayed or reordered events must never move the preview backwards.
    if (job.preview && job.preview.seq > preview.seq) return job;
    return { ...job, preview };
  };
  queryClient.setQueryData<Job>(["job", jobId], apply);
  queryClient.setQueriesData<{ jobs: Job[] }>({ queryKey: ["jobs"] }, (current) => {
    if (!current?.jobs) return current;
    let changed = false;
    const jobs = current.jobs.map((job) => {
      if (job.id !== jobId) return job;
      changed = true;
      return { ...job, preview };
    });
    return changed ? { ...current, jobs } : current;
  });
}

export function useServerEvents(): void {
  const queryClient = useQueryClient();
  // Actions are read from the store instead of being subscribed to. Subscribing
  // put them in the effect deps, so any library upgrade (e.g. zustand 5 handing
  // out a new function reference on each set) tore down and reopened the SSE
  // connection, and in-flight job.progress patches were lost.
  const setConnected = useLiveStore.getState().setConnected;
  const applyInstallEvent = useLiveStore.getState().applyInstallEvent;
  const applyJobEvent = useLiveStore.getState().applyJobEvent;
  const applyDownloadEvent = useLiveStore.getState().applyDownloadEvent;

  useEffect(() => {
    const source = new EventSource("/api/events");
    source.onopen = () => setConnected(true);
    source.onerror = () => setConnected(false);

    const onState = (event: MessageEvent) => {
      try {
        const payload = JSON.parse(event.data) as EngineEventPayload;
        applyInstallEvent(payload as Record<string, unknown>);
      } catch {
        /* ignore malformed event */
      }
    };

    const onStarted = () => {
      applyInstallEvent({ state: "running", phase: "prepare", message: "准备中…", pct: null });
    };

    const onFinished = (event: MessageEvent) => {
      try {
        const payload = JSON.parse(event.data) as EngineEventPayload;
        applyInstallEvent({
          state: "succeeded",
          phase: "done",
          pct: 100,
          message: "引擎已更新",
          version: payload.active?.version ?? payload.version ?? null,
        });
        const version = payload.active?.version;
        toast.success("引擎更新完成", version ? `当前版本 ${version}` : undefined);
      } catch {
        toast.success("引擎更新完成");
      }
      void queryClient.invalidateQueries({ queryKey: ["engine"] });
      void queryClient.invalidateQueries({ queryKey: ["bootstrap"] });
      void queryClient.invalidateQueries({ queryKey: ["doctor"] });
    };

    const onFailed = (event: MessageEvent) => {
      let message = "请查看日志后重试";
      try {
        const payload = JSON.parse(event.data) as EngineEventPayload;
        message = payload.error?.message || payload.message || message;
      } catch {
        /* ignore */
      }
      applyInstallEvent({ state: "failed", message, error: { code: "ENGINE_FAILED", message, detail: "" } });
      toast.error("引擎更新失败", message);
      void queryClient.invalidateQueries({ queryKey: ["engine"] });
    };

    const onCancelled = () => {
      applyInstallEvent({ state: "cancelled", message: "已取消引擎更新", busy: false });
      toast.warn("已取消引擎更新");
      void queryClient.invalidateQueries({ queryKey: ["engine"] });
    };

    // -- dependency install events ---------------------------------------
    const onDepState = () => {
      void queryClient.invalidateQueries({ queryKey: ["deps"] });
    };

    const onDepFinished = (event: MessageEvent) => {
      let version = "";
      let name = "依赖";
      try {
        const payload = JSON.parse(event.data) as { name?: string; version?: string };
        name = payload.name === "ffmpeg" ? "FFmpeg" : payload.name === "llama" ? "llama.cpp" : "依赖";
        version = payload.version || "";
      } catch {
        /* ignore malformed event */
      }
      toast.success(`${name} 安装完成`, version || undefined);
      void queryClient.invalidateQueries({ queryKey: ["deps"] });
      void queryClient.invalidateQueries({ queryKey: ["bootstrap"] });
    };

    const onDepFailed = (event: MessageEvent) => {
      let message = "请查看依赖设置后重试";
      try {
        const payload = JSON.parse(event.data) as {
          error?: { message?: string };
          name?: string;
        };
        message = payload.error?.message || message;
      } catch {
        /* ignore */
      }
      toast.error("依赖安装失败", message);
      void queryClient.invalidateQueries({ queryKey: ["deps"] });
    };

    const onDepCancelled = () => {
      toast.warn("已取消依赖安装");
      void queryClient.invalidateQueries({ queryKey: ["deps"] });
    };

    const onLlmState = () => {
      void queryClient.invalidateQueries({ queryKey: ["llm"] });
    };

    const onServeState = (event: MessageEvent) => {
      let payload: { state?: string; error?: { message?: string } | null } = {};
      try {
        payload = JSON.parse(event.data) as typeof payload;
      } catch {
        /* ignore malformed event */
      }
      void queryClient.invalidateQueries({ queryKey: ["serve"] });
      void queryClient.invalidateQueries({ queryKey: ["serve-log"] });
      if (payload.state === "failed") {
        toast.error("tela serve 启动失败", payload.error?.message || "打开服务页查看日志");
      } else if (payload.state === "degraded") {
        toast.warn("tela serve 无响应", "进程仍在，但 /health 连续失败；可尝试释放显存或停止");
      }
    };

    // -- desktop client self-update --------------------------------------
    const onAppUpdate = () => {
      void queryClient.invalidateQueries({ queryKey: ["app-update"] });
    };

    const onAppUpdateFinished = (event: MessageEvent) => {
      let version = "";
      try {
        const payload = JSON.parse(event.data) as { update?: { version?: string } };
        version = payload.update?.version || "";
      } catch {
        /* ignore malformed event */
      }
      toast.success("客户端更新已下载", version ? `Tela Desktop ${version} 等待安装` : undefined);
      void queryClient.invalidateQueries({ queryKey: ["app-update"] });
    };

    const onAppUpdateFailed = (event: MessageEvent) => {
      let message = "请检查网络后重试";
      try {
        const payload = JSON.parse(event.data) as { error?: { message?: string } };
        message = payload.error?.message || message;
      } catch {
        /* ignore malformed event */
      }
      toast.error("客户端更新失败", message);
      void queryClient.invalidateQueries({ queryKey: ["app-update"] });
    };

    const onAppUpdateCancelled = () => {
      toast.warn("已取消客户端更新");
      void queryClient.invalidateQueries({ queryKey: ["app-update"] });
    };

    // -- job events ------------------------------------------------------
    const jobHandler = (name: string) => (event: MessageEvent) => {
      let payload: JobEventPayload = {};
      try {
        payload = JSON.parse(event.data) as JobEventPayload;
      } catch {
        /* ignore malformed event */
      }
      if (name === "job.preview") {
        // A preview frame is not a status transition: patch the image metadata
        // only, without refetching the job or re-rendering the queue.
        patchJobPreviewQueries(queryClient, payload);
        return;
      }
      applyJobEvent(name, payload as Record<string, unknown>);
      // Terminal states are worth an in-app notification; logs/progress are not.
      const jobTitle =
        String((payload as Record<string, unknown>).title || "") ||
        String(((payload as Record<string, unknown>).job as Record<string, unknown> | undefined)?.title || "");
      if (name === "job.finished") {
        toast.success("生成完成", jobTitle || undefined);
      } else if (name === "job.failed") {
        const diagnosis = (payload as Record<string, unknown>).diagnosis as Record<string, unknown> | undefined;
        toast.error("生成失败", String(diagnosis?.message || jobTitle || "打开队列查看日志"));
      } else if (name === "job.cancelled") {
        toast.warn("任务已取消", jobTitle || undefined);
      }
      if (payload.jobId) {
        // Patch the cached job in place instead of only invalidating: a refetch
        // is async and the list/detail would keep showing the previous value
        // (that lag made the bar and its label disagree).
        patchJobProgressQueries(queryClient, payload, name);
        void queryClient.invalidateQueries({ queryKey: ["job-logs", payload.jobId] });
      }
      if (name !== "job.log" && name !== "job.progress") {
        if (payload.jobId) void queryClient.invalidateQueries({ queryKey: ["job", payload.jobId] });
        void queryClient.invalidateQueries({ queryKey: ["jobs"] });
      }
    };

    // -- download events -------------------------------------------------
    const onDownload = (event: MessageEvent) => {
      let payload: Record<string, unknown> = {};
      try {
        payload = JSON.parse(event.data) as Record<string, unknown>;
      } catch {
        /* ignore malformed event */
      }
      applyDownloadEvent(payload);
      // Terminal transitions change the asset list (a finished file becomes a
      // selectable checkpoint), and failures are worth surfacing once.
      const state = String(payload.state || "");
      const label = String(payload.label || payload.modelId || "");
      if (state === "complete") {
        toast.success("模型下载完成", label || undefined);
        void queryClient.invalidateQueries({ queryKey: ["models"] });
        void queryClient.invalidateQueries({ queryKey: ["validate"] });
        void queryClient.invalidateQueries({ queryKey: ["bootstrap"] });
        void queryClient.invalidateQueries({ queryKey: ["downloads"] });
      } else if (state === "failed") {
        const error = payload.error as { message?: string; detail?: string } | null | undefined;
        // Prefer ``detail``: it carries the real cause (HTTP 403, invalid proxy,
        // exception type). Falling back to the generic message hid the reason.
        toast.error("模型下载失败", error?.detail || error?.message || label || undefined);
        void queryClient.invalidateQueries({ queryKey: ["downloads"] });
      }
    };

    const jobEvents = [
      "job.created",
      "job.started",
      "job.log",
      "job.progress",
      "job.preview",
      "job.finished",
      "job.failed",
      "job.cancelled",
    ];
    const listeners = jobEvents.map((name) => [name, jobHandler(name)] as const);

    source.addEventListener("engine.state", onState as EventListener);
    source.addEventListener("engine.install.started", onStarted as EventListener);
    source.addEventListener("engine.install.finished", onFinished as EventListener);
    source.addEventListener("engine.install.failed", onFailed as EventListener);
    source.addEventListener("engine.install.cancelled", onCancelled as EventListener);
    source.addEventListener("dep.install.state", onDepState as EventListener);
    source.addEventListener("dep.install.finished", onDepFinished as EventListener);
    source.addEventListener("dep.install.failed", onDepFailed as EventListener);
    source.addEventListener("dep.install.cancelled", onDepCancelled as EventListener);
    source.addEventListener("llm.state", onLlmState as EventListener);
    source.addEventListener("serve.state", onServeState as EventListener);
    source.addEventListener("model.download.state", onDownload as EventListener);
    source.addEventListener("app.update.state", onAppUpdate as EventListener);
    source.addEventListener("app.update.available", onAppUpdate as EventListener);
    source.addEventListener("app.update.started", onAppUpdate as EventListener);
    source.addEventListener("app.update.finished", onAppUpdateFinished as EventListener);
    source.addEventListener("app.update.failed", onAppUpdateFailed as EventListener);
    source.addEventListener("app.update.cancelled", onAppUpdateCancelled as EventListener);
    source.addEventListener("app.update.installing", onAppUpdate as EventListener);
    for (const [name, handler] of listeners) {
      source.addEventListener(name, handler as EventListener);
    }

    return () => {
      source.removeEventListener("engine.state", onState as EventListener);
      source.removeEventListener("engine.install.started", onStarted as EventListener);
      source.removeEventListener("engine.install.finished", onFinished as EventListener);
      source.removeEventListener("engine.install.failed", onFailed as EventListener);
      source.removeEventListener("engine.install.cancelled", onCancelled as EventListener);
      source.removeEventListener("dep.install.state", onDepState as EventListener);
      source.removeEventListener("dep.install.finished", onDepFinished as EventListener);
      source.removeEventListener("dep.install.failed", onDepFailed as EventListener);
      source.removeEventListener("dep.install.cancelled", onDepCancelled as EventListener);
      source.removeEventListener("llm.state", onLlmState as EventListener);
      source.removeEventListener("serve.state", onServeState as EventListener);
      source.removeEventListener("model.download.state", onDownload as EventListener);
      source.removeEventListener("app.update.state", onAppUpdate as EventListener);
      source.removeEventListener("app.update.available", onAppUpdate as EventListener);
      source.removeEventListener("app.update.started", onAppUpdate as EventListener);
      source.removeEventListener("app.update.finished", onAppUpdateFinished as EventListener);
      source.removeEventListener("app.update.failed", onAppUpdateFailed as EventListener);
      source.removeEventListener("app.update.cancelled", onAppUpdateCancelled as EventListener);
      source.removeEventListener("app.update.installing", onAppUpdate as EventListener);
      for (const [name, handler] of listeners) {
        source.removeEventListener(name, handler as EventListener);
      }
      source.close();
      setConnected(false);
    };
  }, [queryClient]);
}
