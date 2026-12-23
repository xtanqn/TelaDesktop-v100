import { useLayoutEffect, useMemo, useRef, type RefObject } from "react";
import { refKindClass, tokenizePromptRefs } from "../../lib/assetRefs";

/**
 * Paints the colored `<Picture N>` / `<Video N>` / `<Audio N>` layer behind a
 * transparent textarea. The textarea remains the source of truth and keeps its
 * native editing, selection, undo and IME behaviour; this layer only mirrors
 * the text with the same metrics.
 */
export function PromptHighlight({
  text,
  textareaRef,
}: {
  text: string;
  textareaRef: RefObject<HTMLTextAreaElement>;
}) {
  const layerRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const tokens = useMemo(() => tokenizePromptRefs(text), [text]);

  useLayoutEffect(() => {
    const textarea = textareaRef.current;
    const layer = layerRef.current;
    const content = contentRef.current;
    if (!textarea || !layer || !content) return;

    const syncSize = () => {
      layer.style.width = `${textarea.clientWidth}px`;
      layer.style.height = `${textarea.clientHeight}px`;
      layer.style.left = `${textarea.clientLeft}px`;
      layer.style.top = `${textarea.clientTop}px`;
      content.style.transform = `translate(${-textarea.scrollLeft}px, ${-textarea.scrollTop}px)`;
    };

    const syncTextStyle = () => {
      const style = window.getComputedStyle(textarea);
      const properties = [
        "font-family",
        "font-size",
        "font-weight",
        "font-style",
        "font-variant-ligatures",
        "letter-spacing",
        "line-height",
        "word-spacing",
        "text-transform",
        "tab-size",
        "text-indent",
        "padding-top",
        "padding-right",
        "padding-bottom",
        "padding-left",
      ];
      for (const property of properties) content.style.setProperty(property, style.getPropertyValue(property));
      content.style.whiteSpace = style.whiteSpace || "pre-wrap";
      content.style.overflowWrap = style.overflowWrap || "normal";
      content.style.wordBreak = style.wordBreak || "normal";
      content.style.boxSizing = "border-box";
    };

    syncTextStyle();
    syncSize();
    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      observer = new ResizeObserver(syncSize);
      observer.observe(textarea);
    }
    const onScroll = () => {
      content.style.transform = `translate(${-textarea.scrollLeft}px, ${-textarea.scrollTop}px)`;
    };
    textarea.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", syncSize);
    return () => {
      observer?.disconnect();
      textarea.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", syncSize);
    };  }, [textareaRef, text]);

  return (
    <div ref={layerRef} className="prompt-color-layer" aria-hidden="true">
      <div ref={contentRef} className="prompt-color-content">
        {tokens.map((token, index) =>
          token.kind ? (
            <span
              key={`${token.start}-${index}`}
              className={`prompt-ref ${refKindClass(token.kind)}`}
            >
              {token.text}
            </span>
          ) : (
            <span key={`${token.start}-${index}`}>{token.text}</span>
          ),
        )}
        <span className="prompt-color-tail">{"\u200b"}</span>
      </div>
    </div>
  );
}
