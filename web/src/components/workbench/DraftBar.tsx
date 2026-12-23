import { ChevronDown, FilePlus2, Save, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "../../lib/api";
import type { Spec } from "../../lib/types";
import { DRAFT_ID_RE } from "../../lib/spec";
import { useDrafts } from "../../lib/queries";
import { useWorkbench } from "../../stores/workbench";
import { toast } from "../../stores/toasts";
import { Button, ConfirmDialog, IconButton, Input, Modal, Select, Tooltip } from "../ui";
import { relativeTime } from "../../lib/format";

export function DraftBar({
  spec,
  onLoad,
  onNew,
}: {
  spec: Spec;
  onLoad: (id: string) => void;
  onNew: () => void;
}) {
  const queryClient = useQueryClient();
  const draftsQuery = useDrafts();
  const draftId = useWorkbench((state) => state.draftId);
  const title = useWorkbench((state) => state.title);
  const dirty = useWorkbench((state) => state.dirty);
  const saving = useWorkbench((state) => state.saving);
  const savedAt = useWorkbench((state) => state.savedAt);
  const markSaved = useWorkbench((state) => state.markSaved);
  const setSaving = useWorkbench((state) => state.setSaving);

  const [saveAsOpen, setSaveAsOpen] = useState(false);
  const [newId, setNewId] = useState("");
  const [newTitle, setNewTitle] = useState("");
  const [deleteOpen, setDeleteOpen] = useState(false);

  const saveAs = useMutation({
    mutationFn: (payload: { id: string; title: string }) => api.saveDraft(payload.id, spec, payload.title),
    onSuccess: (result) => {
      markSaved(result.draft);
      setSaveAsOpen(false);
      toast.success("草稿已保存", result.draft.title);
      void queryClient.invalidateQueries({ queryKey: ["drafts"] });
    },
    onError: (error) => toast.error("保存失败", error instanceof ApiError ? error.message : String(error)),
  });

  const remove = useMutation({
    mutationFn: (id: string) => api.deleteDraft(id),
    onSuccess: () => {
      setDeleteOpen(false);
      toast.success("草稿已删除");
      void queryClient.invalidateQueries({ queryKey: ["drafts"] });
      onNew();
    },
    onError: (error) => toast.error("删除失败", error instanceof ApiError ? error.message : String(error)),
  });

  const saveNow = useMutation({
    mutationFn: () => {
      setSaving(true);
      return api.saveDraft(draftId, spec, title);
    },
    onSuccess: (result) => {
      markSaved(result.draft);
      void queryClient.invalidateQueries({ queryKey: ["drafts"] });
    },
    onError: (error) => {
      setSaving(false);
      toast.error("保存失败", error instanceof ApiError ? error.message : String(error));
    },
  });

  // Ctrl+S saves the current draft. The listener lives here (not in App) so it
  // exists only while the workbench is mounted; `draftId`/`spec`/`title` stay
  // current without re-binding on every keystroke via a ref.
  const saveRef = useRef(saveNow.mutate);
  saveRef.current = saveNow.mutate;
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "s") return;
      // Let the browser/WebView handle nothing here: an unhandled Ctrl+S in a
      // WebView can open a "save page" dialog, which is never what the user
      // wants from a desktop workbench.
      event.preventDefault();
      saveRef.current();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  // 局部重绘 is edited on its own tool page, so an `inpaint` draft has no
  // workbench form that could represent it; keep it out of the switch list.
  const drafts = (draftsQuery.data?.drafts ?? []).filter((item) => item.mode !== "inpaint");

  return (
    <>
      <div className="draft-bar">
        <Select
          value={draftId}
          onChange={(event) => onLoad(event.target.value)}
          aria-label="切换草稿"
          className="draft-select"
        >
          {drafts.some((item) => item.id === draftId) ? null : <option value={draftId}>{title}（未保存）</option>}
          {drafts.map((item) => (
            <option key={item.id} value={item.id}>
              {item.title} · {item.mode || "—"}
            </option>
          ))}
        </Select>

        <span className="draft-status">
          {saving ? (
            "保存中…"
          ) : dirty ? (
            <span className="warn-text">未保存的改动</span>
          ) : savedAt ? (
            `已保存 · ${relativeTime(savedAt)}`
          ) : (
            "尚未保存"
          )}
        </span>

        <span className="spacer" />

        <Tooltip content="保存到当前草稿（Ctrl+S）">
          <span>
            <Button
              variant="ghost"
              size="sm"
              icon={<Save size={13} />}
              loading={saveNow.isPending}
              onClick={() => saveNow.mutate()}
            >
              保存
            </Button>
          </span>
        </Tooltip>
        <Button
          variant="ghost"
          size="sm"
          icon={<FilePlus2 size={13} />}
          onClick={() => {
            setNewId("");
            setNewTitle(title);
            setSaveAsOpen(true);
          }}
        >
          另存为
        </Button>
        <IconButton
          label="删除当前草稿"
          tone="danger"
          onClick={() => setDeleteOpen(true)}
          disabled={!drafts.some((item) => item.id === draftId)}
        >
          <Trash2 size={13} />
        </IconButton>
      </div>

      <Modal
        open={saveAsOpen}
        onOpenChange={setSaveAsOpen}
        title="另存为新草稿"
        description="草稿标识只能包含小写字母、数字、点、下划线与短横线。"
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setSaveAsOpen(false)}>
              取消
            </Button>
            <Button
              variant="primary"
              loading={saveAs.isPending}
              disabled={!DRAFT_ID_RE.test(newId)}
              onClick={() => saveAs.mutate({ id: newId, title: newTitle })}
            >
              保存
            </Button>
          </>
        }
      >
        <label className="field">
          <span className="field-label">标识</span>
          <Input value={newId} onChange={(event) => setNewId(event.target.value.trim())} placeholder="night-car" spellCheck={false} className="mono" />
          {!DRAFT_ID_RE.test(newId) && newId ? <span className="field-error">格式不合法</span> : null}
        </label>
        <label className="field">
          <span className="field-label">标题</span>
          <Input value={newTitle} onChange={(event) => setNewTitle(event.target.value)} placeholder="主草稿" />
        </label>
      </Modal>

      <ConfirmDialog
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        title="删除草稿"
        description={`将删除「${title}」。素材与输出文件不受影响。`}
        confirmLabel="删除"
        tone="danger"
        loading={remove.isPending}
        onConfirm={() => remove.mutate(draftId)}
      />
    </>
  );
}

export function DraftHint() {
  return (
    <span className="row gap-1 muted small">
      <ChevronDown size={12} />
      草稿自动保存到 <code className="mono">config/specs/</code>
    </span>
  );
}
