import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  ArrowRight,
  Boxes,
  CheckCircle2,
  FolderOpen,
  Images,
  Layers,
  Pencil,
  Play,
  Trash2,
  Upload,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../lib/api";
import { bytes } from "../lib/format";
import { useRefModLimits, useRefModPreflight, useRefMods } from "../lib/queries";
import type { RefModSummary, Spec } from "../lib/types";
import { toast } from "../stores/toasts";
import { PathPicker } from "../components/PathPicker";
import { AssetSlots } from "../components/workbench/AssetSlots";
import { RefModBatchDialog, RefModImportDialog } from "../components/refmod/RefModV05Dialogs";
import { CommandPreviewPanel } from "../components/workbench/CommandPreview";
import { IssueList } from "../components/workbench/IssueList";
import {
  Badge,
  Button,
  Card,
  CardBody,
  ConfirmDialog,
  EmptyState,
  IconButton,
  Input,
  Modal,
  Select,
  Spinner,
  Switch,
  Tooltip,
  usePageMeta,
} from "../components/ui";

const STEPS = [
  { title: "参考素材", hint: "选图片或视频，顺序即 --ref 的顺序。" },
  { title: "概念与保留度", hint: "描述这个 RefMod 代表什么，以及贴近参考的程度。" },
  { title: "输出与预检", hint: "写入 refmods/<名字>.safetensors，确认后加入队列。" },
];

const CONCEPTS = ["character", "object", "style", "scene", "motion"];

function suggestName(path: string): string {
  const base = path.split(/[\\/]/).pop() ?? "";
  const stem = base.replace(/\.[^.]+$/, "");
  return stem.replace(/[<>:"/\\|?*]+/g, "_").slice(0, 60) || "refmod";
}

function errorText(error: unknown): string {
  return error instanceof ApiError ? [error.message, error.detail].filter(Boolean).join("：") : String(error);
}

/**
 * `#/tools/refmod` — the RefMod build wizard.
 *
 * Three steps, one page: the material slots, the encoding concept, then the
 * output name with a server-side preflight (target, duplicate check, argv and
 * estimate). The right column manages the RefMods already in the model tree.
 */
export function RefModPage({ onNavigate }: { onNavigate: (hash: string) => void }) {
  usePageMeta("RefMod 构建", "从参考素材生成可复用的参考潜变量");
  const queryClient = useQueryClient();
  const defaults = useQuery({
    queryKey: ["refmod-defaults"],
    queryFn: () => api.defaults("refmod"),
    staleTime: Infinity,
  });
  const limitsQuery = useRefModLimits();
  const listQuery = useRefMods();

  const [spec, setSpec] = useState<Spec | null>(null);
  const [step, setStep] = useState(0);
  const [debounced, setDebounced] = useState<Spec | null>(null);
  const [renaming, setRenaming] = useState<RefModSummary | null>(null);
  const [renameText, setRenameText] = useState("");
  const [pendingDelete, setPendingDelete] = useState<RefModSummary | null>(null);
  const [batchOpen, setBatchOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);

  useEffect(() => {
    if (defaults.data && !spec) setSpec(defaults.data.spec);
  }, [defaults.data, spec]);

  useEffect(() => {
    if (!spec) return;
    const timer = window.setTimeout(() => setDebounced(spec), 350);
    return () => window.clearTimeout(timer);
  }, [spec]);

  const overwrite = spec?.refmod.overwrite ?? false;
  const preflight = useRefModPreflight(debounced, overwrite);
  const result = preflight.data;
  const summary = result?.summary;
  const limits = limitsQuery.data;
  const items = useMemo(() => listQuery.data?.refmods ?? [], [listQuery.data]);

  const update = (mutate: (draft: Spec) => void) => {
    if (!spec) return;
    const next = JSON.parse(JSON.stringify(spec)) as Spec;
    mutate(next);
    setSpec(next);
  };
  const setRefmod = (key: keyof Spec["refmod"], value: unknown) =>
    update((draft) => {
      (draft.refmod as unknown as Record<string, unknown>)[key] = value;
    });

  const onMaterials = (next: Spec) => {
    if (!next.refmod.outName && next.refs.length > 0) {
      next = {
        ...next,
        refmod: { ...next.refmod, outName: suggestName(next.refs[0].path) },
      };
    }
    setSpec(next);
  };

  const create = useMutation({
    mutationFn: () =>
      api.createRefMod(spec as Spec, spec?.refmod.outName || "RefMod", overwrite),
    onSuccess: (data) => {
      toast.success("RefMod 已加入队列", data.target);
      void queryClient.invalidateQueries({ queryKey: ["refmods"] });
      onNavigate("#/queue");
    },
    onError: (error) => toast.error("无法开始构建", errorText(error)),
  });

  const rename = useMutation({
    mutationFn: (payload: { id: string; name: string }) => api.renameRefMod(payload.id, payload.name),
    onSuccess: (data) => {
      setRenaming(null);
      toast.success("已重命名", data.refmod.fileName);
      void queryClient.invalidateQueries({ queryKey: ["refmods"] });
    },
    onError: (error) => toast.error("重命名失败", errorText(error)),
  });

  const remove = useMutation({
    mutationFn: (item: RefModSummary) => api.deleteRefMod(item.id),
    onSuccess: (_data, item) => {
      setPendingDelete(null);
      toast.success("已移入回收站", item.fileName);
      void queryClient.invalidateQueries({ queryKey: ["refmods"] });
      if (spec?.refmod.outName === item.name) {
        setRefmod("outName", "");
      }
    },
    onError: (error) => toast.error("删除失败", errorText(error)),
  });

  const reveal = async (item: RefModSummary) => {
    try {
      await api.reveal(item.path);
    } catch (error) {
      toast.error("无法打开文件夹", errorText(error));
    }
  };

  if (defaults.isError) {
    return (
      <div className="page">
        <EmptyState
          icon={<Layers size={24} />}
          title="RefMod 构建器加载失败"
          description={errorText(defaults.error)}
          actions={
            <Button variant="secondary" onClick={() => void defaults.refetch()}>
              重试
            </Button>
          }
        />
      </div>
    );
  }

  if (!spec) {
    return (
      <div className="page">
        <p className="muted row gap-1">
          <Spinner size={14} /> 正在准备构建器…
        </p>
      </div>
    );
  }

  const canSubmit = Boolean(result && summary?.ok) && !create.isPending;
  const target =
    result?.target ||
    (limits ? `<模型根>/refmods/${spec.refmod.outName || "<名字>"}.safetensors` : "");

  return (
    <div className="page refmod-page">
      <Card>
        <CardBody>
          <div className="workbench-head">
            <span className="row gap-2">
              <Button variant="ghost" size="sm" icon={<ArrowLeft size={14} />} onClick={() => onNavigate("#/tools")}>
                工具
              </Button>
              <h2>
                <Layers size={18} /> RefMod 构建
              </h2>
            </span>
            <span className="row gap-1 wrap">
              <Button variant="secondary" size="sm" icon={<Images size={14} />} onClick={() => setBatchOpen(true)}>
                批量创建
              </Button>
              <Button variant="ghost" size="sm" icon={<Upload size={14} />} onClick={() => setImportOpen(true)}>
                导入 RefMod
              </Button>
              <Badge tone="neutral">写入 {spec.refmod.outName ? `${spec.refmod.outName}.safetensors` : "refmods/…"}</Badge>
              <Button
                variant="primary"
                icon={<Play size={14} />}
                disabled={!canSubmit}
                onClick={() => create.mutate()}
              >
                {create.isPending ? "正在加入队列…" : "开始构建"}
              </Button>
            </span>
          </div>
          <p className="muted small">
            把参考素材预编码成 <code className="mono">.safetensors</code> 潜变量模块，之后在生成页用{" "}
            <code className="mono">--refmod</code> 复用。构建本身是一次串行队列任务，产物直接写入模型根的{" "}
            <code className="mono">refmods/</code>。
          </p>
        </CardBody>
      </Card>

      <div className="refmod-body">
        <Card className="refmod-main">
          <CardBody>
            <div className="refmod-steps" role="tablist" aria-label="RefMod 构建步骤">
              {STEPS.map((item, index) => (
                <button
                  key={item.title}
                  type="button"
                  role="tab"
                  aria-selected={step === index}
                  className={`refmod-step${step === index ? " is-active" : ""}${index < step ? " is-done" : ""}`}
                  onClick={() => setStep(index)}
                >
                  <span className="refmod-step-index">{index < step ? <CheckCircle2 size={13} /> : index + 1}</span>
                  <span>
                    <strong>{item.title}</strong>
                    <small>{item.hint}</small>
                  </span>
                </button>
              ))}
            </div>

            {step === 0 && (
              <div className="refmod-step-body">
                <AssetSlots
                  spec={spec}
                  onChange={onMaterials}
                  inputs={["refs"]}
                  modeLabel="RefMod 构建"
                  getLatestSpec={() => spec ?? undefined}
                  variant="block"
                  title="参考素材"
                  pickTitle="选择 RefMod 参考素材"
                  emptyHint="添加一张人物 / 物体 / 场景图片，或一段视频。视频会按帧采样；音频不参与视觉编码。"
                  note="图片与视频的顺序即 --ref 的顺序；引擎会为每个参考生成一份潜变量。"
                />
              </div>
            )}

            {step === 1 && (
              <div className="refmod-step-body">
                <div className="form-grid-2">
                  <label className="field" data-field="refmod.concept">
                    <span className="field-label">概念（concept）</span>
                    <Input
                      list="refmod-concepts"
                      value={spec.refmod.concept}
                      onChange={(event) => setRefmod("concept", event.target.value)}
                      placeholder="character / object / style…"
                      maxLength={limits?.maxConcept ?? 64}
                    />
                    <datalist id="refmod-concepts">
                      {CONCEPTS.map((value) => (
                        <option key={value} value={value} />
                      ))}
                    </datalist>
                    <span className="field-hint">写入文件元数据，便于以后检索；可留空。</span>
                  </label>
                  <label className="field" data-field="refmod.dtype">
                    <span className="field-label">dtype</span>
                    <Select value={spec.refmod.dtype} onChange={(event) => setRefmod("dtype", event.target.value)}>
                      {(limits?.dtypes ?? ["f32", "f16", "bf16"]).map((value) => (
                        <option key={value} value={value}>
                          {value}
                          {value === "f32" ? "（默认，最精确）" : value === "f16" ? "（体积减半）" : ""}
                        </option>
                      ))}
                    </Select>
                    <span className="field-hint">f16 / bf16 约为 f32 的一半体积。</span>
                  </label>
                </div>

                <label className="field" data-field="refmod.description">
                  <span className="field-label">描述（description）</span>
                  <textarea
                    className="textarea"
                    rows={4}
                    value={spec.refmod.description}
                    maxLength={limits?.maxDescription ?? 1000}
                    onChange={(event) => setRefmod("description", event.target.value)}
                    placeholder="这个参考是什么：人物外观、材质、镜头风格…"
                  />
                  <span className="field-hint">
                    {spec.refmod.description.length} / {limits?.maxDescription ?? 1000} 字，写入元数据，可留空。
                  </span>
                </label>

                <div className="field" data-field="refmod.retention">
                  <div className="field-head">
                    <span className="field-label">保留度（retention）</span>
                    <span className="mono small">{spec.refmod.retention.toFixed(2)}</span>
                  </div>
                  <input
                    className="refmod-range"
                    type="range"
                    min={0}
                    max={1}
                    step={0.05}
                    value={spec.refmod.retention}
                    onChange={(event) => setRefmod("retention", Number(event.target.value))}
                    aria-label="保留度"
                  />
                  <span className="field-hint">越高越贴近参考素材；越低越容易接受新提示词，默认 0.80。</span>
                </div>

                <div className="form-grid-2">
                  <label className="field" data-field="refmod.size">
                    <span className="field-label">参考尺寸（--size）</span>
                    <Input
                      value={spec.refmod.size}
                      onChange={(event) => setRefmod("size", event.target.value)}
                      placeholder="0.25mp 或 512x512（留空由引擎决定）"
                      spellCheck={false}
                      className="mono"
                    />
                  </label>
                  <label className="field" data-field="refmod.frames">
                    <span className="field-label">采样帧数（--frames）</span>
                    <Input
                      type="number"
                      min={0}
                      max={limits?.maxFrames ?? 2000}
                      value={spec.refmod.frames}
                      onChange={(event) => setRefmod("frames", Number(event.target.value) || 0)}
                    />
                    <span className="field-hint">0 = 由引擎决定。</span>
                  </label>
                  <label className="field" data-field="refmod.maxSeconds">
                    <span className="field-label">最大秒数（--max-seconds）</span>
                    <Input
                      type="number"
                      min={0}
                      max={limits?.maxSeconds ?? 600}
                      value={spec.refmod.maxSeconds}
                      onChange={(event) => setRefmod("maxSeconds", Number(event.target.value) || 0)}
                    />
                    <span className="field-hint">0 = 不限制；视频参考会按此截取。</span>
                  </label>
                  <label className="field" data-field="refmod.mask">
                    <span className="field-label">mask（可选）</span>
                    <PathPicker
                      value={spec.refmod.mask}
                      onChange={(value) => setRefmod("mask", value)}
                      kind="file"
                      title="选择 mask 图片"
                      placeholder="留空不使用 mask"
                      filters={[{ label: "图片", pattern: "*.png;*.jpg;*.jpeg;*.webp;*.bmp" }]}
                    />
                  </label>
                </div>
              </div>
            )}

            {step === 2 && (
              <div className="refmod-step-body">
                <label className="field" data-field="refmod.outName">
                  <span className="field-label">输出文件名</span>
                  <Input
                    value={spec.refmod.outName}
                    onChange={(event) => setRefmod("outName", event.target.value)}
                    placeholder="例如 my_character"
                    spellCheck={false}
                    className="mono"
                  />
                  <span className="field-hint">
                    最终路径：<code className="mono">{target || "—"}</code>
                  </span>
                </label>

                {result?.exists && (
                  <div className="refmod-target-warning">
                    <p className="warn-text small row gap-1">
                      同名文件已存在；勾选覆盖后会替换它。
                    </p>
                    <Switch
                      checked={overwrite}
                      onCheckedChange={(value) => setRefmod("overwrite", value)}
                      label="覆盖同名文件"
                      description="覆盖不可撤销（旧文件不会进回收站）。"
                    />
                  </div>
                )}

                {result && (
                  <div className="refmod-estimate">
                    <span>
                      预计产物 <strong>{bytes(result.buildEstimate.sizeBytes)}</strong>
                    </span>
                    <span>预计耗时 <strong>{result.buildEstimate.seconds.toFixed(1)} s</strong></span>
                    <span className="muted small">{result.buildEstimate.note}</span>
                  </div>
                )}

                <div className="form-block">
                  <div className="form-block-head">
                    <h4>预检</h4>
                    {preflight.isFetching && <span className="muted small row gap-1"><Spinner size={12} /> 校验中…</span>}
                    {summary && (
                      <Badge tone={summary.ok ? "success" : "danger"}>
                        {summary.ok ? "可以构建" : `${summary.block} 项阻断`}
                      </Badge>
                    )}
                  </div>
                  {preflight.isError ? (
                    <p className="danger-text small">{errorText(preflight.error)}</p>
                  ) : (
                    <IssueList
                      issues={result?.issues ?? []}
                      onNavigate={onNavigate}
                      compact
                    />
                  )}
                </div>

                <div className="form-block">
                  <div className="form-block-head">
                    <h4>命令预览</h4>
                    <span className="muted small">与队列中的实际命令一致</span>
                  </div>
                  <CommandPreviewPanel result={result} loading={preflight.isFetching} spec={spec} />
                </div>
              </div>
            )}

            <div className="refmod-actions">
              <Button
                variant="secondary"
                icon={<ArrowLeft size={14} />}
                disabled={step === 0}
                onClick={() => setStep((value) => Math.max(0, value - 1))}
              >
                上一步
              </Button>
              <span className="spacer" />
              {step < STEPS.length - 1 ? (
                <Button variant="secondary" onClick={() => setStep((value) => Math.min(STEPS.length - 1, value + 1))}>
                  下一步 <ArrowRight size={14} />
                </Button>
              ) : (
                <Button
                  variant="primary"
                  icon={<Play size={14} />}
                  disabled={!canSubmit}
                  onClick={() => create.mutate()}
                >
                  {create.isPending ? "正在加入队列…" : "开始构建"}
                </Button>
              )}
            </div>
          </CardBody>
        </Card>

        <Card className="refmod-side">
          <CardBody>
            <div className="form-block">
              <div className="form-block-head">
                <h4>已有 RefMod</h4>
                <span className="muted small">{items.length}</span>
              </div>
              {listQuery.isLoading && (
                <p className="muted row gap-1">
                  <Spinner size={14} /> 正在读取…
                </p>
              )}
              {listQuery.isError && (
                <p className="danger-text small">{errorText(listQuery.error)}</p>
              )}
              {listQuery.isSuccess && items.length === 0 && (
                <EmptyState
                  compact
                  icon={<Boxes size={22} />}
                  title="还没有 RefMod"
                  description="完成左侧三步后，构建产物会出现在这里。"
                />
              )}
              {items.length > 0 && (
                <ul className="refmod-list">
                  {items.map((item) => (
                    <li key={item.id} className="refmod-item">
                      <div className="refmod-item-head">
                        <Layers size={14} />
                        <strong className="truncate" title={item.fileName}>
                          {item.title || item.name}
                        </strong>
                        <span className="spacer" />
                        {item.dtype && <Badge tone="neutral">{item.dtype}</Badge>}
                        {!item.readable && (
                          <Tooltip content="文件里没有 refmod_meta，可能是外部导入或旧版本生成的。">
                            <Badge tone="warn">无元数据</Badge>
                          </Tooltip>
                        )}
                      </div>
                      {(item.concept || item.source) && (
                        <div className="refmod-item-meta muted small">
                          {item.concept && <span>{item.concept}</span>}
                          {item.source && <span>来源 {item.source}</span>}
                          <span>{bytes(item.sizeBytes)}</span>
                        </div>
                      )}
                      {item.description && <p className="refmod-item-desc muted small">{item.description}</p>}
                      <div className="row gap-1 refmod-item-actions">
                        <Button variant="ghost" size="sm" onClick={() => void reveal(item)}>
                          <FolderOpen size={13} /> 位置
                        </Button>
                        <IconButton
                          label={`重命名 ${item.name}`}
                          onClick={() => {
                            setRenaming(item);
                            setRenameText(item.name);
                          }}
                        >
                          <Pencil size={13} />
                        </IconButton>
                        <IconButton label={`删除 ${item.name}`} tone="danger" onClick={() => setPendingDelete(item)}>
                          <Trash2 size={13} />
                        </IconButton>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="form-block">
              <div className="form-block-head">
                <h4>怎么用</h4>
              </div>
              <p className="muted small">
                构建完成后回到{" "}
                <button type="button" className="link-btn" onClick={() => onNavigate("#/generate")}>
                  生成工作台
                </button>
                ，在「RefMod」里挂载并设置 strength / copies。Viggle Remake 可以直接用它替代 sheet。
              </p>
              <p className="muted small">
                本页也支持外部文件：把 <code className="mono">.safetensors</code> 放进模型根的{" "}
                <code className="mono">refmods/</code> 后重新打开即可看到。
              </p>
            </div>
          </CardBody>
        </Card>
      </div>

      <Modal
        open={renaming !== null}
        onOpenChange={(open) => {
          if (!open) setRenaming(null);
        }}
        title="重命名 RefMod"
        description="只改文件名；已引用它的配方 / 草稿需要重新选择。"
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setRenaming(null)}>
              取消
            </Button>
            <Button
              variant="primary"
              disabled={!renameText.trim() || rename.isPending}
              onClick={() => {
                if (renaming) rename.mutate({ id: renaming.id, name: renameText.trim() });
              }}
            >
              保存
            </Button>
          </>
        }
      >
        <label className="field">
          <span className="field-label">新名称</span>
          <Input
            autoFocus
            value={renameText}
            className="mono"
            onChange={(event) => setRenameText(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && renaming && renameText.trim()) {
                rename.mutate({ id: renaming.id, name: renameText.trim() });
              }
            }}
          />
          <span className="field-hint">不需要写 .safetensors 扩展名。</span>
        </label>
      </Modal>

      <RefModBatchDialog
        open={batchOpen}
        onOpenChange={setBatchOpen}
        spec={spec}
        onQueued={() => onNavigate("#/queue")}
      />
      <RefModImportDialog
        open={importOpen}
        onOpenChange={setImportOpen}
        onImported={() => void listQuery.refetch()}
      />

      <ConfirmDialog
        open={pendingDelete !== null}
        onOpenChange={(open) => {
          if (!open) setPendingDelete(null);
        }}
        title="删除 RefMod"
        description={`将把「${pendingDelete?.fileName ?? ""}」移入回收站。已引用它的配方 / 草稿可能因此失效。`}
        confirmLabel="移入回收站"
        tone="danger"
        loading={remove.isPending}
        onConfirm={() => {
          if (pendingDelete) remove.mutate(pendingDelete);
        }}
      />
    </div>
  );
}
