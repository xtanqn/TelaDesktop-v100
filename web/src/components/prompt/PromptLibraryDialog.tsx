import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  BookMarked,
  Download,
  Pencil,
  Plus,
  Search,
  Trash2,
  Upload,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../../lib/api";
import { usePromptLibrary } from "../../lib/queries";
import type { PromptSnippet } from "../../lib/types";
import { toast } from "../../stores/toasts";
import {
  Badge,
  Button,
  ConfirmDialog,
  CopyButton,
  Input,
  Modal,
  Spinner,
} from "../ui";

const JSON_FILTERS = [{ label: "JSON", pattern: "*.json" }];

function errorText(error: unknown): string {
  return error instanceof ApiError ? [error.message, error.detail].filter(Boolean).join("：") : String(error);
}

function defaultTitle(text: string): string {
  const first = text.split(/\r?\n/).map((line) => line.trim()).find(Boolean) ?? "";
  return first.slice(0, 60).replace(/^[#*\-\s]+/, "") || "未命名片段";
}

function splitTags(value: string): string[] {
  return value
    .split(/[,，\s]+/)
    .map((tag) => tag.replace(/^#/, "").trim())
    .filter(Boolean);
}

/**
 * Prompt library dialog (C07).
 *
 * A snippet is only title + text + tags: inserting it replaces or appends the
 * prompt text and never touches sampling / output parameters. Built-ins come
 * from `app/promptlib.py` and are read-only.
 */
export function PromptLibraryDialog({
  open,
  onOpenChange,
  currentText,
  onInsert,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  currentText: string;
  onInsert: (text: string, mode: "append" | "replace") => void;
}) {
  const queryClient = useQueryClient();
  const library = usePromptLibrary(open);
  const prompts = useMemo(() => library.data?.prompts ?? [], [library.data]);
  const tags = useMemo(() => library.data?.tags ?? [], [library.data]);

  const [search, setSearch] = useState("");
  const [activeTag, setActiveTag] = useState("");
  const [selectedId, setSelectedId] = useState("");
  const [insertMode, setInsertMode] = useState<"append" | "replace">("append");
  const [title, setTitle] = useState("");
  const [tagText, setTagText] = useState("");
  const [draftText, setDraftText] = useState("");
  const [editingId, setEditingId] = useState("");
  const [editorOpen, setEditorOpen] = useState(false);
  const [pendingDelete, setPendingDelete] = useState<PromptSnippet | null>(null);

  const filtered = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return prompts.filter((item) => {
      if (activeTag && !item.tags.some((tag) => tag.toLowerCase() === activeTag.toLowerCase())) return false;
      if (!needle) return true;
      return (
        item.title.toLowerCase().includes(needle) ||
        item.text.toLowerCase().includes(needle) ||
        item.tags.some((tag) => tag.toLowerCase().includes(needle))
      );
    });
  }, [activeTag, prompts, search]);

  const selected = filtered.find((item) => item.id === selectedId) ?? filtered[0] ?? null;

  useEffect(() => {
    if (!open) return;
    if (selectedId && filtered.some((item) => item.id === selectedId)) return;
    setSelectedId(filtered[0]?.id ?? "");
  }, [filtered, open, selectedId]);

  useEffect(() => {
    if (!open) {
      setEditorOpen(false);
      setEditingId("");
      setPendingDelete(null);
    }
  }, [open]);

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["prompt-library"] });

  const save = useMutation({
    mutationFn: () =>
      api.savePrompt({
        id: editingId || undefined,
        title: title.trim() || defaultTitle(draftText),
        text: draftText,
        tags: splitTags(tagText),
      }),
    onSuccess: (data) => {
      toast.success(editingId ? "已更新提示词" : "已保存到提示词库", data.prompt.title);
      setSelectedId(data.prompt.id);
      setTitle("");
      setTagText("");
      setDraftText("");
      setEditingId("");
      setEditorOpen(false);
      void invalidate();
    },
    onError: (error) => toast.error("保存失败", errorText(error)),
  });

  const remove = useMutation({
    mutationFn: (item: PromptSnippet) => api.deletePrompt(item.id),
    onSuccess: (_data, item) => {
      setPendingDelete(null);
      toast.success("已删除提示词", item.title);
      if (selectedId === item.id) setSelectedId("");
      if (editingId === item.id) {
        setEditingId("");
        setEditorOpen(false);
      }
      void invalidate();
    },
    onError: (error) => toast.error("删除失败", errorText(error)),
  });

  const saveCurrent = () => {
    setEditingId("");
    setTitle("");
    setTagText("");
    setDraftText(currentText);
    setEditorOpen(true);
  };

  const newSnippet = () => {
    setEditingId("");
    setTitle("");
    setTagText("");
    setDraftText("");
    setEditorOpen(true);
  };

  const editSnippet = (item: PromptSnippet) => {
    setEditingId(item.id);
    setTitle(item.title);
    setTagText(item.tags.join(", "));
    setDraftText(item.text);
    setEditorOpen(true);
  };

  const importFile = async () => {
    try {
      const picked = await api.pick({ kind: "file", title: "导入提示词库", filters: JSON_FILTERS });
      if (!picked.paths[0]) return;
      const result = await api.importPrompts(picked.paths[0]);
      toast.success(`已导入 ${result.count} 条提示词`, result.skipped.length ? `${result.skipped.length} 条跳过` : undefined);
      void invalidate();
    } catch (error) {
      toast.error("导入失败", errorText(error));
    }
  };

  const exportFile = async () => {
    try {
      const picked = await api.pick({
        kind: "save",
        title: "导出提示词库",
        defaultName: "tela-prompts.json",
        filters: JSON_FILTERS,
      });
      if (!picked.paths[0]) return;
      const result = await api.exportPrompts(picked.paths[0]);
      toast.success(`已导出 ${result.count} 条提示词`, result.path);
    } catch (error) {
      toast.error("导出失败", errorText(error));
    }
  };

  const insert = () => {
    if (!selected?.text.trim()) return;
    onInsert(selected.text.trim(), insertMode);
    onOpenChange(false);
  };

  return (
    <>
      <Modal
        open={open}
        onOpenChange={onOpenChange}
        title="提示词库"
        description="保存片段或整段提示词，按标签搜索后插入当前提示词。只替换提示词文本，不改采样与输出参数。"
        size="xl"
        footer={
          <>
            <Button variant="ghost" icon={<Upload size={14} />} onClick={() => void importFile()}>
              导入
            </Button>
            <Button variant="ghost" icon={<Download size={14} />} onClick={() => void exportFile()}>
              导出
            </Button>
            <span className="spacer" />
            <Button variant="secondary" onClick={() => onOpenChange(false)}>
              关闭
            </Button>
            <Button variant="primary" disabled={!selected || !selected.text.trim()} onClick={insert}>
              插入{insertMode === "append" ? "到末尾" : "并替换"}
            </Button>
          </>
        }
      >
        <div className="prompt-library">
          <div className="prompt-library-side">
            <div className="prompt-library-tools">
              <Input
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="搜索标题、正文或标签…"
                aria-label="搜索提示词"
              />
              <Search size={14} className="muted" />
            </div>
            <div className="prompt-library-tags" aria-label="标签筛选">
              <button
                type="button"
                className={`tag-chip${activeTag ? "" : " is-active"}`}
                onClick={() => setActiveTag("")}
              >
                全部
              </button>
              {tags.map((tag) => (
                <button
                  key={tag}
                  type="button"
                  className={`tag-chip${activeTag.toLowerCase() === tag.toLowerCase() ? " is-active" : ""}`}
                  onClick={() => setActiveTag(activeTag.toLowerCase() === tag.toLowerCase() ? "" : tag)}
                >
                  {tag}
                </button>
              ))}
            </div>
            <div className="prompt-library-list">
              {library.isLoading && (
                <p className="muted row gap-1">
                  <Spinner size={14} /> 正在读取…
                </p>
              )}
              {library.isError && <p className="danger-text small">{errorText(library.error)}</p>}
              {!library.isLoading && filtered.length === 0 && (
                <p className="muted small">没有匹配的提示词。可以保存当前提示词，或导入 JSON。</p>
              )}
              {filtered.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className={`prompt-library-item${selected?.id === item.id ? " is-active" : ""}`}
                  onClick={() => setSelectedId(item.id)}
                >
                  <span className="prompt-library-item-title">
                    <BookMarked size={13} />
                    <span className="truncate">{item.title}</span>
                    {item.builtin && <Badge tone="neutral">内置</Badge>}
                  </span>
                  <span className="prompt-library-item-tags muted small">
                    {item.tags.slice(0, 4).join(" · ") || "无标签"}
                  </span>
                  <span className="prompt-library-item-preview">{item.text.trim().slice(0, 90)}</span>
                </button>
              ))}
            </div>
          </div>

          <div className="prompt-library-main">
            {selected ? (
              <>
                <div className="prompt-library-detail-head">
                  <div>
                    <h4>{selected.title}</h4>
                    <div className="row gap-1 wrap">
                      {selected.tags.map((tag) => (
                        <Badge key={tag} tone="accent">
                          {tag}
                        </Badge>
                      ))}
                    </div>
                  </div>
                  <div className="row gap-1">
                    <CopyButton value={selected.text} label="复制" />
                    {!selected.builtin && (
                      <Button
                        variant="ghost"
                        size="sm"
                        icon={<Pencil size={13} />}
                        onClick={() => editSnippet(selected)}
                      >
                        编辑
                      </Button>
                    )}
                    {!selected.builtin && (
                      <Button
                        variant="ghost"
                        size="sm"
                        icon={<Trash2 size={13} />}
                        onClick={() => setPendingDelete(selected)}
                      >
                        删除
                      </Button>
                    )}
                  </div>
                </div>
                <pre className="prompt-library-text">{selected.text}</pre>
                <div className="prompt-library-insert">
                  <div className="segmented" role="group" aria-label="插入方式">
                    <button
                      type="button"
                      className={insertMode === "append" ? "is-active" : ""}
                      aria-pressed={insertMode === "append"}
                      onClick={() => setInsertMode("append")}
                    >
                      追加到末尾
                    </button>
                    <button
                      type="button"
                      className={insertMode === "replace" ? "is-active" : ""}
                      aria-pressed={insertMode === "replace"}
                      onClick={() => setInsertMode("replace")}
                    >
                      替换整段
                    </button>
                  </div>
                  <span className="muted small">{selected.text.trim().length} 字</span>
                </div>
              </>
            ) : (
              <p className="muted">从左侧选择一条提示词。</p>
            )}

            <div className="form-block prompt-library-save">
              {editorOpen ? (
                <>
                  <div className="form-block-head">
                    <h4>
                      <Pencil size={14} /> {editingId ? "编辑提示词" : "新建提示词"}
                    </h4>
                    <span className="muted small">{draftText.trim().length} 字</span>
                  </div>
                  <div className="form-grid-2">
                    <label className="field">
                      <span className="field-label">标题</span>
                      <Input
                        value={title}
                        onChange={(event) => setTitle(event.target.value)}
                        placeholder={defaultTitle(draftText)}
                        maxLength={120}
                      />
                    </label>
                    <label className="field">
                      <span className="field-label">标签</span>
                      <Input
                        value={tagText}
                        onChange={(event) => setTagText(event.target.value)}
                        placeholder="角色, 镜头, 台词"
                      />
                    </label>
                  </div>
                  <label className="field">
                    <span className="field-label">正文</span>
                    <textarea
                      className="input textarea mono"
                      value={draftText}
                      onChange={(event) => setDraftText(event.target.value)}
                      placeholder="粘贴或编写一个片段 / 整段提示词…"
                      spellCheck={false}
                      rows={8}
                    />
                  </label>
                  <div className="row gap-2">
                    <Button
                      variant="secondary"
                      icon={<Plus size={14} />}
                      disabled={!draftText.trim() || save.isPending}
                      onClick={() => save.mutate()}
                    >
                      {save.isPending ? "保存中…" : editingId ? "保存修改" : "保存到提示词库"}
                    </Button>
                    <Button
                      variant="ghost"
                      onClick={() => {
                        setEditorOpen(false);
                        setEditingId("");
                      }}
                    >
                      取消
                    </Button>
                  </div>
                </>
              ) : (
                <>
                  <div className="form-block-head">
                    <h4>
                      <Plus size={14} /> 保存提示词
                    </h4>
                    <span className="muted small">当前提示词 {currentText.trim().length} 字</span>
                  </div>
                  <p className="muted small">可以存整段，也可以新建一个短片段；保存后按标签检索。</p>
                  <div className="row gap-2 wrap">
                    <Button
                      variant="secondary"
                      icon={<Plus size={14} />}
                      disabled={!currentText.trim()}
                      onClick={saveCurrent}
                    >
                      保存当前提示词
                    </Button>
                    <Button variant="ghost" icon={<Pencil size={14} />} onClick={newSnippet}>
                      新建片段
                    </Button>
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
      </Modal>

      <ConfirmDialog
        open={pendingDelete !== null}
        onOpenChange={(next) => {
          if (!next) setPendingDelete(null);
        }}
        title="删除提示词"
        description={`将从提示词库删除「${pendingDelete?.title ?? ""}」。已插入到草稿里的文本不受影响。`}
        confirmLabel="删除"
        tone="danger"
        loading={remove.isPending}
        onConfirm={() => {
          if (pendingDelete) remove.mutate(pendingDelete);
        }}
      />
    </>
  );
}
