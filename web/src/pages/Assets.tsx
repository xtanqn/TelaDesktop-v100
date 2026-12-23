import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Boxes, CloudDownload, FolderOpen, FolderSearch, RefreshCw, TriangleAlert } from "lucide-react";
import { useMemo, useState } from "react";
import { api, ApiError } from "../lib/api";
import type { Bootstrap, ModelEntry } from "../lib/types";
import { settingsHash } from "../lib/router";
import { toast } from "../stores/toasts";
import { bytes, dateTime } from "../lib/format";
import { DEFAULT_MODE } from "../lib/spec";
import { DownloadCenter } from "../components/assets/DownloadCenter";
import { CachePanel, ModelActions, ModelImport } from "../components/assets/ModelFiles";
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardFooter,
  CardHeader,
  EmptyState,
  InlineAlert,
  Spinner,
  usePageMeta,
} from "../components/ui";

const ROLE_ORDER = ["diffusion", "text_encoder", "vae", "lora", "refmod"];
const CRITICAL_ROLES = ["diffusion", "vae"];
// What a first render needs; the manifest plan for it drives the download hint.
const defaultSpecSnapshot = { mode: DEFAULT_MODE };

export function AssetsPage({
  bootstrap,
  onNavigate,
  initialDownloads = false,
}: {
  bootstrap: Bootstrap;
  onNavigate: (hash: string) => void;
  /** `#/assets/downloads` opens with the download centre expanded. */
  initialDownloads?: boolean;
}) {
  usePageMeta("模型资产", "扫描模型根，按角色查看文件，或下载缺失的模型");
  const queryClient = useQueryClient();
  const [showDownloads, setShowDownloads] = useState(initialDownloads);

  const modelsQuery = useQuery({ queryKey: ["models"], queryFn: api.models, staleTime: 10_000 });
  const catalog = modelsQuery.data?.models;

  // The backend's manifest plan for the default spec tells the download centre
  // what a first render needs. It is only consulted when the catalog is empty,
  // so the table itself stays catalog-driven and never invents rows.
  const planQuery = useQuery({
    queryKey: ["assets-plan"],
    queryFn: () => api.validate(defaultSpecSnapshot as never),
    staleTime: 30_000,
    retry: 0,
    enabled: !catalog || catalog.count === 0,
  });
  const missingPlan = planQuery.data?.downloads?.missingRequired ?? [];

  const rescan = useMutation({
    mutationFn: () => api.modelsScan(),
    onSuccess: (result) => {
      queryClient.setQueryData(["models"], { models: result.models });
      // A rescan is how a user says "I just added the file". Anything derived
      // from the old model state (doctor, readiness, validation) must refetch,
      // otherwise the workbench keeps showing the pre-fix error.
      queryClient.invalidateQueries({ queryKey: ["doctor"] });
      queryClient.invalidateQueries({ queryKey: ["bootstrap"] });
      queryClient.invalidateQueries({ queryKey: ["validate"] });
      toast.success("扫描完成", `${result.models.count} 个模型文件`);
    },
    onError: (error) => toast.error("扫描失败", error instanceof ApiError ? error.message : String(error)),
  });

  const openRoot = useMutation({
    mutationFn: (path: string) => api.openPath(path),
    onError: (error) => toast.error("无法打开目录", error instanceof ApiError ? error.message : String(error)),
  });

  const roleKeys = useMemo(() => {
    const labels = catalog?.roleLabels ?? {};
    const known = ROLE_ORDER.filter((role) => role in labels);
    const extra = Object.keys(labels).filter((role) => !ROLE_ORDER.includes(role));
    return [...known, ...extra];
  }, [catalog]);

  const emptyCritical = useMemo(() => {
    if (!catalog) return [];
    const labels = catalog.roleLabels ?? {};
    return CRITICAL_ROLES.filter((role) => (catalog.roles[role] ?? []).length === 0).map(
      (role) => labels[role] ?? role,
    );
  }, [catalog]);

  // Report the root that is actually merged into the scan. Auto-detection only
  // offers a suggestion in the settings page; it does not silently join the
  // catalog, so showing a detected-but-unused path here would be misleading.
  const configuredComfy = (bootstrap.settings.settings.paths.comfyui || "").trim();
  const mergedComfy = catalog?.roots[1] ?? "";

  return (
    <div className="page assets-page">
      <div className="assets-head">
        <div>
          <h2>模型资产</h2>
          <p className="muted small">
            {catalog
              ? `模型根 ${catalog.root}${catalog.roots.length > 1 ? ` · 另合并 ${catalog.roots.length - 1} 个只读目录` : ""} · ${catalog.count} 个文件 · ${bytes(catalog.totalBytes)}`
              : "正在扫描模型根…"}
          </p>
        </div>
        <div className="row gap-2">
          <Button
            variant={showDownloads ? "secondary" : "primary"}
            icon={<CloudDownload size={14} />}
            onClick={() => setShowDownloads((value) => !value)}
          >
            {showDownloads ? "收起下载中心" : "下载中心"}
          </Button>
          <Button
            variant="secondary"
            icon={rescan.isPending ? <Spinner size={14} /> : <RefreshCw size={14} />}
            onClick={() => rescan.mutate()}
            loading={rescan.isPending}
          >
            重新扫描
          </Button>
          <Button
            variant="ghost"
            icon={<FolderOpen size={14} />}
            onClick={() => catalog && openRoot.mutate(catalog.root)}
            disabled={!catalog}
          >
            打开模型根
          </Button>
          <Button variant="ghost" icon={<FolderSearch size={14} />} onClick={() => onNavigate(settingsHash("paths"))}>
            路径设置
          </Button>
        </div>
      </div>

      {catalog && !catalog.exists && (
        <InlineAlert
          tone="danger"
          title="模型根不存在"
          actions={
            <div className="row gap-2">
              <Button size="sm" variant="secondary" onClick={() => onNavigate(settingsHash("paths"))}>
                去设置
              </Button>
              <Button size="sm" variant="primary" onClick={() => setShowDownloads(true)}>
                打开下载中心
              </Button>
            </div>
          }
        >
          <span className="mono">{catalog.root}</span> 不是有效目录，工作台里不会有可选的 checkpoint。
        </InlineAlert>
      )}

      {catalog?.exists && catalog.count === 0 && (
        <InlineAlert
          tone="warn"
          title="模型根里没有模型文件"
          actions={
            <Button size="sm" variant="primary" onClick={() => setShowDownloads(true)}>
              下载模型
            </Button>
          }
        >
          在「下载中心」选择推荐方案：下载完成后会自动出现在这里，也可以自己把文件放进对应角色目录。
        </InlineAlert>
      )}

      {emptyCritical.length > 0 && catalog?.count !== 0 && (
        <InlineAlert tone="warn" title={`缺少关键角色：${emptyCritical.join("、")}`}>
          生成至少需要 DiT（diffusion_models）与 VAE；缺失时校验会给出阻断项。
        </InlineAlert>
      )}

      {showDownloads && (
        <DownloadCenter
          onNavigate={onNavigate}
          focus={missingPlan.length ? missingPlan.map((item) => item.id) : undefined}
        />
      )}

      <ModelImport
        roles={roleKeys}
        onChanged={(models) => {
          queryClient.setQueryData(["models"], { models });
          queryClient.invalidateQueries({ queryKey: ["bootstrap"] });
        }}
      />

      {modelsQuery.isLoading ? (
        <div className="assets-loading">
          <Spinner size={16} /> 正在扫描…
        </div>
      ) : catalog && catalog.count === 0 ? (
        <EmptyState
          icon={<Boxes size={26} />}
          title="还没有模型"
          description="模型根按角色分子目录：diffusion_models / text_encoders / vae / loras / refmods。用下载中心装好推荐方案，或自己放好文件后重新扫描。"
          actions={
            <Button variant="primary" onClick={() => setShowDownloads(true)}>
              下载模型
            </Button>
          }
        />
      ) : (
        <div className="assets-roles">
          {roleKeys.map((role) => {
            const items = catalog?.roles[role] ?? [];
            const label = catalog?.roleLabels[role] ?? role;
            return (
              <Card key={role}>
                <CardHeader
                  title={label}
                  subtitle={`${items.length} 个文件`}
                  icon={<Boxes size={18} />}
                  actions={
                    items.length === 0 ? (
                      <Badge tone={CRITICAL_ROLES.includes(role) ? "warn" : "neutral"}>空</Badge>
                    ) : (
                      <Badge tone="neutral">{role}</Badge>
                    )
                  }
                />
                <CardBody>
                  {items.length === 0 ? (
                    <p className="muted small">
                      {catalog?.roleLabels[role] ? `该目录下没有可用文件。` : ""}
                    </p>
                  ) : (
                    <div className="assets-table">
                      <div className="assets-row assets-row-head">
                        <span>文件</span>
                        <span>精度 / 量化</span>
                        <span>体积</span>
                        <span>修改时间</span>
                        <span />
                      </div>
                      {items.map((item: ModelEntry) => (
                        <div key={item.path} className="assets-row">
                          <span className="mono truncate" title={item.path}>
                            {item.relPath}
                            {!item.isPrimary && <Badge tone="neutral">外部目录</Badge>}
                            {!item.engineResolvable && (
                              <Badge tone="warn">子目录，引擎取不到</Badge>
                            )}
                            {item.engineLoadable === false && (
                              <Badge tone="danger">引擎无法加载</Badge>
                            )}
                            {item.ditLayout === "unpruned" && (
                              <Badge tone="neutral">未剪枝</Badge>
                            )}
                          </span>
                          <span className="row gap-1 wrap">
                            {item.precision && <Badge tone="neutral">{item.precision}</Badge>}
                            {item.quant && <Badge tone="accent">{item.quant}</Badge>}
                            {!item.precision && !item.quant && <span className="muted small">—</span>}
                          </span>
                          <span className="muted small">{bytes(item.sizeBytes)}</span>
                          <span className="muted small">{item.modifiedAt ? dateTime(item.modifiedAt) : "—"}</span>
                          <span className="row gap-1">
                            <ModelActions
                              role={role}
                              entry={item}
                              roles={roleKeys}
                              onChanged={(models) => {
                                queryClient.setQueryData(["models"], { models });
                                queryClient.invalidateQueries({ queryKey: ["bootstrap"] });
                              }}
                            />
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </CardBody>
              </Card>
            );
          })}
        </div>
      )}

      <Card>
        <CardHeader title="ComfyUI 目录复用" subtitle="只读，不复制文件" icon={<FolderOpen size={18} />} />
        <CardBody>
          {mergedComfy ? (
            <div className="form-stack">
              <p className="small">
                已合并 <span className="mono">{mergedComfy}</span>。其中的模型会出现在上面的列表里并标记为「外部目录」，
                引擎会在模型根与 ComfyUI 根中查找顶层角色文件；工作台不会写入该目录。
              </p>
              <p className="muted small">
                角色文件需要放在对应角色目录的顶层（例如 vae/、text_encoders/），引擎不会递归子目录。
              </p>
            </div>
          ) : configuredComfy ? (
            <p className="muted small">
              已配置 <span className="mono">{configuredComfy}</span>，但该目录下没有扫描到可用文件
              （需要 diffusion_models / loras 等角色子目录）。
            </p>
          ) : (
            <p className="muted small">未配置 ComfyUI 目录。可在路径设置里指定（或点击检测结果），指定后其中的模型会并入上面的列表。</p>
          )}
        </CardBody>
        <CardFooter>
          <TriangleAlert size={13} className="muted" />
          <span className="muted small">
            模型文件不随应用分发；下载中心会把文件放进上面列出的角色目录，未完成的 `.part` 留在数据目录。
          </span>
        </CardFooter>
      </Card>

      <CachePanel onNavigate={onNavigate} />
    </div>
  );
}
