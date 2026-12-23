import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ImagePlus, Play, Trash2, Upload } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../../lib/api";
import { basename } from "../../lib/format";
import type { Spec } from "../../lib/types";
import { toast } from "../../stores/toasts";
import { Badge, Button, Input, Modal, Select, Spinner } from "../ui";

const IMAGE_FILTERS = [
  { label: "图片", pattern: "*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.gif" },
];

function errorText(error: unknown): string {
  return error instanceof ApiError ? [error.message, error.detail].filter(Boolean).join("：") : String(error);
}

function suggestName(path: string): string {
  const stem = basename(path).replace(/\.[^.]+$/, "");
  return stem.replace(/[<>:"/\\|?*]+/g, "_").replace(/\s+/g, "_").slice(0, 60) || "refmod";
}

/** F05: create one RefMod job per selected image from the wizard's template. */
export function RefModBatchDialog({
  open,
  onOpenChange,
  spec,
  onQueued,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  spec: Spec;
  onQueued: (count: number) => void;
}) {
  const queryClient = useQueryClient();
  const [items, setItems] = useState<{ path: string; outName: string }[]>([]);
  const [concept, setConcept] = useState(spec.refmod.concept);
  const [dtype, setDtype] = useState(spec.refmod.dtype);
  const [frames, setFrames] = useState(spec.refmod.frames);
  const [picking, setPicking] = useState(false);

  useEffect(() => {
    if (!open) return;
    setConcept(spec.refmod.concept);
    setDtype(spec.refmod.dtype);
    setFrames(spec.refmod.frames);
  }, [open, spec.refmod.concept, spec.refmod.dtype, spec.refmod.frames]);

  const duplicates = useMemo(() => {
    const seen = new Set<string>();
    const dupes = new Set<string>();
    for (const item of items) {
      const key = item.outName.trim().toLowerCase();
      if (!key) continue;
      if (seen.has(key)) dupes.add(key);
      seen.add(key);
    }
    return dupes;
  }, [items]);

  const invalid = items.length === 0 || items.some((item) => !item.outName.trim()) || duplicates.size > 0;

  const addImages = async () => {
    setPicking(true);
    try {
      const picked = await api.pick({ kind: "file", title: "选择一组参考图片", filters: IMAGE_FILTERS });
      if (picked.paths.length === 0) return;
      setItems((current) => {
        const existing = new Set(current.map((item) => item.path));
        const next = [...current];
        for (const path of picked.paths) {
          if (existing.has(path) || next.length >= 50) continue;
          existing.add(path);
          next.push({ path, outName: suggestName(path) });
        }
        return next;
      });
    } catch (error) {
      toast.error("无法打开选择框", errorText(error));
    } finally {
      setPicking(false);
    }
  };

  const submit = useMutation({
    mutationFn: () =>
      api.batchCreateRefMods({
        spec: {
          ...spec,
          refs: [],
          refmod: { ...spec.refmod, concept, dtype, frames },
        },
        items: items.map((item) => ({ path: item.path, outName: item.outName.trim() })),
        overwrite: false,
      }),
    onSuccess: (result) => {
      toast.success(`已加入队列 ${result.count} 个 RefMod 构建任务`);
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
      void queryClient.invalidateQueries({ queryKey: ["refmods"] });
      onOpenChange(false);
      setItems([]);
      onQueued(result.count);
    },
    onError: (error) => toast.error("批量创建失败", errorText(error)),
  });

  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title="批量创建 RefMod"
      description="每张图片生成一个 RefMod。共享概念、精度与帧数；每个文件的输出名可以单独修改。"
      size="lg"
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button
            variant="primary"
            icon={<Play size={14} />}
            disabled={invalid || submit.isPending}
            onClick={() => submit.mutate()}
          >
            {submit.isPending ? "正在入队…" : `创建 ${items.length} 个`}
          </Button>
        </>
      }
    >
      <div className="refmod-batch">
        <div className="row gap-2 wrap">
          <Button
            variant="secondary"
            icon={picking ? <Spinner size={14} /> : <ImagePlus size={14} />}
            onClick={() => void addImages()}
            disabled={picking || items.length >= 50}
          >
            选择图片
          </Button>
          <span className="muted small">已选 {items.length} / 50；同一个输出名不能重复。</span>
          {duplicates.size > 0 && <Badge tone="danger">有重名输出</Badge>}
        </div>

        {items.length > 0 ? (
          <div className="refmod-batch-list">
            {items.map((item, index) => (
              <div key={item.path} className="refmod-batch-row">
                <span className="refmod-batch-source mono small" title={item.path}>
                  {basename(item.path)}
                </span>
                <Input
                  className="mono"
                  value={item.outName}
                  aria-label={`${basename(item.path)} 的输出名`}
                  onChange={(event) => {
                    const value = event.target.value;
                    setItems((current) =>
                      current.map((entry, i) => (i === index ? { ...entry, outName: value } : entry)),
                    );
                  }}
                />
                <Button
                  variant="ghost"
                  size="sm"
                  icon={<Trash2 size={13} />}
                  aria-label={`移除 ${basename(item.path)}`}
                  onClick={() => setItems((current) => current.filter((_, i) => i !== index))}
                />
              </div>
            ))}
          </div>
        ) : (
          <p className="muted small">还没有选择图片。支持一次多选；构建任务会按图片顺序入队。</p>
        )}

        <div className="form-grid-2">
          <label className="field">
            <span className="field-label">concept</span>
            <Input
              value={concept}
              onChange={(event) => setConcept(event.target.value)}
              placeholder="character / object / style…"
            />
          </label>
          <label className="field">
            <span className="field-label">dtype</span>
            <Select value={dtype} onChange={(event) => setDtype(event.target.value)}>
              <option value="f32">f32</option>
              <option value="f16">f16</option>
              <option value="bf16">bf16</option>
            </Select>
          </label>
        </div>
        <label className="field">
          <span className="field-label">frames</span>
          <Input
            type="number"
            min={1}
            max={2000}
            value={frames}
            onChange={(event) => setFrames(Number(event.target.value) || 1)}
          />
          <span className="field-hint">其余字段（描述、保留度、尺寸、mask）沿用向导里的当前设置。</span>
        </label>
      </div>
    </Modal>
  );
}

/** F05: copy external `.safetensors` RefMod files into the primary model root. */
export function RefModImportDialog({
  open,
  onOpenChange,
  onImported,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onImported: (count: number) => void;
}) {
  const queryClient = useQueryClient();
  const [paths, setPaths] = useState<string[]>([]);
  const [overwrite, setOverwrite] = useState(false);
  const [picking, setPicking] = useState(false);

  useEffect(() => {
    if (!open) {
      setPaths([]);
      setOverwrite(false);
    }
  }, [open]);

  const choose = async () => {
    setPicking(true);
    try {
      const picked = await api.pick({
        kind: "file",
        title: "选择外部 RefMod 文件",
        filters: [{ label: "RefMod", pattern: "*.safetensors" }],
      });
      if (picked.paths.length > 0) setPaths(picked.paths.slice(0, 50));
    } catch (error) {
      toast.error("无法打开选择框", errorText(error));
    } finally {
      setPicking(false);
    }
  };

  const submit = useMutation({
    mutationFn: () => api.importRefMods(paths, overwrite),
    onSuccess: (result) => {
      toast.success(`已导入 ${result.count} 个 RefMod`, result.dir);
      void queryClient.invalidateQueries({ queryKey: ["refmods"] });
      onOpenChange(false);
      onImported(result.count);
    },
    onError: (error) => toast.error("导入失败", errorText(error)),
  });

  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title="导入外部 RefMod"
      description="把 tela 生成的 RefMod .safetensors 文件复制进模型根 refmods/；缺少 refmod_meta 头的普通模型文件会被拒绝。"
      size="lg"
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button
            variant="primary"
            icon={<Upload size={14} />}
            disabled={paths.length === 0 || submit.isPending}
            onClick={() => submit.mutate()}
          >
            {submit.isPending ? "正在复制…" : `导入 ${paths.length} 个`}
          </Button>
        </>
      }
    >
      <div className="refmod-import">
        <div className="row gap-2 wrap">
          <Button
            variant="secondary"
            icon={picking ? <Spinner size={14} /> : <Upload size={14} />}
            onClick={() => void choose()}
            disabled={picking}
          >
            选择 .safetensors
          </Button>
          <span className="muted small">一次最多 50 个；同名文件默认拒绝。</span>
        </div>
        {paths.length > 0 && (
          <ul className="refmod-import-list">
            {paths.map((path) => (
              <li key={path} className="mono small">
                {basename(path)}
              </li>
            ))}
          </ul>
        )}
        <label className="check-row">
          <input
            type="checkbox"
            checked={overwrite}
            onChange={(event) => setOverwrite(event.target.checked)}
          />
          <span>覆盖 refmods/ 里的同名文件</span>
        </label>
      </div>
    </Modal>
  );
}
