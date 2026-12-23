import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  ArrowUpRight,
  Gauge,
  Play,
  Power,
  RefreshCw,
  Server,
  Terminal,
  Wifi,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { RefObject } from "react";
import { api, ApiError } from "../lib/api";
import { basename, bytes, gb, shortenPath, uptime } from "../lib/format";
import { useServe, useServeLog } from "../lib/queries";
import type { BadgeTone } from "../components/ui";
import type { ServeOptions, ServeState, ServeStatus } from "../lib/types";
import { toast } from "../stores/toasts";
import {
  Badge,
  Button,
  Card,
  CardBody,
  ConfirmDialog,
  CopyButton,
  Field,
  InlineAlert,
  Input,
  KeyValue,
  Select,
  Spinner,
  Switch,
  usePageMeta,
} from "../components/ui";

const STATE_META: Record<ServeState, { label: string; tone: BadgeTone }> = {
  stopped: { label: "已停止", tone: "neutral" },
  starting: { label: "启动中", tone: "info" },
  ready: { label: "就绪", tone: "success" },
  degraded: { label: "无响应", tone: "warn" },
  stopping: { label: "停止中", tone: "warn" },
  failed: { label: "启动失败", tone: "danger" },
};

/** Endpoints the engine exposes once ready (tela 0.5.x, measured). */
const ENDPOINTS: { method: string; path: string; description: string }[] = [
  { method: "GET", path: "/health", description: "就绪状态、显存、渲染/队列计数" },
  { method: "GET", path: "/v1/models", description: "模型列表与能力（video / image / audio）" },
  { method: "POST", path: "/v1/images/generations", description: "文生图（JSON）" },
  { method: "POST", path: "/v1/images/edits", description: "图生图 / 局部编辑（multipart）" },
  { method: "POST", path: "/v1/videos", description: "创建视频任务，返回任务 id" },
  { method: "GET", path: "/v1/videos/{id}", description: "轮询视频任务状态与结果" },
  { method: "POST", path: "/free", description: "回收显存（不停止进程）" },
];

interface FormState {
  checkpoint: string;
  usePreset: boolean;
  preset: string;
  port: number;
  crf: number;
  pixFmt: string;
  preload: boolean;
  quant: string;
  textEncoder: string;
  videoVae: string;
  videoVaeDecode: string;
  audioVae: string;
  loraPath: string;
  loraStrength: number;
  v100Template: string;
  lan: boolean;
  extraText: string;
}

function errorText(error: unknown): string {
  return error instanceof ApiError ? [error.message, error.detail].filter(Boolean).join("：") : String(error);
}

function initialForm(options: ServeOptions): FormState {
  return {
    checkpoint: options.defaults.checkpoint,
    usePreset: false,
    preset: options.presets[0]?.path ?? "",
    port: options.defaults.port,
    crf: options.defaults.crf,
    pixFmt: options.defaults.pixFmt,
    preload: options.defaults.preloadCodecs,
    quant: "",
    textEncoder: "",
    videoVae: "",
    videoVaeDecode: "",
    audioVae: "",
    loraPath: "",
    loraStrength: 1,
    v100Template: "",
    lan: false,
    extraText: "",
  };
}

/**
 * `#/serve` — the `tela serve` console.
 *
 * The engine process is owned by the backend (`app/serve.py`); this page only
 * starts/stops it, shows `/health`, frees VRAM and documents the endpoints.
 * Starting takes ~25 s because the engine loads weights before it reports
 * `ready`, so the page keeps polling while the state is transient and prints
 * the child's stdout tail instead of faking a progress bar.
 */
export function ServePage({ onNavigate }: { onNavigate: (hash: string) => void }) {
  usePageMeta("本地服务", "把 tela serve 暴露给 ComfyUI、脚本与 Agent");
  const queryClient = useQueryClient();
  const serveQuery = useServe();
  const serve = serveQuery.data?.serve;
  const options = serveQuery.data?.options;
  const running = Boolean(serve?.running);
  const logQuery = useServeLog(Boolean(running) || serve?.state === "failed");

  const [form, setForm] = useState<FormState | null>(null);
  const [lanConfirmOpen, setLanConfirmOpen] = useState(false);
  const [stopConfirmOpen, setStopConfirmOpen] = useState(false);
  const logRef = useRef<HTMLPreElement>(null);
  // The LAN opt-in is per start: after a run we drop it so the next start asks
  // for confirmation again instead of silently exposing the port.
  const resetLanAfterStart = () =>
    setForm((current) => (current ? { ...current, lan: false } : current));

  // Hydrate the form once from the server defaults. Later refetches must not
  // overwrite what the user is typing.
  useEffect(() => {
    if (form || !options) return;
    setForm(initialForm(options));
  }, [form, options]);

  const logLines = logQuery.data?.log.lines ?? [];
  useEffect(() => {
    const node = logRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [logLines.length]);

  const refreshServe = () => {
    void queryClient.invalidateQueries({ queryKey: ["serve"] });
    void queryClient.invalidateQueries({ queryKey: ["serve-log"] });
    void queryClient.invalidateQueries({ queryKey: ["validate"] });
  };

  const start = useMutation({
    mutationFn: async (payload: FormState) => {
      const servePatch: Record<string, unknown> = {};
      if (payload.lan) {
        // Persist the opt-in first: the backend refuses a LAN bind when the
        // setting is off, even if this request claims confirmation.
        servePatch.allowLan = true;
      }
      // The service port is shared with workbench hot start; persist it before
      // starting so both paths use the same port.
      if (Number.isInteger(payload.port) && payload.port >= 1 && payload.port <= 65535) {
        servePatch.port = payload.port;
      }
      if (Object.keys(servePatch).length > 0) {
        await api.saveSettings({ serve: servePatch });
      }
      return api.startServe({
        checkpoint: payload.usePreset ? "" : payload.checkpoint,
        preset: payload.usePreset ? payload.preset : "",
        port: payload.port,
        crf: payload.crf,
        pixFmt: payload.pixFmt,
        preloadCodecs: payload.preload,
        quant: payload.quant.trim(),
        textEncoder: payload.textEncoder,
        videoVae: payload.videoVae,
        videoVaeDecode: payload.videoVaeDecode,
        audioVae: payload.audioVae,
        loras: payload.loraPath
          ? [{ path: payload.loraPath, strength: Number(payload.loraStrength) }]
          : [],
        extraArgs: payload.extraText
          .split(/\r?\n/)
          .map((line) => line.trim())
          .filter(Boolean),
        lan: payload.lan,
        lanConfirmed: payload.lan,
      });
    },
    onSuccess: (data) => {
      queryClient.setQueryData<{ serve: ServeStatus; options: ServeOptions } | undefined>(
        ["serve"],
        (current) => (current ? { ...current, serve: data.serve } : current),
      );
      toast.info("正在启动 tela serve", "引擎要先加载权重，约 20–60 秒后 /health 才会 ready");
      resetLanAfterStart();
      refreshServe();
    },
    onError: (error) => toast.error("无法启动 tela serve", errorText(error)),
  });

  const stop = useMutation({
    mutationFn: () => api.stopServe(),
    onSuccess: (data) => {
      queryClient.setQueryData<{ serve: ServeStatus; options: ServeOptions } | undefined>(
        ["serve"],
        (current) => (current ? { ...current, serve: data.serve } : current),
      );
      setStopConfirmOpen(false);
      toast.success("tela serve 已停止", "端口与显存已释放");
      refreshServe();
    },
    onError: (error) => toast.error("停止失败", errorText(error)),
  });

  const free = useMutation({
    mutationFn: () => api.freeServe(),
    onSuccess: (data) => {
      const freed = data.free.freedMb;
      toast.success(
        "已请求释放显存",
        freed != null ? `回收约 ${gb(freed)}（引擎进程仍在）` : "引擎进程仍在，可继续调用 API",
      );
      refreshServe();
    },
    onError: (error) => toast.error("释放显存失败", errorText(error)),
  });

  const baseUrl = serve?.url || `http://127.0.0.1:${form?.port ?? 8765}`;
  const meta = STATE_META[serve?.state ?? "stopped"];

  const endpointRows = useMemo(
    () =>
      ENDPOINTS.map((endpoint) => {
        const url = `${baseUrl}${endpoint.path}`;
        const curl =
          endpoint.method === "GET"
            ? `curl "${url}"`
            : `curl -X ${endpoint.method} "${url}" -H "Content-Type: application/json" -d "{}"`;
        return { ...endpoint, url, curl };
      }),
    [baseUrl],
  );

  const update = (patch: Partial<FormState>) => setForm((current) => (current ? { ...current, ...patch } : current));

  return (
    <div className="page serve-page">
      <Card>
        <CardBody>
          <div className="workbench-head">
            <div>
              <h2>
                <Server size={18} /> 本地服务
                <Badge tone={meta.tone} dot>
                  {meta.label}
                </Badge>
              </h2>
              <p className="muted small">
                启动 <code className="mono">tela serve</code>，把 H3 的 HTTP API 暴露给 ComfyUI、脚本与 Agent。
                服务与本地渲染互斥，二者会争抢同一块显存。
              </p>
            </div>
            <div className="row gap-2">
              {serve?.ready && (
                <Button
                  variant="secondary"
                  icon={<Gauge size={15} />}
                  loading={free.isPending}
                  onClick={() => free.mutate()}
                >
                  释放显存
                </Button>
              )}
              {running ? (
                <Button
                  variant="danger"
                  icon={<Power size={15} />}
                  loading={stop.isPending}
                  onClick={() => setStopConfirmOpen(true)}
                >
                  停止服务
                </Button>
              ) : (
                <Button
                  variant="primary"
                  icon={<Play size={15} />}
                  loading={start.isPending}
                  disabled={!form || !options?.engine.exePath || options?.engineBusy}
                  onClick={() => form && start.mutate(form)}
                >
                  启动服务
                </Button>
              )}
              <Button
                variant="ghost"
                icon={<RefreshCw size={14} />}
                onClick={() => void serveQuery.refetch()}
              >
                刷新
              </Button>
            </div>
          </div>

          {serveQuery.isError && (
            <InlineAlert tone="danger" title="服务状态读取失败">
              {errorText(serveQuery.error)}
            </InlineAlert>
          )}
          {!options?.engine.exePath && (
            <InlineAlert tone="warn" title="尚未安装 tela 引擎">
              服务控制台需要一个可执行的 tela。请先到{" "}
              <button type="button" className="link-button" onClick={() => onNavigate("#/settings/engine")}>
                设置 → 引擎
              </button>{" "}
              安装或链接引擎。
            </InlineAlert>
          )}
          {options?.engine.supportsServe === false && (
            <InlineAlert tone="danger" title="当前引擎不支持 serve">
              引擎的 <code className="mono">--help</code> 没有列出 serve 子命令；升级引擎后再试。
            </InlineAlert>
          )}
          {options?.engineBusy && (
            <InlineAlert tone="warn" title="引擎正在更新">
              引擎安装 / 回滚期间不能启动服务；等引擎操作完成后再试。
            </InlineAlert>
          )}
          {options?.renderBusy && (
            <InlineAlert tone="warn" title="有渲染任务正在运行">
              serve 启动会被拒绝，避免两个进程同时占用显存。请等待任务结束或在队列中取消。
            </InlineAlert>
          )}
          {options?.queueBusy && !options.renderBusy && (
            <InlineAlert tone="warn" title="队列里还有任务">
              先清空队列再启动 serve；否则下一个排队任务会与 serve 争抢显存。
            </InlineAlert>
          )}

          {serve?.state === "failed" && serve.error && (
            <InlineAlert tone="danger" title={serve.error.message}>
              {serve.error.detail || "打开下方启动日志查看引擎输出。"}
            </InlineAlert>
          )}
          {serve?.state === "degraded" && (
            <InlineAlert tone="warn" title="服务进程还在，但 /health 连续无响应">
              可以先尝试「释放显存」，仍不恢复就停止后重启；日志里有引擎的原始输出。
            </InlineAlert>
          )}
        </CardBody>
      </Card>

      {serve && (running || serve.state === "failed") ? (
        <StatusPanel
          serve={serve}
          logLines={logLines}
          logPath={logQuery.data?.log.path || serve.logPath}
          logRef={logRef}
          onFree={() => free.mutate()}
          freeing={free.isPending}
          onStop={() => setStopConfirmOpen(true)}
          stopping={stop.isPending}
          onNavigate={onNavigate}
        />
      ) : (
        form &&
        options && (
          <StartPanel
            form={form}
            options={options}
            update={update}
            starting={start.isPending}
            onStart={() => start.mutate(form)}
            onLanToggle={(value) => {
              if (value) {
                setLanConfirmOpen(true);
              } else {
                update({ lan: false });
              }
            }}
          />
        )
      )}

      <Card>
        <CardBody>
          <div className="form-block">
            <div className="form-block-head">
              <h4>
                <Terminal size={15} /> API 端点
              </h4>
              <span className="muted small">基于 tela 0.5.x 实测</span>
            </div>
            <div className="serve-endpoints">
              {endpointRows.map((endpoint) => (
                <div key={`${endpoint.method} ${endpoint.path}`} className="serve-endpoint">
                  <Badge tone={endpoint.method === "GET" ? "info" : "accent"}>{endpoint.method}</Badge>
                  <code className="mono">{endpoint.path}</code>
                  <span className="muted small serve-endpoint-desc">{endpoint.description}</span>
                  <CopyButton value={endpoint.curl} label="复制 curl" />
                </div>
              ))}
            </div>
          </div>
        </CardBody>
      </Card>

      <Card>
        <CardBody>
          <div className="form-block">
            <div className="form-block-head">
              <h4>
                <Wifi size={15} /> 客户端接入
              </h4>
            </div>
            <div className="serve-clients">
              <div>
                <strong>ComfyUI / 自定义节点</strong>
                <p className="muted small">
                  在节点的服务地址里填 <code className="mono">{baseUrl}</code>，模型名用{" "}
                  <code className="mono">/v1/models</code> 返回的 <code className="mono">id</code>。
                </p>
              </div>
              <div>
                <strong>脚本 / Agent</strong>
                <p className="muted small">
                  Base URL 是 <code className="mono">{baseUrl}</code>；视频任务先 POST 到{" "}
                  <code className="mono">/v1/videos</code>，再轮询 <code className="mono">/v1/videos/{"{id}"}</code>。
                </p>
              </div>
              <div>
                <strong>局域网</strong>
                <p className="muted small">
                  {serve?.lan && serve.lanUrls.length > 0 ? (
                    <>
                      当前对所有网卡开放：{" "}
                      {serve.lanUrls.map((url) => (
                        <code key={url} className="mono">
                          {url}{" "}
                        </code>
                      ))}
                    </>
                  ) : (
                    "默认只监听 127.0.0.1。需要给别的设备用时，在启动表单里开启局域网访问并确认风险。"
                  )}
                </p>
              </div>
            </div>
            <InlineAlert tone="info" title="tela serve 没有鉴权">
              它只应出现在可信网络里。开放到局域网前请确认防火墙与访问范围；不要直接映射到公网。
            </InlineAlert>
          </div>
        </CardBody>
      </Card>

      <ConfirmDialog
        open={lanConfirmOpen}
        onOpenChange={setLanConfirmOpen}
        title="允许局域网访问 tela serve？"
        description={
          <span>
            serve 没有认证。开启后，同一局域网内的任何设备都能调用生成接口、占用显存并读取模型输出。
            仅在可信网络中短时开启，用完请停止服务。
          </span>
        }
        confirmLabel="我了解风险，开启"
        tone="danger"
        onConfirm={() => {
          update({ lan: true });
          setLanConfirmOpen(false);
          toast.warn("已开启局域网访问", "启动后请只在内网使用");
        }}
      />

      <ConfirmDialog
        open={stopConfirmOpen}
        onOpenChange={setStopConfirmOpen}
        title="停止 tela serve？"
        description="会先尝试释放显存，再终止引擎进程；正在执行的 API 请求会中断。"
        confirmLabel="停止服务"
        tone="danger"
        loading={stop.isPending}
        onConfirm={() => stop.mutate()}
      />
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* start form                                                          */
/* ------------------------------------------------------------------ */
function StartPanel({
  form,
  options,
  update,
  starting,
  onStart,
  onLanToggle,
}: {
  form: FormState;
  options: ServeOptions;
  update: (patch: Partial<FormState>) => void;
  starting: boolean;
  onStart: () => void;
  onLanToggle: (value: boolean) => void;
}) {
  const queryClient = useQueryClient();

  const persistPort = () => {
    const port = Number(form.port);
    if (!Number.isInteger(port) || port < 1 || port > 65535) return;
    if (port === options.defaults.port) return;
    void api
      .saveSettings({ serve: { port } })
      .then(() => {
        void queryClient.invalidateQueries({ queryKey: ["serve"] });
        void queryClient.invalidateQueries({ queryKey: ["settings"] });
        toast.success("服务端口已保存", `工作台热启动也会使用端口 ${port}`);
      })
      .catch((error) =>
        toast.error("端口保存失败", error instanceof ApiError ? error.message : String(error)),
      );
  };

  // Keep the comma-separated quant list aligned with the selected decoder so a
  // manual fp16 SolVAE pick sets vae-video-dec=fp16 (and switching back clears
  // only that entry, preserving dit/text settings).
  const chooseVideoVaeDecode = (value: string) => {
    const entry = (options.vaes || []).find((item) => item.path === value);
    const precision = (entry?.precision || "").toLowerCase();
    const quantValue =
      precision === "fp16" ? "fp16" : precision === "int8" ? "int8" : precision === "int4" ? "int4" : "";
    const parts = form.quant
      .split(",")
      .map((part) => part.trim())
      .filter(Boolean)
      .filter((part) => !part.toLowerCase().startsWith("vae-video-dec="));
    if (value && quantValue) parts.push(`vae-video-dec=${quantValue}`);
    update({ videoVaeDecode: value, quant: parts.join(",") });
  };

  return (
    <Card>
      <CardBody>
        <div className="form-block">
          <div className="form-block-head">
            <h4>启动参数</h4>
            <span className="muted small">参数会原样交给引擎，命令可在启动后查看</span>
          </div>

          <Field
            label="V100 启动模板"
            hint="只填充下方表单，不自动启动服务；默认关闭本地服务。"
          >
            <Select
              value={form.v100Template}
              onChange={(event) => {
                const id = event.target.value;
                const tpl = options.v100Templates?.[id];
                update({
                  v100Template: id,
                  ...(tpl
                    ? {
                        usePreset: false,
                        checkpoint: tpl.checkpoint,
                        quant: tpl.quant,
                        textEncoder: tpl.textEncoder || "",
                        videoVae: tpl.videoVae || "",
                        videoVaeDecode: tpl.videoVaeDecode || "",
                        audioVae: tpl.audioVae || "",
                        loraPath: tpl.loraPath,
                        loraStrength: tpl.loraStrength,
                        extraText: (tpl.extraArgs || []).join("\n"),
                      }
                    : {}),
                });
              }}
            >
              <option value="">（不启用 / 官方默认）</option>
              <option value="v100-h3-fp8-turbo-4step">V100 · FP8 · turbo 4步</option>
              <option value="v100-h3-int8-turbo-4step">V100 · INT8 · turbo 4步</option>
              <option value="v100-h3-int8-native-turbo-4step">V100 · INT8 原生 · turbo 4步</option>
            </Select>
          </Field>

          <div className="form-grid-2">
            <Field
              label="模型（checkpoint）"
              hint={
                form.usePreset
                  ? "已改用 preset，checkpoint 不参与启动。"
                  : options.checkpoints.length === 0
                    ? "模型根里没有可加载的 DiT；可改用 preset。"
                    : "只列出引擎能识别的 DiT；绝对路径会直接传给 --checkpoint。"
              }
            >
              <Select
                value={form.checkpoint}
                disabled={form.usePreset}
                onChange={(event) => update({ checkpoint: event.target.value })}
              >
                <option value="">（不指定，使用引擎默认）</option>
                {options.checkpoints.map((item) => (
                  <option key={item.path} value={item.path}>
                    {item.name}
                    {item.layout === "unpruned" ? " · 未剪枝" : ""}
                    {item.quant ? ` · ${item.quant}` : ""} · {bytes(item.sizeBytes)}
                  </option>
                ))}
              </Select>
            </Field>

            <Field label="端口" hint={`默认 ${options.defaults.port}；工作台热启动共用此端口，修改后失焦即保存；被占用时改用其它端口。`}>
              <Input
                type="number"
                min={1}
                max={65535}
                value={form.port}
                onChange={(event) => update({ port: Number(event.target.value) || 0 })}
                onBlur={persistPort}
              />
            </Field>
          </div>

          <Switch
            checked={form.usePreset}
            onCheckedChange={(value) => update({ usePreset: value })}
            label="使用引擎 preset 代替 checkpoint"
            description="preset 是引擎目录 presets/*.txt 里的参数集合；与 checkpoint 互斥。"
          />
          {form.usePreset && (
            <Field label="preset" hint={options.presets.length ? "读取自引擎的 presets 目录。" : "引擎目录下没有 preset。"}>
              <Select
                value={form.preset}
                onChange={(event) => update({ preset: event.target.value })}
              >
                <option value="">（选择一个 preset）</option>
                {options.presets.map((item) => (
                  <option key={item.path} value={item.path}>
                    {item.name}
                  </option>
                ))}
              </Select>
            </Field>
          )}

          <div className="form-grid-2">
            <Field label="CRF" hint="0–51；默认 16，数值越大文件越小、画质越低。">
              <Input
                type="number"
                min={0}
                max={51}
                value={form.crf}
                onChange={(event) => update({ crf: Number(event.target.value) || 0 })}
              />
            </Field>
            <Field label="像素格式">
              <Select value={form.pixFmt} onChange={(event) => update({ pixFmt: event.target.value })}>
                <option value="yuv420p">yuv420p（兼容性最好）</option>
                <option value="yuv444p">yuv444p</option>
              </Select>
            </Field>
          </div>

          <div className="form-grid-2">
            <Field label="text encoder（可选）" hint="V100 专版显式传给 --text-encoder。">
              <Select value={form.textEncoder} onChange={(event) => update({ textEncoder: event.target.value })}>
                <option value="">（不指定）</option>
                {(options.textEncoders || []).map((item) => (
                  <option key={item.path} value={item.path}>{item.name}</option>
                ))}
              </Select>
            </Field>
            <Field label="video VAE 编码（可选）" hint="V100 专版显式传给 --video-vae。">
              <Select value={form.videoVae} onChange={(event) => update({ videoVae: event.target.value })}>
                <option value="">（不指定）</option>
                {(options.vaes || []).map((item) => (
                  <option key={item.path} value={item.path}>{item.name}</option>
                ))}
              </Select>
            </Field>
            <Field label="video VAE 解码（可选）" hint="V100 专版显式传给 --video-vae-decode；选择 fp16 模型会自动同步量化中的 vae-video-dec=fp16。">
              <Select value={form.videoVaeDecode} onChange={(event) => chooseVideoVaeDecode(event.target.value)}>
                <option value="">（不指定）</option>
                {(options.vaes || []).map((item) => (
                  <option key={item.path} value={item.path}>{item.name}</option>
                ))}
              </Select>
            </Field>
            <Field label="audio VAE（可选）" hint="V100 专版显式传给 --audio-vae。">
              <Select value={form.audioVae} onChange={(event) => update({ audioVae: event.target.value })}>
                <option value="">（不指定）</option>
                {(options.vaes || []).map((item) => (
                  <option key={item.path} value={item.path}>{item.name}</option>
                ))}
              </Select>
            </Field>
          </div>

          <div className="form-grid-2">
            <Field label="量化（可选）" hint="多组用逗号分隔，例如 dit=bf16,vae-video-dec=fp16；留空使用 checkpoint 自带精度。">
              <Input
                value={form.quant}
                placeholder="dit=bf16,vae-video-dec=fp16"
                onChange={(event) => update({ quant: event.target.value })}
              />
            </Field>
            <Field label="LoRA（可选）" hint={options.loras.length ? "来自模型根的 loras/ 目录。" : "模型根里没有 LoRA。"}>
              <div className="row gap-2">
                <Select
                  value={form.loraPath}
                  onChange={(event) => update({ loraPath: event.target.value })}
                >
                  <option value="">（不使用 LoRA）</option>
                  {options.loras.map((item) => (
                    <option key={item.path} value={item.path}>
                      {item.name}
                    </option>
                  ))}
                </Select>
                <Input
                  type="number"
                  step="0.05"
                  min={0}
                  max={2}
                  className="serve-strength"
                  aria-label="LoRA 强度"
                  value={form.loraStrength}
                  disabled={!form.loraPath}
                  onChange={(event) => update({ loraStrength: Number(event.target.value) })}
                />
              </div>
            </Field>
          </div>

          <Switch
            checked={form.preload}
            onCheckedChange={(value) => update({ preload: value })}
            label="预加载编解码器（--preload-codecs on）"
            description="启动时加载视频编解码器，首次请求更快；会多占一点内存。"
          />
          <Switch
            checked={form.lan}
            onCheckedChange={onLanToggle}
            label="局域网访问（--listen 0.0.0.0）"
            description="默认只监听 127.0.0.1；开启前会二次确认安全风险。"
          />

          <Field
            label="高级参数（每行一个 token）"
            hint="例如 --vram-budget / 8gb 要写成两行。--models / --checkpoint / --listen 等由本页管理的参数会被拒绝。"
          >
            <textarea
              className="input serve-extra"
              rows={3}
              value={form.extraText}
              placeholder={"--vram-budget\n8gb"}
              onChange={(event) => update({ extraText: event.target.value })}
            />
          </Field>

          <div className="row gap-2 serve-start-row">
            <Button variant="primary" icon={<Play size={15} />} loading={starting} onClick={onStart}>
              启动 tela serve
            </Button>
            <span className="muted small">
              启动后要等引擎加载权重；页面会自动轮询 /health 并显示日志。
            </span>
          </div>
        </div>
      </CardBody>
    </Card>
  );
}

/* ------------------------------------------------------------------ */
/* status + log                                                        */
/* ------------------------------------------------------------------ */
function StatusPanel({
  serve,
  logLines,
  logPath,
  logRef,
  onFree,
  freeing,
  onStop,
  stopping,
  onNavigate,
}: {
  serve: ServeStatus;
  logLines: string[];
  logPath: string;
  logRef: RefObject<HTMLPreElement>;
  onFree: () => void;
  freeing: boolean;
  onStop: () => void;
  stopping: boolean;
  onNavigate: (hash: string) => void;
}) {
  const meta = STATE_META[serve.state];
  const health = serve.health;
  const vram = serve.vram;
  return (
    <>
      <Card>
        <CardBody>
          <div className="form-block">
            <div className="form-block-head">
              <h4>
                <Activity size={15} /> 运行状态
              </h4>
              <Badge tone={meta.tone} dot>
                {meta.label}
              </Badge>
            </div>

            {serve.owner === "workbench" && (
              <InlineAlert tone="info" title="由工作台常驻开关启动">
                这是同一个 tela serve 实例，工作台正在复用它出片，也可被外部 API 调用。若要改用下方参数启动，请先关闭工作台常驻或停止此服务。
              </InlineAlert>
            )}

            <div className="stat-tiles">
              <div className="stat-tile">
                <span className="stat-label">PID</span>
                <span className="stat-value mono">{serve.pid ?? "—"}</span>
                <span className="stat-hint">{serve.host}:{serve.port}</span>
              </div>
              <div className="stat-tile">
                <span className="stat-label">运行时长</span>
                <span className="stat-value">{serve.uptimeS ? uptime(serve.uptimeS) : "—"}</span>
                <span className="stat-hint">{serve.startedAt || "尚未启动"}</span>
              </div>
              <div className="stat-tile">
                <span className="stat-label">显存</span>
                <span className="stat-value">
                  {vram.freeMb != null ? gb(vram.freeMb) : "—"}
                  <span className="muted small"> / {vram.totalMb != null ? gb(vram.totalMb) : "—"}</span>
                </span>
                <span className="stat-hint">已用 {vram.usedMb != null ? gb(vram.usedMb) : "—"}</span>
              </div>
              <div className="stat-tile">
                <span className="stat-label">队列 / 渲染</span>
                <span className="stat-value">
                  {health?.jobs_queued ?? 0} / {health?.jobs_in_progress ?? 0}
                </span>
                <span className="stat-hint">{health?.status || (serve.ready ? "ok" : "等待就绪")}</span>
              </div>
            </div>

            <div className="serve-facts">
              <KeyValue label="地址">
                <span className="row gap-1">
                  <code className="mono">{serve.url || "—"}</code>
                  {serve.url && <CopyButton value={serve.url} label="复制" />}
                </span>
              </KeyValue>
              <KeyValue label="模型">
                {serve.checkpoint ? basename(serve.checkpoint) : serve.preset ? `preset: ${basename(serve.preset)}` : "引擎默认"}
              </KeyValue>
              <KeyValue label="引擎">
                {serve.engineVersion ? `tela ${serve.engineVersion}` : "—"}
                {health?.abi_version ? ` · abi ${health.abi_version}` : ""}
              </KeyValue>
              <KeyValue label="GPU">{String(health?.gpu ?? "—")}</KeyValue>
              <KeyValue label="日志">
                <span className="row gap-1">
                  <span className="mono small">{logPath ? shortenPath(logPath, 64) : "—"}</span>
                  {logPath && (
                    <Button variant="ghost" size="sm" onClick={() => void api.reveal(logPath).catch(() => undefined)}>
                      定位
                    </Button>
                  )}
                </span>
              </KeyValue>
            </div>

            {serve.error && (
              <InlineAlert tone="danger" title={serve.error.message}>
                {serve.error.detail || serve.error.code}
              </InlineAlert>
            )}

            {serve.state === "starting" && (
              <p className="muted row gap-1">
                <Spinner size={14} /> 权重加载中，通常 20–60 秒；下方日志会持续刷新。
              </p>
            )}

            <div className="row gap-2">
              <Button
                variant="secondary"
                icon={<Gauge size={15} />}
                loading={freeing}
                disabled={!serve.ready}
                onClick={onFree}
              >
                释放显存（不停止）
              </Button>
              <Button variant="danger" icon={<Power size={15} />} loading={stopping} onClick={onStop}>
                停止服务
              </Button>
              <Button variant="ghost" icon={<ArrowUpRight size={14} />} onClick={() => onNavigate("#/generate")}>
                去工作台
              </Button>
            </div>

            {health && (
              <details className="serve-health">
                <summary className="muted small">查看 /health 原始字段</summary>
                <pre className="log-view">{JSON.stringify(health, null, 2)}</pre>
              </details>
            )}
          </div>
        </CardBody>
      </Card>

      <Card>
        <CardBody>
          <div className="form-block">
            <div className="form-block-head">
              <h4>
                <Terminal size={15} /> 启动与服务日志
              </h4>
              <span className="muted small">stdout + stderr，最近 400 行</span>
            </div>
            <pre className="log-view serve-log" ref={logRef}>
              {logLines.length > 0 ? logLines.join("\n") : "（暂无日志）"}
            </pre>
          </div>
        </CardBody>
      </Card>
    </>
  );
}
