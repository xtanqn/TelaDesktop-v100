import { Bookmark, Save } from "lucide-react";
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "../../lib/api";
import { usePresets } from "../../lib/queries";
import { DRAFT_ID_RE } from "../../lib/spec";
import type { Preset, Spec } from "../../lib/types";
import { useWorkbench } from "../../stores/workbench";
import { toast } from "../../stores/toasts";
import { Badge, Button, Input, Modal, Spinner } from "../ui";

/**
 * Put a preset into the workbench.
 *
 * There is deliberately no mode switch here: presets from the backend are
 * normalized by `prepare_spec`, so `preset.spec` is a complete, renderable spec
 * carrying its own `mode`, and the workbench adopts that mode on its next render.
 * Calling `switchMode` first would fetch mode defaults and overwrite exactly the
 * parameters the preset is meant to restore.
 */
export function applyPreset(preset: Preset): void {
  useWorkbench.getState().setSpec(preset.spec);
}

/**
 * Whether a preset id may be saved from the UI.
 *
 * The backend already rejects built-in ids with `PRESET_BUILTIN_READONLY`, but
 * `DRAFT_ID_RE` happens to accept `example:t2v`, so mirroring the rule here keeps
 * the confirm button disabled instead of letting the user click and then get a
 * 409.
 */
export function isSettablePresetId(id: string): boolean {
  return DRAFT_ID_RE.test(id) && !id.startsWith("example:");
}

/**
 * Compact preset picker for the workbench header: one button, one dialog listing
 * built-in examples first and the user's own presets after, plus a second dialog
 * that saves the current workbench parameters as a new preset. Loading a preset
 * overwrites the current workbench parameters, hence the description.
 */
export function PresetMenu({ spec, title }: { spec: Spec; title?: string }) {
  const queryClient = useQueryClient();
  const presetsQuery = usePresets();
  const [open, setOpen] = useState(false);
  const [saveOpen, setSaveOpen] = useState(false);
  const [newId, setNewId] = useState("");
  const [newTitle, setNewTitle] = useState("");
  const presets = presetsQuery.data ?? [];
  const groups = [
    { title: "内置示例", items: presets.filter((preset) => preset.builtin) },
    { title: "我的配方", items: presets.filter((preset) => !preset.builtin) },
  ];

  const save = useMutation({
    mutationFn: (payload: { id: string; title: string }) => api.savePreset({ ...payload, spec }),
    onSuccess: (result) => {
      setSaveOpen(false);
      setOpen(false);
      toast.success("配方已保存", result.preset.title);
      void queryClient.invalidateQueries({ queryKey: ["presets"] });
    },
    onError: (error) => toast.error("保存配方失败", error instanceof ApiError ? error.message : String(error)),
  });

  const idValid = isSettablePresetId(newId);
  const idBuiltin = newId.startsWith("example:");

  return (
    <>
      <Button variant="ghost" size="sm" icon={<Bookmark size={13} />} onClick={() => setOpen(true)}>
        配方
      </Button>
      <Modal
        open={open}
        onOpenChange={setOpen}
        title="配方与示例"
        description="加载后会覆盖当前工作台参数；先保存草稿可以随时切回。"
        size="md"
        footer={
          <Button
            variant="secondary"
            icon={<Save size={13} />}
            onClick={() => {
              setNewId("");
              setNewTitle(title?.trim() || spec.mode);
              setSaveOpen(true);
            }}
          >
            保存当前参数
          </Button>
        }
      >
        {presetsQuery.isLoading && (
          <p className="muted row gap-1">
            <Spinner size={13} /> 读取中…
          </p>
        )}
        {presetsQuery.isError && <p className="warn-text">配方读取失败</p>}
        {groups.map((group) => (
          <section key={group.title} className="form-block">
            <div className="form-block-head">
              <h4>{group.title}</h4>
              <span className="muted small">{group.items.length}</span>
            </div>
            {group.items.length === 0 && <p className="muted small">暂无</p>}
            {group.items.length > 0 && (
              <div className="checklist">
                {group.items.map((preset) => (
                  <button
                    key={preset.id}
                    type="button"
                    className="checklist-item"
                    onClick={() => {
                      applyPreset(preset);
                      setOpen(false);
                    }}
                  >
                    <Bookmark size={14} className="checklist-mark" aria-hidden />
                    <span className="checklist-text">
                      <span className="checklist-title">{preset.title}</span>
                      <span className="checklist-desc">{preset.description || preset.mode}</span>
                    </span>
                    <span className="row gap-1 checklist-action">
                      <Badge tone="neutral">{preset.mode}</Badge>
                      {preset.builtin && <Badge tone="accent">只读</Badge>}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </section>
        ))}
      </Modal>

      <Modal
        open={saveOpen}
        onOpenChange={setSaveOpen}
        title="保存当前参数为配方"
        description="配方保存的是归一化后的完整 Spec，加载即可继续编辑或直接出片。标识只能包含小写字母、数字、点、下划线与短横线，且不能以 example: 开头。"
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setSaveOpen(false)}>
              取消
            </Button>
            <Button
              variant="primary"
              loading={save.isPending}
              disabled={!idValid}
              onClick={() => save.mutate({ id: newId, title: newTitle })}
            >
              保存
            </Button>
          </>
        }
      >
        <label className="field">
          <span className="field-label">标识</span>
          <Input
            value={newId}
            onChange={(event) => setNewId(event.target.value.trim())}
            placeholder="my-look"
            spellCheck={false}
            className="mono"
          />
          {newId && idBuiltin ? (
            <span className="field-error">不能使用 example: 开头的内置标识</span>
          ) : newId && !idValid ? (
            <span className="field-error">格式不合法</span>
          ) : null}
        </label>
        <label className="field">
          <span className="field-label">标题</span>
          <Input
            value={newTitle}
            onChange={(event) => setNewTitle(event.target.value)}
            placeholder={spec.mode}
          />
        </label>
        <p className="muted small">
          当前模式：<code className="mono">{spec.mode}</code>
        </p>
      </Modal>
    </>
  );
}
