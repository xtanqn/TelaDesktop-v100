import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import {
  Activity,
  ChevronRight,
  ClipboardCopy,
  FileDown,
  FileText,
  FolderOpen,
  HeartPulse,
  Pause,
  Play,
  RefreshCw,
  ScrollText,
  Stethoscope,
  TerminalSquare,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "../../lib/api";
import type { Bootstrap } from "../../lib/types";
import { dateTime, relativeTime } from "../../lib/format";
import { toast } from "../../stores/toasts";
import { useUiStore } from "../../stores/ui";
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardFooter,
  CardHeader,
  CopyButton,
  EmptyState,
  InlineAlert,
  Preformatted,
  Select,
  Spinner,
  StatusPill,
  Switch,
  Tooltip,
} from "../ui";

export function DiagnosticsSettings({ bootstrap }: { bootstrap: Bootstrap }) {
  const queryClient = useQueryClient();
  const [includeSettings, setIncludeSettings] = useState(true);
  const [includeLogs, setIncludeLogs] = useState(true);
  const [exported, setExported] = useState<{ path: string; sizeBytes: number; createdAt: string } | null>(null);
  const [logLines, setLogLines] = useState(500);
  const logPaused = useUiStore((state) => state.logPaused);
  const setLogPaused = useUiStore((state) => state.setLogPaused);
  const logFontSize = useUiStore((state) => state.logFontSize);
  const logRef = useRef<HTMLPreElement>(null);
  const [autoScroll, setAutoScroll] = useState(true);

  const doctor = useQuery({
    queryKey: ["doctor"],
    queryFn: () => api.doctor(false),
    staleTime: 30_000,
    retry: 0,
  });

  const refresh = useMutation({
    mutationFn: () => api.doctor(true),
    onSuccess: (data) => {
      queryClient.setQueryData(["doctor"], data);
      toast.success("体检完成", data.ok ? "关键项均已通过" : "存在需要注意的项目");
    },
    onError: (error) => toast.error("体检失败", error instanceof ApiError ? error.message : String(error)),
  });

  const exportPack = useMutation({
    mutationFn: () => api.diagnostics({ includeSettings, includeLogs }),
    onSuccess: (result) => {
      setExported(result);
      toast.success("诊断包已生成", result.path);
    },
    onError: (error) => toast.error("生成诊断包失败", error instanceof ApiError ? error.message : String(error)),
  });

  const logs = useQuery({
    queryKey: ["logs", logLines],
    queryFn: () => api.logs("", logLines),
    refetchInterval: logPaused ? false : 4000,
    retry: 1,
  });

  useEffect(() => {
    if (autoScroll && !logPaused && logRef.current) {
      logRef.current.scrollTop = logRef.current.scrollHeight;
    }
  }, [logs.data?.lines.length, autoScroll, logPaused]);

  const engine = bootstrap.engine.active;
  const settings = bootstrap.settings;
  const supportText = [
    `Tela Desktop ${bootstrap.app.version}`,
    `Engine ${engine ? engine.version : "none"}${engine ? ` (${engine.source})` : ""}`,
    `${bootstrap.hardware.platform.os}`,
    `${bootstrap.hardware.gpu.name || "no GPU"} · driver ${bootstrap.hardware.gpu.driver || "—"} · ${bootstrap.hardware.gpu.smArch || "—"}`,
    `Models root: ${settings.resolved.models}`,
    `Data root: ${settings.resolved.dataRoot}`,
    `ffmpeg: ${doctor.data?.media?.version ? doctor.data.media.version.split("Copyright")[0].trim() : "unknown"}`,
    `Port: 127.0.0.1:${bootstrap.app.port}`,
  ].join("\n");

  return (
    <div className="settings-section">
      <Card>
        <CardHeader
          title="支持信息"
          subtitle="反馈问题时请附上此块（不含提示词与作品内容）"
          icon={<ClipboardCopy size={18} />}
          actions={<CopyButton value={supportText} label="复制支持信息" />}
        />
        <CardBody>
          <pre className="support-block">{supportText}</pre>
        </CardBody>
      </Card>

      <div className="settings-grid">
        <Card>
          <CardHeader
            title="环境体检"
            subtitle={doctor.data?.ranAt ? `上次运行 ${relativeTime(doctor.data.ranAt)}` : "调用 tela doctor --json"}
            icon={<Stethoscope size={18} />}
            actions={
              <div className="row gap-2">
                {doctor.data && (
                  <StatusPill tone={doctor.data.ok ? "ok" : "warn"}>{doctor.data.ok ? "通过" : "需关注"}</StatusPill>
                )}
                <Button
                  variant="secondary"
                  size="sm"
                  icon={refresh.isPending ? <Spinner size={13} /> : <RefreshCw size={14} />}
                  onClick={() => refresh.mutate()}
                  disabled={!engine || refresh.isPending}
                >
                  重新体检
                </Button>
              </div>
            }
          />
          <CardBody className="is-flush">
            {doctor.isLoading && !doctor.data ? (
              <div className="check-skeleton">
                <Spinner /> 正在读取诊断…
              </div>
            ) : doctor.data?.checks?.length ? (
              <ul className="check-list">
                {doctor.data.checks.map((check) => (
                  <li key={check.id} className="check-row">
                    <span
                      className={clsx(
                        "check-icon",
                        check.status === "ok" ? "is-ok" : check.status === "warn" ? "is-warn" : "is-error",
                      )}
                    >
                      {check.status === "ok" ? <HeartPulse size={15} /> : <Activity size={15} />}
                    </span>
                    <span className="check-label">{check.label}</span>
                    <span className="check-detail">{check.detail}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyState
                compact
                icon={<Stethoscope size={24} />}
                title="暂无体检结果"
                description={doctor.data?.error?.message || (doctor.error instanceof ApiError ? doctor.error.message : "请先安装引擎。")}
              />
            )}
          </CardBody>
          <CardFooter>
            {doctor.data?.ranAt && <span className="muted small">运行于 {dateTime(doctor.data.ranAt)}</span>}
            <span className="spacer" />
            {doctor.data?.durationMs !== undefined && <span className="muted small mono">{doctor.data.durationMs} ms</span>}
          </CardFooter>
        </Card>

        <Card>
          <CardHeader title="诊断包" subtitle="生成 zip 供离线排查" icon={<FileDown size={18} />} />
          <CardBody>
            <div className="setting-rows is-tight">
              <div className="setting-row is-static">
                <div className="setting-row-text">
                  <span className="setting-label">包含已脱敏设置</span>
                  <span className="setting-desc">令牌、代理密码等会被替换为 ***。</span>
                </div>
                <Switch checked={includeSettings} onCheckedChange={setIncludeSettings} />
              </div>
              <div className="setting-row is-static">
                <div className="setting-row-text">
                  <span className="setting-label">包含最近应用日志</span>
                  <span className="setting-desc">最多两个日志文件；不包含提示词与作品。</span>
                </div>
                <Switch checked={includeLogs} onCheckedChange={setIncludeLogs} />
              </div>
            </div>

            <Button
              variant="primary"
              icon={exportPack.isPending ? <Spinner size={14} /> : <FileDown size={15} />}
              onClick={() => exportPack.mutate()}
              loading={exportPack.isPending}
              className="mt-3"
            >
              生成诊断包
            </Button>

            {exported && (
              <div className="export-result">
                <div className="row gap-2">
                  <Badge tone="success">已生成</Badge>
                  <span className="muted small">{relativeTime(exported.createdAt)}</span>
                </div>
                <div className="mono path-ellipsis" title={exported.path}>
                  {exported.path}
                </div>
                <div className="row gap-2">
                  <CopyButton value={exported.path} label="复制路径" />
                  <Button size="sm" variant="ghost" icon={<FolderOpen size={13} />} onClick={() => void api.reveal(exported.path)}>
                    在资源管理器显示
                  </Button>
                </div>
              </div>
            )}
          </CardBody>
          <CardFooter>
            <span className="muted small">诊断包不会自动上传；请自行检查后再发送给支持人员。</span>
          </CardFooter>
        </Card>
      </div>

      <Card>
        <CardHeader
          title="应用日志"
          subtitle={logs.data?.file ? `${logs.data.file} · ${logs.data.lines.length} 行` : "最近的日志文件"}
          icon={<ScrollText size={18} />}
          actions={
            <div className="row gap-2">
              <Select
                value={String(logLines)}
                onChange={(event) => setLogLines(Number(event.target.value))}
                className="select-sm"
              >
                <option value="200">200 行</option>
                <option value="500">500 行</option>
                <option value="1000">1000 行</option>
              </Select>
              <Tooltip content={logPaused ? "继续自动刷新" : "暂停自动刷新"}>
                <Button
                  variant="ghost"
                  size="sm"
                  icon={logPaused ? <Play size={14} /> : <Pause size={14} />}
                  onClick={() => setLogPaused(!logPaused)}
                >
                  {logPaused ? "继续" : "暂停"}
                </Button>
              </Tooltip>
              <Button
                variant="ghost"
                size="sm"
                icon={<FolderOpen size={14} />}
                onClick={() => void api.openPath(settings.resolved.logsPath)}
              >
                打开目录
              </Button>
            </div>
          }
        />
        <CardBody className="is-flush">
          {logs.data?.lines?.length ? (
            <pre
              ref={logRef}
              className="log-view"
              style={{ fontSize: `${logFontSize}px` }}
              onScroll={(event) => {
                const el = event.currentTarget;
                setAutoScroll(el.scrollHeight - el.scrollTop - el.clientHeight < 24);
              }}
            >
              {logs.data.lines.join("\n")}
            </pre>
          ) : (
            <EmptyState
              compact
              icon={<FileText size={24} />}
              title="暂无日志"
              description={logs.isLoading ? "正在读取…" : "应用日志将在运行后写入此处。"}
            />
          )}
        </CardBody>
        <CardFooter>
          <span className="row gap-1 muted small">
            <TerminalSquare size={13} />
            {logPaused ? "已暂停刷新" : "每 4 秒刷新"}
          </span>
          <span className="spacer" />
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              setAutoScroll(true);
              void logs.refetch();
            }}
            icon={<RefreshCw size={13} />}
          >
            立即刷新
          </Button>
        </CardFooter>
      </Card>

      <Card>
        <CardHeader title="原始诊断数据" subtitle="tela doctor --json 的解析结果" icon={<TerminalSquare size={18} />} />
        <CardBody>
          {doctor.data?.raw ? (
            <details className="raw-details">
              <summary>
                展开 JSON
                <ChevronRight size={14} />
              </summary>
              <Preformatted text={JSON.stringify(doctor.data.raw, null, 2)} />
            </details>
          ) : (
            <InlineAlert tone="info">安装引擎并运行体检后可查看原始输出。</InlineAlert>
          )}
        </CardBody>
      </Card>
    </div>
  );
}
