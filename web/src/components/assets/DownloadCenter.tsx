import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  ChevronDown,
  ChevronRight,
  CircleStop,
  CloudDownload,
  ExternalLink,
  FolderOpen,
  HardDriveDownload,
  Lightbulb,
  Package,
  Pause,
  Play,
  RefreshCw,
  XCircle,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../../lib/api";
import { bytes as fmtBytes, pct as fmtPct } from "../../lib/format";
import { useDownloads } from "../../lib/queries";
import type { DownloadModel, DownloadsState } from "../../lib/types";
import { toast } from "../../stores/toasts";
import { Badge, Button, Card, CardBody, CardFooter, CardHeader, InlineAlert, Progress, Select, Spinner } from "../ui";

const ROLE_ORDER = ["diffusion", "text_encoder", "vae", "lora", "refmod"];
const ROLE_LABELS: Record<string, string> = {
  diffusion: "DiT / Checkpoint",
  text_encoder: "文本编码器",
  vae: "VAE",
  lora: "LoRA",
  refmod: "RefMod",
};

const MIRRORS = [
  { value: "huggingface", label: "Hugging Face（官方）" },
  { value: "https://hf-mirror.com", label: "hf-mirror.com（国内镜像）" },
];

const ACTIVE = new Set(["queued", "running", "paused", "failed", "cancelled"]);

function errorText(error: unknown): string {
  return error instanceof ApiError ? error.message : String(error);
}

function stateBadge(model: DownloadModel) {
  switch (model.state) {
    case "complete":
      return <Badge tone="success">已就绪</Badge>;
    case "running":
      return <Badge tone="info">下载中</Badge>;
    case "queued":
      return <Badge tone="neutral">排队中</Badge>;
    case "paused":
      return <Badge tone="warn">已暂停</Badge>;
    case "failed":
      return <Badge tone="danger">失败</Badge>;
    case "cancelled":
      return <Badge tone="neutral">已取消</Badge>;
    case "partial":
      return <Badge tone="warn">未完成</Badge>;
    default:
      return <Badge tone="neutral">缺少</Badge>;
  }
}

export function DownloadCenter({
  onNavigate,
  focus,
}: {
  onNavigate: (hash: string) => void;
  /** Manifest ids the current spec still needs; rendered as a needs-download hint. */
  focus?: string[];
}) {
  const queryClient = useQueryClient();
  const downloadsQuery = useDownloads();
  const state = downloadsQuery.data?.downloads;
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [showOptional, setShowOptional] = useState(false);

  // Keep the selection honest when the list changes (a model can disappear from
  // the manifest after an app update): never ask to download an id we no longer
  // see, and never silently select something the user did not pick.
  const ids = useMemo(() => new Set((state?.models ?? []).map((model) => model.id)), [state]);

  useEffect(() => {
    setSelected((current) => {
      const next = new Set([...current].filter((id) => ids.has(id)));
      return next.size === current.size ? current : next;
    });
  }, [ids]);

  const applyState = (next: DownloadsState | undefined) => {
    if (next) queryClient.setQueryData(["downloads"], { downloads: next });
    // A finished file must show up in the asset page / workbench dropdowns.
    void queryClient.invalidateQueries({ queryKey: ["models"] });
    void queryClient.invalidateQueries({ queryKey: ["validate"] });
    void queryClient.invalidateQueries({ queryKey: ["bootstrap"] });
  };

  const start = useMutation({
    mutationFn: (payload: { modelIds?: string[]; pack?: string }) => api.startDownloads(payload),
    onSuccess: (result) => {
      applyState(result.downloads);
      toast.success("已加入下载队列", `并发 ${result.downloads.concurrency} 个文件`);
    },
    onError: (error) => toast.error("无法开始下载", errorText(error)),
  });

  const pause = useMutation({
    mutationFn: (id: string) => api.pauseDownload(id),
    onSuccess: (result) => applyState(result.downloads),
    onError: (error) => toast.error("无法暂停", errorText(error)),
  });

  const cancel = useMutation({
    mutationFn: (id: string) => api.cancelDownload(id),
    onSuccess: (result) => applyState(result.downloads),
    onError: (error) => toast.error("无法取消", errorText(error)),
  });

  const cancelAll = useMutation({
    mutationFn: () => api.cancelAllDownloads(),
    onSuccess: (result) => {
      applyState(result.downloads);
      toast.warn("已取消全部下载");
    },
    onError: (error) => toast.error("无法取消", errorText(error)),
  });

  const rescan = useMutation({
    mutationFn: () => api.modelsScan(),
    onSuccess: () => {
      void downloadsQuery.refetch();
      void queryClient.invalidateQueries({ queryKey: ["models"] });
      toast.success("已重新扫描模型根");
    },
    onError: (error) => toast.error("扫描失败", errorText(error)),
  });

  const mirror = useMutation({
    mutationFn: (value: string) => api.saveSettings({ download: { mirror: value } }),
    onSuccess: () => {
      void downloadsQuery.refetch();
      void queryClient.invalidateQueries({ queryKey: ["settings"] });
      void queryClient.invalidateQueries({ queryKey: ["bootstrap"] });
      toast.success("下载镜像已更新", "已开始的下载会在下次暂停/恢复时使用新地址");
    },
    onError: (error) => toast.error("保存镜像失败", errorText(error)),
  });

  const toggle = (set: Set<string>, id: string) => {
    const next = new Set(set);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    return next;
  };

  if (downloadsQuery.isLoading) {
    return (
      <div className="assets-loading">
        <Spinner size={16} /> 正在读取模型清单…
      </div>
    );
  }
  if (!state) {
    return (
      <InlineAlert tone="danger" title="无法读取下载中心">
        {errorText(downloadsQuery.error ?? "模型清单不可用")}
      </InlineAlert>
    );
  }

  const models = state.models;
  const visible = models.filter((model) => showOptional || !model.optional);
  const busy = state.active.length > 0;
  const missingVisible = visible.filter((model) => model.state !== "complete");
  const allVisibleSelected = missingVisible.length > 0 && missingVisible.every((model) => selected.has(model.id));
  const focused = new Set(focus ?? []);

  const groups = new Map<string, DownloadModel[]>();
  for (const role of [...ROLE_ORDER, ...Object.keys(ROLE_LABELS).filter((key) => !ROLE_ORDER.includes(key))]) {
    const items = visible.filter((model) => model.role === role);
    if (items.length) groups.set(role, items);
  }

  return (
    <div className="download-center">
      <Card>
        <CardHeader
          title="推荐方案"
          subtitle={
            state.recommended.vramTotalMb
              ? `按本机显存 ${(state.recommended.vramTotalMb / 1024).toFixed(0)} GB${state.recommended.arch ? ` · ${state.recommended.arch}` : ""} 推荐`
              : "未读到显存信息，按最保守的极简包推荐"
          }
          icon={<Package size={18} />}
          actions={
            busy ? (
              <Button
                variant="ghost"
                size="sm"
                icon={<CircleStop size={14} />}
                onClick={() => cancelAll.mutate()}
                loading={cancelAll.isPending}
              >
                全部取消
              </Button>
            ) : undefined
          }
        />
        <CardBody>
          <div className="pack-list">
            {state.packs.map((pack) => {
              const recommended = pack.id === state.recommended.packId;
              return (
                <div key={pack.id} className={`pack-item${recommended ? " is-recommended" : ""}`}>
                  <div className="pack-head">
                    <div>
                      <div className="row gap-2 wrap">
                        <strong>{pack.label}</strong>
                        {recommended && <Badge tone="accent">推荐</Badge>}
                        {pack.complete && <Badge tone="success">已齐备</Badge>}
                        {pack.requiresArch.length > 0 && (
                          <Badge tone="neutral">{pack.requiresArch.join(" / ")}</Badge>
                        )}
                      </div>
                      <p className="muted small">{pack.summary}</p>
                    </div>
                    <div className="pack-actions">
                      <span className="muted small">
                        {pack.complete
                          ? `共 ${fmtBytes(pack.totalBytes)}`
                          : `还需 ${fmtBytes(pack.missingBytes)}`}
                      </span>
                      <Button
                        variant={recommended ? "primary" : "secondary"}
                        size="sm"
                        icon={<CloudDownload size={14} />}
                        onClick={() => start.mutate({ pack: pack.id })}
                        loading={start.isPending}
                        disabled={pack.complete || busy}
                      >
                        {pack.complete ? "无需下载" : `下载 ${pack.missingCount} 个文件`}
                      </Button>
                    </div>
                  </div>
                  <div className="pack-members small muted">
                    {pack.modelIds
                      .map((id) => models.find((model) => model.id === id))
                      .filter((model): model is DownloadModel => Boolean(model))
                      .map((model) => (
                        <span key={model.id} className="pack-member">
                          {model.label}
                          {model.state === "complete" && " ✓"}
                        </span>
                      ))}
                  </div>
                </div>
              );
            })}
          </div>
        </CardBody>
        <CardFooter>
          <span className="muted small">
            文件下载到 <span className="mono">{state.root}</span> 的角色子目录；未完成的
            <span className="mono"> .part </span>放在数据目录，不会出现在模型下拉里。
          </span>
        </CardFooter>
      </Card>

      {state.manifest.error && (
        <InlineAlert tone="danger" title="模型清单不可用">
          {state.manifest.error.message}
          {state.manifest.error.detail && <span className="mono small"> · {state.manifest.error.detail}</span>}
        </InlineAlert>
      )}

      {focused.size > 0 && (
        <InlineAlert
          tone="warn"
          title="当前配置还缺模型"
          actions={
            <Button
              size="sm"
              variant="primary"
              icon={<CloudDownload size={14} />}
              disabled={busy}
              loading={start.isPending}
              onClick={() => start.mutate({ modelIds: [...focused] })}
            >
              下载缺少的 {focused.size} 个文件
            </Button>
          }
        >
          {models
            .filter((model) => focused.has(model.id))
            .map((model) => model.label)
            .join("、")}
        </InlineAlert>
      )}

      <Card>
        <CardHeader
          title="模型清单"
          subtitle={`${models.length} 个文件 · 并发 ${state.concurrency} · 源 ${state.endpoint}`}
          icon={<HardDriveDownload size={18} />}
          actions={
            <div className="row gap-2 wrap">
              <label className="row gap-1 small muted">
                <input
                  type="checkbox"
                  checked={showOptional}
                  onChange={(event) => setShowOptional(event.target.checked)}
                />
                显示可选模型
              </label>
              <Button
                variant="secondary"
                size="sm"
                icon={<CloudDownload size={14} />}
                disabled={selected.size === 0 || busy}
                onClick={() => start.mutate({ modelIds: [...selected] })}
                loading={start.isPending}
              >
                下载选中（{selected.size}）
              </Button>
              <Button
                variant="ghost"
                size="sm"
                icon={rescan.isPending ? <Spinner size={14} /> : <RefreshCw size={14} />}
                onClick={() => rescan.mutate()}
                loading={rescan.isPending}
              >
                重新扫描
              </Button>
            </div>
          }
        />
        <CardBody>
          {visible.length === 0 ? (
            <p className="muted small">清单里没有可下载的模型。</p>
          ) : (
            <div className="download-table">
              <div className="download-row download-row-head">
                <label className="download-check">
                  <input
                    type="checkbox"
                    aria-label="选择全部未就绪模型"
                    checked={allVisibleSelected}
                    onChange={() => setSelected(allVisibleSelected ? new Set() : new Set(missingVisible.map((m) => m.id)))}
                  />
                </label>
                <span>模型</span>
                <span>状态</span>
                <span>体积</span>
                <span>来源</span>
                <span />
              </div>
              {[...groups.entries()].map(([role, items]) => (
                <div key={role} className="download-group">
                  <div className="download-role">{ROLE_LABELS[role] ?? role}</div>
                  {items.map((model) => {
                    const isActive = ACTIVE.has(model.state);
                    const showProgress = model.state === "running" || model.state === "queued" || model.state === "paused";
                    return (
                      <div key={model.id} className={`download-row${isActive ? " is-active" : ""}`}>
                        <label className="download-check">
                          <input
                            type="checkbox"
                            aria-label={`选择 ${model.label}`}
                            disabled={model.state === "complete"}
                            checked={selected.has(model.id)}
                            onChange={() => setSelected((current) => toggle(current, model.id))}
                          />
                        </label>
                        <div className="download-name">
                          <div className="row gap-1 wrap">
                            <span>{model.label}</span>
                            {model.optional && <Badge tone="neutral">可选</Badge>}
                            {model.quantHint?.dit && <Badge tone="accent">{model.quantHint.dit}</Badge>}
                          </div>
                          <div className="muted small mono truncate" title={model.file}>
                            {model.repo} · {model.fileName}
                          </div>
                          {showProgress && (
                            <div className="download-progress">
                              <Progress
                                value={model.pct}
                                indeterminate={model.state === "queued"}
                                tone={model.state === "paused" ? "accent" : "accent"}
                              />
                              <span className="muted small">
                                {model.message}
                                {model.state === "running" && model.totalBytes > 0 && (
                                  <>
                                    {" · "}
                                    {fmtPct(model.pct)}
                                    {model.speedBps > 0 && ` · ${fmtBytes(model.speedBps)}/s`}
                                  </>
                                )}
                              </span>
                            </div>
                          )}
                          {(model.state === "failed" || model.state === "cancelled") && model.message && (
                            <div className="small download-error" role="status">
                              {model.message}
                              {model.error?.detail && (
                                <span className="muted mono small" title={model.error.detail}>
                                  {" "}
                                  · {model.error.detail.slice(0, 140)}
                                </span>
                              )}
                            </div>
                          )}
                          {expanded.has(model.id) && (
                            <dl className="download-meta small">
                              <dt>目标路径</dt>
                              <dd className="mono">{model.path}</dd>
                              <dt>revision</dt>
                              <dd className="mono">{model.revision}</dd>
                              <dt>许可</dt>
                              <dd>
                                {model.homepage ? (
                                  <a
                                    href={model.homepage}
                                    onClick={(event) => {
                                      event.preventDefault();
                                      void api.openExternal(model.homepage).catch(() => undefined);
                                    }}
                                  >
                                    {model.license || "仓库页面"} <ExternalLink size={11} />
                                  </a>
                                ) : (
                                  model.license || "—"
                                )}
                              </dd>
                              <dt>校验</dt>
                              <dd>
                                {model.verified === "sha256"
                                  ? "SHA256 已通过"
                                  : model.verified === "md5"
                                    ? "MD5（ETag）已通过"
                                    : model.verified === "size"
                                      ? "仅校验大小（清单未收录 SHA256）"
                                      : model.hasSha256
                                        ? "清单含 SHA256，完成后校验"
                                        : "清单未收录 SHA256，完成时校验大小"}
                              </dd>
                            </dl>
                          )}
                        </div>
                        <span>{stateBadge(model)}</span>
                        <span className="muted small">
                          {model.state === "complete" || model.state === "missing"
                            ? fmtBytes(model.sizeBytes)
                            : `${fmtBytes(model.bytesDone)} / ${fmtBytes(model.totalBytes)}`}
                        </span>
                        <span className="muted small">{model.target}</span>
                        <span className="row gap-1 download-actions">
                          {(model.state === "missing" ||
                            model.state === "partial" ||
                            model.state === "failed" ||
                            model.state === "cancelled" ||
                            model.state === "paused") && (
                            <Button
                              variant="secondary"
                              size="sm"
                              icon={<Play size={12} />}
                              onClick={() => start.mutate({ modelIds: [model.id] })}
                              disabled={busy}
                            >
                              {model.state === "paused" ? "继续" : model.state === "failed" ? "重试" : "下载"}
                            </Button>
                          )}
                          {model.state === "running" && (
                            <Button
                              variant="ghost"
                              size="sm"
                              icon={<Pause size={12} />}
                              onClick={() => pause.mutate(model.id)}
                              loading={pause.isPending}
                            >
                              暂停
                            </Button>
                          )}
                          {(model.state === "running" || model.state === "queued") && (
                            <Button
                              variant="ghost"
                              size="sm"
                              icon={<XCircle size={12} />}
                              onClick={() => cancel.mutate(model.id)}
                              loading={cancel.isPending}
                            >
                              取消
                            </Button>
                          )}
                          {model.state === "complete" && (
                            <Button
                              variant="ghost"
                              size="sm"
                              icon={<FolderOpen size={12} />}
                              onClick={() => {
                                void api.reveal(model.path).catch((error) => toast.error("无法定位文件", errorText(error)));
                              }}
                            >
                              定位
                            </Button>
                          )}
                          <Button
                            variant="ghost"
                            size="sm"
                            aria-label={expanded.has(model.id) ? "收起详情" : "展开详情"}
                            onClick={() => setExpanded((current) => toggle(current, model.id))}
                            icon={expanded.has(model.id) ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                          />
                        </span>
                      </div>
                    );
                  })}
                </div>
              ))}
            </div>
          )}
        </CardBody>
        <CardFooter>
          <div className="row gap-2 wrap download-footer">
            <label htmlFor="download-mirror" className="muted small">
              下载镜像
            </label>
            <Select
              id="download-mirror"
              value={state.endpoint === "https://huggingface.co" ? "huggingface" : state.endpoint}
              onChange={(event) => mirror.mutate(event.target.value)}
              disabled={mirror.isPending}
            >
              {MIRRORS.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </Select>
            <span className="spacer" />
            <Button variant="ghost" size="sm" icon={<Lightbulb size={13} />} onClick={() => onNavigate("#/settings/paths")}>
              路径与代理设置
            </Button>
          </div>
        </CardFooter>
      </Card>
    </div>
  );
}
