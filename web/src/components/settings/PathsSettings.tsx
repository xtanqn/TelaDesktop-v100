import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, FolderCog, FolderSearch, Globe, RotateCcw, Save, Sparkles, TerminalSquare } from "lucide-react";
import { useEffect, useState } from "react";
import { api, ApiError } from "../../lib/api";
import type { Bootstrap, SettingsPublic } from "../../lib/types";
import { toast } from "../../stores/toasts";
import { PathPicker } from "../PathPicker";
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardFooter,
  CardHeader,
  CopyButton,
  InlineAlert,
  Input,
  KeyValue,
} from "../ui";

interface PathDraft {
  models: string;
  comfyui: string;
  cache: string;
  output: string;
}

function toDraft(source: SettingsPublic): PathDraft {
  return {
    models: source.settings.paths.models || "",
    comfyui: source.settings.paths.comfyui || "",
    cache: source.settings.paths.cache || "",
    output: source.settings.paths.output || "",
  };
}

export function PathsSettings({ bootstrap }: { bootstrap: Bootstrap }) {
  const queryClient = useQueryClient();
  const settings = bootstrap.settings;
  const [draft, setDraft] = useState<PathDraft>(() => toDraft(settings));
  const [dirty, setDirty] = useState(false);

  useEffect(() => {
    if (!dirty) setDraft(toDraft(settings));
  }, [settings, dirty]);

  const update = (patch: Partial<PathDraft>) => {
    setDraft((current) => ({ ...current, ...patch }));
    setDirty(true);
  };

  const save = useMutation({
    mutationFn: () =>
      api.saveSettings({
        paths: {
          models: draft.models.trim(),
          comfyui: draft.comfyui.trim(),
          cache: draft.cache.trim(),
          output: draft.output.trim(),
        },
      }),
    onSuccess: () => {
      setDirty(false);
      toast.success("路径设置已保存", "新设置将在下一次引擎调用时生效");
      void queryClient.invalidateQueries({ queryKey: ["settings"] });
      void queryClient.invalidateQueries({ queryKey: ["bootstrap"] });
      void queryClient.invalidateQueries({ queryKey: ["doctor"] });
      // Root changes must immediately refresh model-dependent views; without
      // these the 10s stale model query can keep showing the previous root.
      void queryClient.invalidateQueries({ queryKey: ["models"] });
      void queryClient.invalidateQueries({ queryKey: ["v100-profiles"] });
      void queryClient.invalidateQueries({ queryKey: ["serve"] });
      void queryClient.invalidateQueries({ queryKey: ["validate"] });
    },
    onError: (error) => toast.error("保存失败", error instanceof ApiError ? error.message : String(error)),
  });

  const reset = () => {
    setDraft({ models: "", comfyui: "", cache: "", output: "" });
    setDirty(true);
  };

  // The proxy lives under `download`, not `paths`, so it gets its own draft and
  // save action. Both the downloader (app/downloads.py) and the engine child
  // process (config.env_for_engine → HTTP_PROXY / HTTPS_PROXY) read it.
  const [proxy, setProxy] = useState(settings.settings.download.proxy || "");
  const [proxyDirty, setProxyDirty] = useState(false);
  useEffect(() => {
    if (!proxyDirty) setProxy(settings.settings.download.proxy || "");
  }, [settings, proxyDirty]);

  const saveProxy = useMutation({
    mutationFn: () => api.saveSettings({ download: { proxy: proxy.trim() } }),
    onSuccess: () => {
      setProxyDirty(false);
      toast.success("代理设置已保存", "下次下载与引擎调用时生效");
      void queryClient.invalidateQueries({ queryKey: ["settings"] });
      void queryClient.invalidateQueries({ queryKey: ["bootstrap"] });
      void queryClient.invalidateQueries({ queryKey: ["downloads"] });
    },
    onError: (error) => toast.error("保存失败", error instanceof ApiError ? error.message : String(error)),
  });

  const env = settings.env;

  return (
    <div className="settings-section">
      <Card>
        <CardHeader
          title="模型与输出路径"
          subtitle="TELA_MODELS 是唯一写入目标；ComfyUI 目录只读复用"
          icon={<FolderCog size={18} />}
          actions={
            <div className="row gap-2">
              {dirty && <Badge tone="warn">未保存</Badge>}
              <Button variant="ghost" size="sm" icon={<RotateCcw size={14} />} onClick={reset}>
                恢复默认
              </Button>
              <Button
                variant="primary"
                size="sm"
                icon={save.isPending ? undefined : <Save size={14} />}
                loading={save.isPending}
                onClick={() => save.mutate()}
                disabled={!dirty}
              >
                保存路径
              </Button>
            </div>
          }
        />
        <CardBody>
          <div className="form-stack">
            <div className="form-block">
              <div className="form-block-head">
                <div>
                  <h4>模型根目录</h4>
                  <p>对应环境变量 <code>TELA_MODELS</code>。留空使用默认的 <code>~/.tela/models</code>。</p>
                </div>
                <Badge tone="accent">写入目标</Badge>
              </div>
              <PathPicker
                value={draft.models}
                onChange={(value) => update({ models: value })}
                title="选择模型根目录"
                placeholder={settings.resolved.models}
                hint="建议使用独立的大容量磁盘"
              />
            </div>

            <div className="form-block">
              <div className="form-block-head">
                <div>
                  <h4>ComfyUI 模型目录（可选）</h4>
                  <p>
                    对应 <code>COMFYUI_MODELS</code>。该目录里的模型会并入模型下拉（标记「外部目录」）；
                    引擎会在模型根与 ComfyUI 根中查找顶层角色文件。留空不启用，可点击“使用检测结果”填入。
                  </p>
                </div>
                {settings.resolved.comfyuiDetected && (
                  <Button
                    variant="ghost"
                    size="sm"
                    icon={<FolderSearch size={14} />}
                    onClick={() => update({ comfyui: settings.resolved.comfyuiDetected })}
                  >
                    使用检测结果
                  </Button>
                )}
              </div>
              <PathPicker
                value={draft.comfyui}
                onChange={(value) => update({ comfyui: value })}
                title="选择 ComfyUI 模型目录"
                placeholder={settings.resolved.comfyuiDetected || "未检测到，可留空"}
                hint="不要指向模型根本身"
              />
            </div>

            <div className="form-row">
              <div className="form-block grow">
                <div className="form-block-head">
                  <div>
                    <h4>缓存目录</h4>
                    <p>对应 <code>TELA_CACHE</code>，存放 w4a4 / nvfp4 / text-w4a16 预编码缓存。</p>
                  </div>
                </div>
                <PathPicker
                  value={draft.cache}
                  onChange={(value) => update({ cache: value })}
                  title="选择缓存目录"
                  placeholder={settings.resolved.cache}
                />
              </div>
              <div className="form-block grow">
                <div className="form-block-head">
                  <div>
                    <h4>默认输出目录</h4>
                    <p>对应 <code>TELA_OUTPUT_DIR</code>，生成结果默认保存位置（M1 起使用）。</p>
                  </div>
                </div>
                <PathPicker
                  value={draft.output}
                  onChange={(value) => update({ output: value })}
                  title="选择输出目录"
                  placeholder={settings.resolved.output}
                />
              </div>
            </div>
          </div>
        </CardBody>
        <CardFooter>
          <span className="muted small">保存后仅影响后续由应用启动的引擎进程；不会修改系统环境变量。</span>
          <span className="spacer" />
          {save.isSuccess && (
            <span className="row gap-1 muted small">
              <Check size={13} /> 已保存
            </span>
          )}
        </CardFooter>
      </Card>

      <Card>
        <CardHeader
          title="网络代理"
          subtitle="下载中心与引擎子进程共用"
          icon={<Globe size={18} />}
          actions={
            <div className="row gap-2">
              {proxyDirty && <Badge tone="warn">未保存</Badge>}
              <Button
                variant="primary"
                size="sm"
                icon={saveProxy.isPending ? undefined : <Save size={14} />}
                loading={saveProxy.isPending}
                onClick={() => saveProxy.mutate()}
                disabled={!proxyDirty}
              >
                保存代理
              </Button>
            </div>
          }
        />
        <CardBody>
          <div className="form-block">
            <div className="form-block-head">
              <div>
                <h4>HTTP(S) 代理</h4>
                <p>
                  对应 <code>download.proxy</code>。填写后下载器走该代理，并在调用引擎时注入{" "}
                  <code>HTTP_PROXY</code> / <code>HTTPS_PROXY</code>。留空表示直连。
                </p>
              </div>
            </div>
            <div className="path-input-row">
              <Input
                value={proxy}
                onChange={(event) => {
                  setProxy(event.target.value);
                  setProxyDirty(true);
                }}
                placeholder="http://127.0.0.1:7890"
                spellCheck={false}
                className="mono"
              />
            </div>
            <div className="path-meta">
              <span className="muted">
                {proxy.trim()
                  ? `当前生效：${proxy.trim()}`
                  : "当前直连；国内网络建议在下载中心切换到 hf-mirror 镜像"}
              </span>
            </div>
          </div>
        </CardBody>
        <CardFooter>
          <span className="muted small">
            代理只作用于本应用发起的下载与引擎子进程，不修改系统环境变量，也不影响其他程序。
          </span>
          <span className="spacer" />
          {saveProxy.isSuccess && !proxyDirty && (
            <span className="row gap-1 muted small">
              <Check size={13} /> 已保存
            </span>
          )}
        </CardFooter>
      </Card>

      <div className="settings-grid">
        <Card>
          <CardHeader title="生效环境变量" subtitle="每次调用引擎时注入" icon={<TerminalSquare size={18} />} />
          <CardBody className="is-flush">
            <table className="data-table env-table">
              <thead>
                <tr>
                  <th>变量</th>
                  <th>当前值</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {Object.entries(env).map(([key, value]) => (
                  <tr key={key}>
                    <td className="mono env-key">{key}</td>
                    <td className="mono path-ellipsis" title={value}>
                      {value}
                    </td>
                    <td className="align-right">
                      <CopyButton value={value} label="" />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardBody>
          <CardFooter>
            <span className="muted small">敏感变量（如 HF_TOKEN）在设置页中会脱敏显示。</span>
          </CardFooter>
        </Card>

        <Card>
          <CardHeader title="默认与检测" subtitle="实际生效值" icon={<Sparkles size={18} />} />
          <CardBody>
            <KeyValue label="数据目录" mono>
              <span className="path-inline" title={settings.resolved.dataRoot}>
                {settings.resolved.dataRoot}
              </span>
            </KeyValue>
            <KeyValue label="设置文件" mono>
              <span className="path-inline" title={settings.resolved.settingsPath}>
                {settings.resolved.settingsPath}
              </span>
            </KeyValue>
            <KeyValue label="自动检测 ComfyUI">
              {settings.resolved.comfyuiDetected || <span className="muted">未找到</span>}
            </KeyValue>
            <KeyValue label="默认模型根">
              <span className="mono">~/.tela/models</span>
            </KeyValue>
            <KeyValue label="默认输出">
              <span className="mono">~/tela-output</span>
            </KeyValue>
          </CardBody>
          <CardFooter>
            <InlineAlert tone="info">
              模型文件不随应用分发；扫描与分组见「资产」页，缺失的模型可在该页的下载中心安装。
            </InlineAlert>
          </CardFooter>
        </Card>
      </div>
    </div>
  );
}
