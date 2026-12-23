import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  Download,
  ExternalLink,
  RefreshCw,
  Rocket,
  Sparkles,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import { bytes, dateTime } from "../lib/format";
import { useAppUpdate } from "../lib/queries";
import type { AppUpdateCheck, AppUpdateEnvelope } from "../lib/types";
import { useUpdateStore } from "../stores/update";
import { toast } from "../stores/toasts";
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardFooter,
  CardHeader,
  InlineAlert,
  KeyValue,
  Modal,
  Progress,
  Spinner,
} from "./ui";

function messageOf(error: unknown): string {
  if (error instanceof ApiError) {
    return error.detail ? `${error.message}（${error.detail}）` : error.message;
  }
  return error instanceof Error ? error.message : String(error);
}

function patchUpdate(
  queryClient: ReturnType<typeof useQueryClient>,
  update: AppUpdateEnvelope["update"],
) {
  queryClient.setQueryData<AppUpdateEnvelope>(["app-update"], (current) =>
    current ? { ...current, update } : current,
  );
}

/**
 * Reminder + one-click update for the desktop client itself.
 *
 * The download runs in the backend; when it finishes this dialog automatically
 * asks the backend to install, which closes the app, runs the NSIS installer
 * silently and relaunches. A running render blocks that step (HTTP 409).
 */
export function AppUpdateDialog() {
  const open = useUpdateStore((state) => state.open);
  const closeDialog = useUpdateStore((state) => state.closeDialog);
  const queryClient = useQueryClient();
  const envelope = useAppUpdate();
  const update = envelope.data?.update;
  const [check, setCheck] = useState<AppUpdateCheck | null>(null);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState("");
  const [autoInstall, setAutoInstall] = useState(false);
  const [installRequested, setInstallRequested] = useState(false);

  async function runCheck(force: boolean) {
    setChecking(true);
    setError("");
    try {
      const result = await api.checkAppUpdate(force);
      setCheck(result.check);
      queryClient.setQueryData<AppUpdateEnvelope>(["app-update"], (current) =>
        current ? { ...current, check: result.check } : current,
      );
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setChecking(false);
    }
  }

  useEffect(() => {
    if (!open) return;
    setError("");
    const cached = envelope.data?.check;
    if (cached) {
      setCheck(cached);
      return;
    }
    void runCheck(false);
    // Only re-run when the dialog opens; a check started elsewhere lands in the
    // shared query cache and is picked up by the next render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  useEffect(() => {
    if (!update || check) return;
    // Mirror the shared snapshot (e.g. a startup check or a download started
    // from another entry point) into the dialog's local copy.
    if (envelope.data?.check) setCheck(envelope.data.check);
  }, [update, check, envelope.data?.check]);

  async function doCheck(force: boolean) {
    setAutoInstall(false);
    setInstallRequested(false);
    await runCheck(force);
  }

  async function doDownload() {
    setError("");
    setAutoInstall(true);
    setInstallRequested(false);
    try {
      const result = await api.downloadAppUpdate();
      patchUpdate(queryClient, result.update);
    } catch (caught) {
      setAutoInstall(false);
      setError(messageOf(caught));
    }
  }

  async function doInstall(viaAuto: boolean) {
    setError("");
    try {
      const result = await api.installAppUpdate();
      if (result.result.restarting) {
        toast.info("正在重启并安装新版本", "安装完成后应用会自动启动");
      }
    } catch (caught) {
      setAutoInstall(false);
      setInstallRequested(false);
      setError(
        viaAuto
          ? `自动安装未开始：${messageOf(caught)}。可稍后手动重试。`
          : messageOf(caught),
      );
    }
  }

  useEffect(() => {
    if (!autoInstall || installRequested) return;
    if (update?.state !== "succeeded" || !update.downloadReady) return;
    setInstallRequested(true);
    void doInstall(true);
    // doInstall only reads the current update state; re-running on every render
    // is prevented by installRequested.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoInstall, installRequested, update?.state, update?.downloadReady]);

  async function cancelDownload() {
    setAutoInstall(false);
    try {
      const result = await api.cancelAppUpdate();
      patchUpdate(queryClient, result.update);
    } catch (caught) {
      setError(messageOf(caught));
    }
  }

  const running = update?.state === "running";
  const installing = update?.state === "installing";
  const ready = Boolean(update?.downloadReady && update?.state === "succeeded");
  const available = Boolean(check?.updateAvailable);
  const hasAsset = Boolean(check?.asset);
  const installable = check?.installable !== false && update?.installable !== false;
  const installReason = check?.installReason || update?.installReason || "";

  const footer = (
    <>
      {available && hasAsset && !running && !installing && !ready && (
        <Button
          variant="primary"
          icon={<Download size={14} />}
          onClick={() => void doDownload()}
          disabled={!installable}
        >
          下载并安装
        </Button>
      )}
      {ready && !installing && (
        <Button variant="primary" icon={<Rocket size={14} />} onClick={() => void doInstall(false)}>
          立即重启并安装
        </Button>
      )}
      {running && <Button variant="ghost" onClick={() => void cancelDownload()}>取消下载</Button>}
      {installing && (
        <Button variant="primary" loading disabled>
          正在重启…
        </Button>
      )}
      {!available && !running && !installing && (
        <Button
          variant="secondary"
          icon={checking ? <Spinner size={13} /> : <RefreshCw size={14} />}
          onClick={() => void doCheck(true)}
          disabled={checking}
        >
          {check ? "重新检查" : "检查更新"}
        </Button>
      )}
      {check?.htmlUrl && (
        <Button variant="ghost" icon={<ExternalLink size={14} />} onClick={() => void api.openExternal(check.htmlUrl)}>
          发布页
        </Button>
      )}
      {!installing && <Button variant="ghost" onClick={closeDialog}>关闭</Button>}
    </>
  );

  return (
    <Modal
      open={open}
      onOpenChange={(next) => {
        if (next) return;
        // Closing during a download stops the automatic install hand-off; the
        // download itself keeps running and can be installed from the About
        // card (or by reopening this dialog) once it finishes.
        setAutoInstall(false);
        closeDialog();
      }}
      title={available ? `发现新版本 Tela Desktop ${check?.latest}` : "检查应用更新"}
      description="客户端更新通过 GitHub Release 分发；下载完成后会重启应用并静默安装，草稿、任务与设置都会保留。"
      size="lg"
      preventClose={installing}
      footer={footer}
    >
      <div className="app-update">
        <div className="app-update-head">
          <div className={`update-icon ${available ? "is-available" : "is-current"}`}>
            {available ? <Sparkles size={22} /> : <CheckCircle2 size={22} />}
          </div>
          <div className="update-body">
            <div className="update-head">
              <span className="update-version">
                当前 {update?.current || check?.current || "—"}
                {available && check ? ` → ${check.latest}` : ""}
              </span>
              {available ? (
                <Badge tone="accent">有可用更新</Badge>
              ) : check ? (
                <Badge tone="success">已是最新</Badge>
              ) : (
                <Badge tone="neutral">尚未检查</Badge>
              )}
            </div>
            <div className="update-meta">
              {check?.publishedAt ? `发布于 ${dateTime(check.publishedAt)}` : "等待发布信息"}
              {check?.asset?.size ? ` · 安装包 ${bytes(check.asset.size)}` : ""}
              {check?.cached ? " · 使用缓存结果" : ""}
            </div>
          </div>
        </div>

        {error && (
          <InlineAlert tone="danger" title="更新未完成">
            {error}
          </InlineAlert>
        )}

        {!installable && (
          <InlineAlert tone="warn" title="当前版本不能应用内更新">
            {installReason || "当前运行方式不支持自动安装。"} 可用下方「发布页」下载安装包手动升级。
          </InlineAlert>
        )}

        {available && !hasAsset && (
          <InlineAlert tone="warn" title="该版本没有 Windows 安装包">
            发布者只上传了源码或说明，没有附带 `TelaDesktop-Setup-*.exe`。请到「发布页」查看，或稍后重试。
          </InlineAlert>
        )}

        {running && (
          <div className="app-update-progress">
            <div className="row between">
              <span>{update?.message || "正在下载安装包…"}</span>
              <span className="mono muted">
                {update?.totalBytes
                  ? `${bytes(update.receivedBytes)} / ${bytes(update.totalBytes)}`
                  : bytes(update?.receivedBytes)}
              </span>
            </div>
            <Progress
              value={update?.pct ?? null}
              indeterminate={update?.pct === null}
              height={6}
            />
          </div>
        )}

        {ready && (
          <InlineAlert tone="success" title="安装包已下载并校验">
            {autoInstall && !installRequested
              ? "正在请求重启安装…"
              : "点击「立即重启并安装」后应用会退出，安装完成后自动重新启动。"}
          </InlineAlert>
        )}

        {update?.state === "installing" && (
          <InlineAlert tone="info" title="正在重启并安装">
            应用即将退出；安装窗口在后台运行，完成后会自动打开新版本。
          </InlineAlert>
        )}

        {check?.notes ? (
          <div className="app-update-notes-wrap">
            <div className="section-title">
              <h3>更新说明</h3>
              <span className="section-hint mono">{check.tag}</span>
            </div>
            <pre className="app-update-notes">{check.notes}</pre>
          </div>
        ) : null}

        {check?.asset?.sha256 ? (
          <div className="update-meta mono update-sha">
            SHA256 {check.asset.sha256}
          </div>
        ) : null}

        {!installable && check?.htmlUrl ? (
          <div className="muted small">
            手动升级：下载 <span className="mono">{check.asset?.name || "TelaDesktop-Setup-*.exe"}</span> 后运行，
            安装程序会原地覆盖并保留用户数据。
          </div>
        ) : null}
      </div>
    </Modal>
  );
}

/** Compact card for 设置 → 关于. Opens the same dialog rather than duplicating it. */
export function AppUpdateCard({ currentVersion }: { currentVersion: string }) {
  const openDialog = useUpdateStore((state) => state.openDialog);
  const { data } = useAppUpdate();
  const check = data?.check;
  const update = data?.update;
  const available = Boolean(check?.updateAvailable);
  return (
    <Card>
      <CardHeader
        title="应用更新"
        subtitle="检查 GitHub Release 上的 Tela Desktop 新版本"
        icon={<Download size={18} />}
        actions={
          available ? (
            <Button variant="primary" size="sm" onClick={openDialog} icon={<Sparkles size={14} />}>
              更新到 {check?.latest}
            </Button>
          ) : (
            <Button variant="secondary" size="sm" onClick={openDialog} icon={<RefreshCw size={14} />}>
              检查更新
            </Button>
          )
        }
      />
      <CardBody>
        <KeyValue label="当前版本">{update?.current || currentVersion}</KeyValue>
        <KeyValue label="最新版本">
          {check ? (
            <>
              {check.latest}
              {available ? (
                <Badge tone="accent" className="ml-2">可更新</Badge>
              ) : (
                <Badge tone="success" className="ml-2">已是最新</Badge>
              )}
            </>
          ) : (
            <span className="muted">尚未检查</span>
          )}
        </KeyValue>
        {update?.state === "running" && (
          <div className="app-update-progress">
            <Progress value={update.pct ?? null} indeterminate={update.pct === null} height={5} />
            <span className="muted small">{update.message}</span>
          </div>
        )}
        {!check?.installable && check?.installReason && (
          <div className="muted small">{check.installReason}</div>
        )}
        {available && !check?.installable && (
          <InlineAlert tone="warn" title="需要手动升级">
            当前运行方式（源码 / 免安装目录版）不能在应用内替换文件，请打开 Release 页面下载安装包。
          </InlineAlert>
        )}
      </CardBody>
      <CardFooter>
        <span className="muted small">更新时会自动重启；运行中的任务会阻止更新，避免中断渲染。</span>
        <span className="spacer" />
        {check?.checkedAt && <span className="muted small">检查于 {dateTime(check.checkedAt)}</span>}
      </CardFooter>
    </Card>
  );
}
