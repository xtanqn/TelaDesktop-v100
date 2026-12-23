import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Bookmark, FolderCog, Play, Trash2 } from "lucide-react";
import { useState } from "react";
import { api, ApiError } from "../lib/api";
import { usePresets } from "../lib/queries";
import { MODE_EXAMPLE_ID } from "../lib/spec";
import type { Preset } from "../lib/types";
import { toast } from "../stores/toasts";
import {
  Badge,
  Button,
  Card,
  CardBody,
  ConfirmDialog,
  EmptyState,
  IconButton,
  Spinner,
  usePageMeta,
} from "../components/ui";
import { applyPreset } from "../components/workbench/PresetMenu";

/**
 * `#/presets` — the preset library. Built-in examples are read-only; user
 * presets can be loaded or deleted. Loading writes the spec into the workbench
 * store and then navigates there, the same way the library page reproduces a
 * render.
 */
export function PresetsPage({ onNavigate }: { onNavigate: (hash: string) => void }) {
  usePageMeta("配方库", "内置示例与我的配方，一键载入工作台");
  const queryClient = useQueryClient();
  const presetsQuery = usePresets();
  const [pendingDelete, setPendingDelete] = useState<Preset | null>(null);

  const remove = useMutation({
    mutationFn: (preset: Preset) => api.deletePreset(preset.id),
    onSuccess: (_result, preset) => {
      setPendingDelete(null);
      toast.success("配方已删除", preset.title);
      void queryClient.invalidateQueries({ queryKey: ["presets"] });
    },
    onError: (error) => toast.error("删除失败", error instanceof ApiError ? error.message : String(error)),
  });

  const load = (preset: Preset) => {
    applyPreset(preset);
    toast.success("已载入工作台", preset.title);
    onNavigate("#/generate");
  };

  const presets = presetsQuery.data ?? [];
  const builtins = presets.filter((preset) => preset.builtin);
  const mine = presets.filter((preset) => !preset.builtin);

  const renderRow = (preset: Preset) => {
    // Built-ins mirror a mode's recommended defaults, so flag which ones the
    // workbench can also restore from the mode header ("载入示例").
    const isModeExample = Object.values(MODE_EXAMPLE_ID).includes(preset.id);
    return (
      <li key={preset.id} className="checklist-item">
        <Bookmark size={14} className="checklist-mark" aria-hidden />
        <span className="checklist-text">
          <span className="checklist-title">{preset.title}</span>
          <span className="checklist-desc">{preset.description || "无说明"}</span>
        </span>
        <span className="row gap-1 checklist-action">
          <Badge tone="neutral">{preset.mode || "—"}</Badge>
          {preset.builtin ? (
            <Badge tone="accent">只读</Badge>
          ) : (
            <Badge tone="info">我的配方</Badge>
          )}
          {isModeExample && <Badge tone="neutral">模式示例</Badge>}
          <Button variant="secondary" size="sm" icon={<Play size={13} />} onClick={() => load(preset)}>
            加载
          </Button>
          {!preset.builtin && (
            <IconButton label={`删除配方 ${preset.title}`} tone="danger" onClick={() => setPendingDelete(preset)}>
              <Trash2 size={13} />
            </IconButton>
          )}
        </span>
      </li>
    );
  };

  return (
    <div className="page">
      <Card>
        <CardBody>
          <div className="workbench-head">
            <div>
              <h2>配方库</h2>
              <p className="muted small">
                内置示例是各模式的推荐参数，只读；我的配方保存的是完整 Spec，加载即可继续编辑或直接出片。
              </p>
            </div>
            <span className="row gap-2 wrap">
              <Badge tone="neutral">内置 {builtins.length}</Badge>
              <Badge tone="neutral">我的 {mine.length}</Badge>
              <Button variant="ghost" size="sm" icon={<FolderCog size={13} />} onClick={() => onNavigate("#/generate")}>
                打开工作台
              </Button>
            </span>
          </div>
        </CardBody>
      </Card>

      {presetsQuery.isLoading && (
        <p className="muted row gap-1">
          <Spinner size={14} /> 正在读取配方…
        </p>
      )}

      {presetsQuery.isError && (
        <Card>
          <CardBody>
            <EmptyState
              icon={<Bookmark size={26} />}
              title="配方读取失败"
              description={
                presetsQuery.error instanceof ApiError ? presetsQuery.error.message : String(presetsQuery.error)
              }
              actions={
                <Button variant="secondary" onClick={() => void presetsQuery.refetch()}>
                  重试
                </Button>
              }
            />
          </CardBody>
        </Card>
      )}

      {presetsQuery.isSuccess && presets.length === 0 && (
        <Card>
          <CardBody>
            <EmptyState
              icon={<Bookmark size={26} />}
              title="还没有配方"
              description="内置示例应该总是存在；如果这里为空，说明本地服务没有返回内置配方。"
              actions={
                <Button variant="secondary" onClick={() => void presetsQuery.refetch()}>
                  重新读取
                </Button>
              }
            />
          </CardBody>
        </Card>
      )}

      {presetsQuery.isSuccess && presets.length > 0 && (
        <>
          <Card>
            <CardBody>
              <div className="form-block">
                <div className="form-block-head">
                  <h4>内置示例</h4>
                  <span className="muted small">{builtins.length}</span>
                </div>
                {builtins.length === 0 ? (
                  <p className="muted small">暂无</p>
                ) : (
                  <ul className="checklist">{builtins.map(renderRow)}</ul>
                )}
              </div>
            </CardBody>
          </Card>

          <Card>
            <CardBody>
              <div className="form-block">
                <div className="form-block-head">
                  <h4>我的配方</h4>
                  <span className="muted small">{mine.length}</span>
                </div>
                {mine.length === 0 ? (
                  <p className="muted small">
                    还没有保存配方。在工作台用「配方 → 保存当前参数」创建配方；配方保存在本地{" "}
                    <code className="mono">config/presets/</code>。
                  </p>
                ) : (
                  <ul className="checklist">{mine.map(renderRow)}</ul>
                )}
              </div>
            </CardBody>
          </Card>
        </>
      )}

      <ConfirmDialog
        open={pendingDelete !== null}
        onOpenChange={(open) => {
          if (!open) setPendingDelete(null);
        }}
        title="删除配方"
        description={`将删除「${pendingDelete?.title ?? ""}」。草稿、任务与产物不受影响。`}
        confirmLabel="删除"
        tone="danger"
        loading={remove.isPending}
        onConfirm={() => {
          if (pendingDelete) remove.mutate(pendingDelete);
        }}
      />
    </div>
  );
}
