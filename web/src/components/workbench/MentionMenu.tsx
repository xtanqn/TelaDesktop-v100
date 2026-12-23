import { FileAudio, Film } from "lucide-react";
import { Fragment, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import clsx from "clsx";
import { api } from "../../lib/api";
import { refKindClass, type AssetRefItem } from "../../lib/assetRefs";
import type { CaretRect } from "../../lib/promptMention";

export function MentionMenu({
  open,
  anchor,
  items,
  activeIndex,
  query,
  framesConflict,
  listId,
  onSelect,
  onHover,
}: {
  open: boolean;
  anchor: CaretRect | null;
  items: AssetRefItem[];
  activeIndex: number;
  query: string;
  framesConflict: boolean;
  listId: string;
  onSelect: (item: AssetRefItem) => void;
  onHover: (index: number) => void;
}) {
  const listRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const [measuredHeight, setMeasuredHeight] = useState<number | null>(null);

  useEffect(() => {
    if (!open) return;
    const node = listRef.current?.querySelector<HTMLElement>(`[data-index="${activeIndex}"]`);
    node?.scrollIntoView({ block: "nearest" });
  }, [activeIndex, open]);

  useLayoutEffect(() => {
    if (!open) {
      setMeasuredHeight(null);
      return;
    }
    const node = menuRef.current;
    if (!node) return;
    // The menu is capped at 340px but may be much shorter (one item, or a
    // no-result state). Measuring the real height keeps the flip-above
    // fallback from placing it hundreds of pixels away from the caret.
    const height = node.getBoundingClientRect().height;
    setMeasuredHeight((previous) => (previous === height ? previous : height));
  }, [open, anchor, items.length, query, framesConflict]);

  const position = useMemo(() => {
    if (!anchor) return null;
    const width = Math.min(380, Math.max(280, window.innerWidth - 16));
    const height = measuredHeight ?? 340;
    const left = Math.min(Math.max(8, anchor.left), Math.max(8, window.innerWidth - width - 8));
    const below = anchor.top + anchor.height + 6;
    const above = anchor.top - height - 6;
    let top: number;
    if (below + height <= window.innerHeight - 8) {
      top = below;
    } else if (above >= 8) {
      top = above;
    } else {
      // Neither side fits; clamp to the viewport instead of following the
      // fixed 340px estimate off screen.
      top = Math.max(8, Math.min(below, window.innerHeight - height - 8));
    }
    return { left, top, width };
  }, [anchor, measuredHeight]);

  if (!open || !position) return null;

  let lastGroup: AssetRefItem["group"] | null = null;
  const body =
    items.length === 0 ? (
      <div className="mention-empty">
        <span>{query ? "没有匹配的素材" : "还没有可引用的素材。"}</span>
        {!query && <span className="muted small">先在素材槽添加图片、视频或音频。</span>}
      </div>
    ) : (
      items.map((item, index) => {
        const header = item.group !== lastGroup ? item.group : null;
        lastGroup = item.group;
        return (
          <Fragment key={item.id}>
            {header && (
              <div className="mention-group">{header === "frames" ? "关键帧" : "参考素材"}</div>
            )}
            <button
              type="button"
              id={`${listId}-opt-${index}`}
              data-index={index}
              role="option"
              aria-selected={index === activeIndex}
              className={clsx("mention-item", index === activeIndex && "is-active")}
              onMouseDown={(event) => event.preventDefault()}
              onMouseEnter={() => onHover(index)}
              onClick={() => onSelect(item)}
            >
              <span className="mention-thumb">
                {item.kind === "image" ? (
                  <img src={api.mediaUrl(item.path)} alt="" loading="lazy" />
                ) : item.kind === "video" ? (
                  <Film size={16} />
                ) : (
                  <FileAudio size={16} />
                )}
              </span>
              <span className="mention-main">
                <span className="mention-label-line">
                  <span className={clsx("prompt-ref", refKindClass(item.kind))}>{item.label}</span>
                  {item.frame && (
                    <span className="mention-badge">
                      {item.frame === "firstFrame" ? "首帧" : "尾帧"}
                    </span>
                  )}
                  {item.promptOnly && <span className="mention-badge">仅提示词</span>}
                </span>
                <span className="mention-name">{item.name}</span>
              </span>
              <span className="mention-kind">{kindLabel(item.kind)}</span>
            </button>
          </Fragment>
        );
      })
    );

  return createPortal(
    <div
      ref={menuRef}
      className="mention-menu"
      style={{ left: position.left, top: position.top, width: position.width }}
      role="listbox"
      id={listId}
      aria-label="引用素材"
    >
      <div className="mention-head">
        <span>引用素材</span>
        <span className="muted small">
          {query ? `@${query}` : `${items.length} 项`}
        </span>
      </div>
      <div className="mention-list" ref={listRef}>
        {body}
      </div>
      <div className="mention-foot">
        {framesConflict && (
          <span className="mention-conflict">
            已有图片 / 视频参考，首尾帧不参与 Picture 编号。
          </span>
        )}
        <span>↑↓ 选择 · Enter 插入 · Esc 关闭</span>
      </div>
    </div>,
    document.body,
  );
}

function kindLabel(kind: AssetRefItem["kind"]): string {
  if (kind === "image") return "图片";
  if (kind === "video") return "视频";
  return "音频";
}
