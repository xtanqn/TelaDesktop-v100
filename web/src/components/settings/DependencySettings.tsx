import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  Film,
  FolderOpen,
  HardDriveDownload,
  RefreshCw,
  ServerCog,
  Trash2,
  Wand2,
} from "lucide-react";
import { api, ApiError } from "../../lib/api";
import { useDeps } from "../../lib/queries";
import type { Bootstrap, DepInfo } from "../../lib/types";
import { toast } from "../../stores/toasts";
import { PathPicker } from "../PathPicker";
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  InlineAlert,
  KeyValue,
  Progress,
  Spinner,
  Tooltip,
} from "../ui";

const DEP_LABEL: Record<"llama" | "ffmpeg", string> = {
  llama: "llama.cpp",
  ffmpeg: "FFmpeg",
};

function toneFor(info: DepInfo): "success" | "warn" | "danger" {
  if (info.state === "ok") return "success";
  if (info.state === "broken") return "danger";
  return "warn";
}

function labelFor(info: DepInfo): string {
  if (info.state === "ok") return info.managed ? "已安装（应用）" : "已就绪";
  if (info.state === "broken") return "不可用";
  return "未安装";
}

export function DependencySettings({ bootstrap }: { bootstrap: Bootstrap }) {
  const queryClient = useQueryClient();
  const depsQuery = useDeps();
  const data = depsQuery.data;
  const settings = bootstrap.settings.settings;

  const refresh = () => {
    void depsQuery.refetch();
  };

  const savePath = useMutation({
    mutationFn: (patch: Record<string, unknown>) => api.saveSettings(patch),
    onSuccess: () => {
      toast.success("路径已保存");
      void queryClient.invalidateQueries({ queryKey: ["deps"] });
      void queryClient.invalidateQueries({ queryKey: ["bootstrap"] });
      void queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (error) =>
      toast.error("保存失败", error instanceof ApiError ? error.message : String(error)),
  });

  const install = useMutation({
    mutationFn: ({ name, force }: { name: "llama" | "ffmpeg"; force: boolean }) =>
      api.installDep(name, force),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["deps"] });
    },
    onError: (error) =>
      toast.error("无法开始安装", error instanceof ApiError ? error.message : String(error)),
  });

  const cancel = useMutation({
    mutationFn: () => api.cancelDepInstall(),
    onError: (error) =>
      toast.error("无法取消", error instanceof ApiError ? error.message : String(error)),
  });

  const remove = useMutation({
    mutationFn: (name: "llama" | "ffmpeg") => api.removeDep(name),
    onSuccess: () => {
      toast.success("已卸载应用安装的依赖");
      void queryClient.invalidateQueries({ queryKey: ["deps"] });
      void queryClient.invalidateQueries({ queryKey: ["bootstrap"] });
    },
    onError: (error) =>
      toast.error("卸载失败", error instanceof ApiError ? error.message : String(error)),
  });

  return (
    <div className="settings-section">
      <InlineAlert tone="info" title="依赖会安装到应用目录">
        llama.cpp 与 FFmpeg 是可选安装：已全局安装时直接复用，不重复下载；未安装时可一键安装到
        <code className="mono"> tools\</code>，不需要改系统 PATH。FFmpeg 是渲染必需项，llama.cpp
        只用于本地提示词助手。
      </InlineAlert>

      {depsQuery.isError && (
        <InlineAlert tone="danger" title="依赖检测失败">
          {depsQuery.error instanceof ApiError ? depsQuery.error.message : String(depsQuery.error)}
        </InlineAlert>
      )}

      <div className="dep-grid">
        {(["llama", "ffmpeg"] as const).map((key) => {
          const info = data?.deps[key];
          if (!info) return null;
          const busy = data?.install.busy && data?.install.name === key;
          return (
            <Card key={key} className="dep-card">
              <CardHeader
                title={DEP_LABEL[key]}
                subtitle={
                  key === "ffmpeg" ? "渲染与素材探测必需" : "本地提示词助手（可选）"
                }
                icon={key === "llama" ? <ServerCog size={18} /> : <Film size={18} />}
                actions={
                  <div className="row gap-2">
                    <Badge tone={toneFor(info)}>{labelFor(info)}</Badge>
                    <Badge tone={info.managed ? "accent" : "neutral"}>
                      {info.source === "managed"
                        ? "应用安装"
                        : info.source === "path"
                          ? "全局"
                          : info.source === "override"
                            ? "手动指定"
                            : "未检测"}
                    </Badge>
                  </div>
                }
              />
              <CardBody>
                <div className="dep-facts">
                  <KeyValue label="版本" mono>
                    {info.version || "—"}
                  </KeyValue>
                  <KeyValue label="路径" mono>
                    <span title={info.path}>{info.path || "—"}</span>
                  </KeyValue>
                  {key === "llama" && info.devices && info.devices.length > 0 && (
                    <KeyValue label="设备" mono>
                      {info.devices.join(" · ")}
                    </KeyValue>
                  )}
                  {key === "ffmpeg" && (
                    <KeyValue label="ffprobe" mono>
                      {info.ffprobeVersion || "—"}
                    </KeyValue>
                  )}
                  {info.detail && (
                    <KeyValue label="详情">
                      <span className="danger-text small">{info.detail}</span>
                    </KeyValue>
                  )}
                </div>

                {busy && (
                  <div className="dep-progress">
                    <Progress
                      value={data?.install.pct}
                      indeterminate={data?.install.pct == null}
                      tone="accent"
                    />
                    <div className="row gap-2">
                      <span className="muted small row gap-1">
                        <Spinner size={12} />
                        {data?.install.message || "安装中…"}
                      </span>
                      <span className="spacer" />
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => cancel.mutate()}
                        loading={cancel.isPending}
                      >
                        取消
                      </Button>
                    </div>
                  </div>
                )}

                <div className="dep-actions">
                  <Button
                    variant="secondary"
                    size="sm"
                    icon={<RefreshCw size={13} />}
                    onClick={refresh}
                    loading={depsQuery.isFetching}
                  >
                    重新检测
                  </Button>
                  <Button
                    variant="primary"
                    size="sm"
                    icon={<HardDriveDownload size={13} />}
                    onClick={() => install.mutate({ name: key, force: info.installed })}
                    disabled={Boolean(data?.install.busy)}
                    loading={install.isPending && install.variables?.name === key}
                  >
                    {info.installed ? "重新安装" : "一键安装"}
                  </Button>
                  {info.managed && (
                    <Button
                      variant="ghost"
                      size="sm"
                      icon={<Trash2 size={13} />}
                      onClick={() => remove.mutate(key)}
                      disabled={Boolean(data?.install.busy)}
                      loading={remove.isPending && remove.variables === key}
                    >
                      卸载
                    </Button>
                  )}
                  {info.path && (
                    <Tooltip content="在资源管理器中显示">
                      <span>
                        <Button
                          variant="ghost"
                          size="sm"
                          icon={<FolderOpen size={13} />}
                          onClick={() =>
                            api.reveal(info.path).catch((error: unknown) =>
                              toast.error(
                                "无法打开目录",
                                error instanceof ApiError ? error.message : String(error),
                              ),
                            )
                          }
                        >
                          打开目录
                        </Button>
                      </span>
                    </Tooltip>
                  )}
                </div>

                <details className="dep-override">
                  <summary className="muted small row gap-1">
                    <Wand2 size={12} /> 手动指定可执行文件（留空自动检测）
                  </summary>
                  <PathPicker
                    value={
                      key === "llama" ? settings.tools.llamaPath : settings.tools.ffmpegPath
                    }
                    onChange={(value) =>
                      savePath.mutate({
                        tools: key === "llama" ? { llamaPath: value } : { ffmpegPath: value },
                      })
                    }
                    kind="file"
                    title={key === "llama" ? "选择 llama-server.exe" : "选择 ffmpeg.exe"}
                    filters={
                      key === "llama"
                        ? [{ label: "llama-server", pattern: "llama-server.exe" }]
                        : [{ label: "ffmpeg", pattern: "ffmpeg.exe" }]
                    }
                    hint="手动指定后不会回退到全局或应用安装版本。"
                  />
                </details>
              </CardBody>
            </Card>
          );
        })}
      </div>
    </div>
  );
}
