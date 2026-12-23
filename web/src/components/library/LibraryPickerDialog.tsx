import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { Check, ImageOff, Music, Play, RefreshCw, Search, Star } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../../lib/api";
import { bytes } from "../../lib/format";
import type { LibraryItem, LibraryQuery, LibrarySort } from "../../lib/types";
import { toast } from "../../stores/toasts";
import { Button, EmptyState, Input, Modal, Select, Spinner } from "../ui";

const PAGE_SIZE = 48;

/**
 * Background index refresh, coalesced across quick open/close cycles.
 *
 * Unlike the library page (one scan per session), the picker can be opened
 * right after a render finished, so the index has to be current. The scan is
 * incremental — unchanged files are skipped by mtime/size — and a 2 s throttle
 * prevents double walks when the dialog is reopened immediately. The list keeps
 * showing cached rows while the scan runs, then invalidates once more.
 */
let lastScanAt = 0;
let scanInFlight: Promise<unknown> | null = null;

function refreshIndex(): Promise<unknown> {
  if (scanInFlight) return scanInFlight;
  if (Date.now() - lastScanAt < 2_000) return Promise.resolve();
  scanInFlight = api
    .libraryScan()
    .then(() => {
      lastScanAt = Date.now();
    })
    .finally(() => {
      scanInFlight = null;
    });
  return scanInFlight;
}

type PickKind = "image" | "video" | "audio";

function pickKind(item: LibraryItem): PickKind | null {
  return item.kind === "image" || item.kind === "video" || item.kind === "audio" ? item.kind : null;
}

function errorText(error: unknown): string {
  return error instanceof ApiError ? [error.message, error.detail].filter(Boolean).join("：") : String(error);
}

function itemMeta(item: LibraryItem): string {
  return [
    item.width && item.height ? `${item.width}×${item.height}` : "",
    item.durationS ? `${item.durationS.toFixed(1)}s` : "",
    item.sizeBytes ? bytes(item.sizeBytes) : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

/**
 * Pick one or more existing works and hand them back as reference material.
 *
 * Selection order is preserved (the order badge on each tile) because reference
 * order is the `<Picture N>` / `<Video N>` / `<Audio N>` numbering the engine
 * sees. Items already in the target slot are disabled instead of being added
 * twice.
 */
export function LibraryPickerDialog({
  open,
  onOpenChange,
  existingPaths = [],
  onPick,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Paths already present in the target slots; those tiles are disabled. */
  existingPaths?: string[];
  onPick: (items: LibraryItem[]) => void;
}) {
  const queryClient = useQueryClient();

  const [query, setQuery] = useState("");
  const [debounced, setDebounced] = useState("");
  const [kind, setKind] = useState("");
  const [source, setSource] = useState<LibraryQuery["source"]>(undefined);
  const [favorite, setFavorite] = useState(false);
  const [sort, setSort] = useState<LibrarySort>("newest");
  const [limit, setLimit] = useState(PAGE_SIZE);
  const [selected, setSelected] = useState<LibraryItem[]>([]);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(query), 250);
    return () => window.clearTimeout(timer);
  }, [query]);

  useEffect(() => {
    setLimit(PAGE_SIZE);
  }, [debounced, kind, source, favorite, sort]);

  const listQuery = useQuery({
    queryKey: ["library", { query: debounced, kind, mode: "", source, favorite, sort, limit }],
    queryFn: () => api.library({ query: debounced, kind, source: source || undefined, favorite: favorite ? true : undefined, sort, limit }),
    enabled: open,
    staleTime: 5_000,
  });

  const items = listQuery.data?.items ?? [];
  const total = listQuery.data?.total ?? 0;

  // Fresh selection each time the dialog opens; refresh the index in the
  // background so a work rendered moments ago is already listed.
  useEffect(() => {
    if (!open) return;
    setSelected([]);
    void queryClient.invalidateQueries({ queryKey: ["library"] });
    void refreshIndex()
      .then(() => queryClient.invalidateQueries({ queryKey: ["library"] }))
      .catch(() => undefined);
  }, [open, queryClient]);

  const rescan = useMutation({
    mutationFn: () => api.libraryScan(),
    onSuccess: (result) => {
      toast.success(
        "作品库已刷新",
        `新增 ${result.scan.added} · 更新 ${result.scan.updated} · 移除 ${result.scan.removed}`,
      );
      void queryClient.invalidateQueries({ queryKey: ["library"] });
    },
    onError: (error) => toast.error("刷新失败", errorText(error)),
  });

  const existing = useMemo(() => new Set(existingPaths), [existingPaths]);

  const toggle = (item: LibraryItem) => {
    if (!item.exists || !pickKind(item) || existing.has(item.path)) return;
    setSelected((current) =>
      current.some((entry) => entry.id === item.id)
        ? current.filter((entry) => entry.id !== item.id)
        : [...current, item],
    );
  };

  const confirm = () => {
    if (selected.length === 0) return;
    onPick(selected);
    onOpenChange(false);
  };

  const filtered = Boolean(debounced || kind || source || favorite);

  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title="从作品库选"
      description="选择 input 素材或 output 成品，按选择顺序加入参考素材（即 <Picture N> / <Video N> / <Audio N> 的编号顺序）。"
      size="xl"
      footer={
        <>
          <span className="muted small">
            已选 {selected.length} 项
            {selected.length > 1 ? " · 按选择顺序加入" : ""}
          </span>
          {selected.length > 0 && (
            <Button variant="ghost" size="sm" onClick={() => setSelected([])}>
              清空选择
            </Button>
          )}
          <span className="spacer" />
          <Button variant="secondary" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button variant="primary" icon={<Check size={14} />} disabled={selected.length === 0} onClick={confirm}>
            {selected.length > 0 ? `添加 ${selected.length} 项` : "添加"}
          </Button>
        </>
      }
    >
      <div className="library-picker">
        <div className="library-picker-toolbar">
          <div className="library-picker-search">
            <Search size={14} />
            <Input
              value={query}
              placeholder="搜索提示词、路径或模型"
              aria-label="搜索作品"
              onChange={(event) => setQuery(event.target.value)}
            />
          </div>
          <Select value={kind} onChange={(event) => setKind(event.target.value)} aria-label="类型">
            <option value="">全部类型</option>
            <option value="image">图片</option>
            <option value="video">视频</option>
            <option value="audio">音频</option>
          </Select>
          <Select
            value={source ?? ""}
            onChange={(event) => setSource(event.target.value as LibraryQuery["source"])}
            aria-label="来源"
          >
            <option value="">全部来源</option>
            <option value="input">素材</option>
            <option value="output">成品</option>
          </Select>
          <Select
            value={sort}
            onChange={(event) => setSort(event.target.value as LibrarySort)}
            aria-label="排序"
          >
            <option value="newest">最新优先</option>
            <option value="oldest">最早优先</option>
            <option value="largest">体积最大</option>
            <option value="name">按文件名</option>
          </Select>
          <Button
            variant={favorite ? "primary" : "ghost"}
            size="sm"
            icon={<Star size={13} />}
            aria-pressed={favorite}
            onClick={() => setFavorite((value) => !value)}
          >
            只看收藏
          </Button>
          <Button
            variant="ghost"
            size="sm"
            icon={<RefreshCw size={13} />}
            loading={rescan.isPending}
            onClick={() => rescan.mutate()}
          >
            刷新
          </Button>
          <span className="spacer" />
          <span className="muted small">
            {listQuery.isLoading ? "正在读取…" : `共 ${total} 件作品`}
          </span>
        </div>

        {listQuery.isLoading ? (
          <div className="library-loading">
            <Spinner size={16} /> 正在读取作品库…
          </div>
        ) : items.length === 0 ? (
          <EmptyState
            compact
            icon={<ImageOff size={24} />}
            title={filtered ? "没有匹配的作品" : "作品库还是空的"}
            description={
              filtered
                ? "换个关键词或清空过滤条件试试。"
                : "上传的素材和生成的成品都会入库，也可以放入 input / output 目录后刷新。"
            }
            actions={
              filtered ? (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => {
                    setQuery("");
                    setKind("");
                    setSource(undefined);
                    setFavorite(false);
                  }}
                >
                  清空过滤
                </Button>
              ) : (
                <Button variant="secondary" size="sm" loading={rescan.isPending} onClick={() => rescan.mutate()}>
                  刷新作品库
                </Button>
              )
            }
          />
        ) : (
          <>
            <div className="library-picker-grid">
              {items.map((item) => {
                const order = selected.findIndex((entry) => entry.id === item.id);
                const already = existing.has(item.path);
                return (
                  <PickerTile
                    key={item.id}
                    item={item}
                    order={order >= 0 ? order + 1 : 0}
                    disabled={already || !item.exists || !pickKind(item)}
                    note={already ? "已在素材槽" : !item.exists ? "文件缺失" : ""}
                    onToggle={() => toggle(item)}
                  />
                );
              })}
            </div>
            {items.length < total && (
              <div className="library-more">
                <Button
                  variant="secondary"
                  size="sm"
                  loading={listQuery.isFetching}
                  onClick={() => setLimit((value) => value + PAGE_SIZE)}
                >
                  加载更多（{items.length}/{total}）
                </Button>
              </div>
            )}
          </>
        )}
      </div>
    </Modal>
  );
}

function PickerTile({
  item,
  order,
  disabled,
  note,
  onToggle,
}: {
  item: LibraryItem;
  /** 1-based selection order; 0 means not selected. */
  order: number;
  disabled: boolean;
  note: string;
  onToggle: () => void;
}) {
  const [thumbFailed, setThumbFailed] = useState(false);
  const kind = pickKind(item);
  const canThumb = (kind === "image" || kind === "video") && !thumbFailed && item.exists;

  return (
    <button
      type="button"
      className={clsx("library-picker-card", order > 0 && "is-selected", disabled && "is-disabled")}
      aria-pressed={order > 0}
      aria-label={`${item.name}${note ? `（${note}）` : ""}`}
      onClick={onToggle}
      disabled={disabled}
    >
      <span className="library-picker-media">
        {canThumb ? (
          <img
            src={api.fileThumbUrl(item.path, 512)}
            alt=""
            loading="lazy"
            onError={() => setThumbFailed(true)}
          />
        ) : (
          <span className="library-picker-placeholder">
            {kind === "video" ? <Play size={22} /> : kind === "audio" ? <Music size={22} /> : <ImageOff size={20} />}
          </span>
        )}
        {order > 0 && <span className="library-picker-order">{order}</span>}
        {note && <span className={clsx("library-picker-flag", note === "文件缺失" && "is-missing")}>{note}</span>}
        <span className="library-picker-kind">
          {item.source === "input" ? "素材" : "成品"} · {kind}
        </span>
        {item.kind === "video" && canThumb && (
          <span className="library-card-play" aria-hidden="true">
            <Play size={12} />
          </span>
        )}
      </span>
      <span className="library-picker-body">
        <span className="library-picker-name" title={item.path}>
          {item.name}
        </span>
        <span className="muted small">{itemMeta(item) || item.kind}</span>
        <span className="muted small">
          {item.createdAt ? new Date(item.createdAt).toLocaleDateString("zh-CN") : "时间未知"}
        </span>
        {item.favorite && (
          <span className="library-picker-fav">
            <Star size={11} /> 收藏
          </span>
        )}
      </span>
    </button>
  );
}
