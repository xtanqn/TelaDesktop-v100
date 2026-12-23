import { useEffect, useRef, useSyncExternalStore } from "react";
import { toast } from "../stores/toasts";

interface WebView2Host {
  postMessageWithAdditionalObjects?: (message: string, objects: unknown) => void;
}

declare global {
  interface Window {
    chrome?: { webview?: WebView2Host };
    __telaNativeDrop?: (payload: { paths: string[] }) => boolean;
  }
}

type DropHandler = (paths: string[]) => void | Promise<unknown>;

export interface NativeDropState {
  activeZone: string;
  fileCount: number;
}

const zones = new Map<string, DropHandler>();
const listeners = new Set<() => void>();
let state: NativeDropState = { activeZone: "", fileCount: 0 };
let installed = false;
let clearTimer: number | undefined;

function emit(): void {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function setState(activeZone: string, fileCount = 0): void {
  if (state.activeZone === activeZone && state.fileCount === fileCount) return;
  state = { activeZone, fileCount };
  emit();
}

function clearLater(delay: number): void {
  if (clearTimer !== undefined) window.clearTimeout(clearTimer);
  clearTimer = window.setTimeout(() => {
    clearTimer = undefined;
    setState("", 0);
  }, delay);
}

function hasFiles(event: DragEvent): boolean {
  const types = event.dataTransfer ? Array.from(event.dataTransfer.types) : [];
  return types.includes("Files");
}

function zoneFromTarget(target: EventTarget | null): string {
  const element = target instanceof Element ? target : null;
  const zone = element?.closest("[data-drop-zone]");
  return zone instanceof HTMLElement ? zone.dataset.dropZone ?? "" : "";
}

function fileCount(event: DragEvent): number {
  const items = event.dataTransfer?.items;
  if (!items) return 0;
  return Array.from(items).filter((item) => item.kind === "file").length;
}

function onDragOver(event: DragEvent): void {
  if (!hasFiles(event)) return;
  event.preventDefault();
  if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
  const zone = zoneFromTarget(event.target);
  setState(zone, fileCount(event));
  if (clearTimer !== undefined) {
    window.clearTimeout(clearTimer);
    clearTimer = undefined;
  }
}

function onDragLeave(event: DragEvent): void {
  if (!hasFiles(event)) return;
  const next = event.relatedTarget;
  if (next === null || !(next instanceof Node) || !document.documentElement.contains(next)) {
    clearLater(120);
  }
}

function onDrop(event: DragEvent): void {
  if (!hasFiles(event)) return;
  event.preventDefault();
  const files = event.dataTransfer?.files;
  if (!files || files.length === 0) return;
  const items = event.dataTransfer?.items;
  if (items) {
    const hasDirectory = Array.from(items).some(
      (item) => item.webkitGetAsEntry?.()?.isDirectory === true,
    );
    if (hasDirectory) {
      toast.info("暂不支持文件夹", "请拖入具体文件。");
    }
  }
  if (isNativeDropAvailable()) {
    try {
      window.chrome?.webview?.postMessageWithAdditionalObjects?.("FilesDropped", files);
    } catch (error) {
      toast.error("无法读取拖入的文件", error instanceof Error ? error.message : String(error));
    }
  } else {
    toast.info(
      "当前窗口不支持拖拽",
      "请点击「添加素材」；桌面 WebView2 需要较新的运行时。",
    );
  }
  // Keep the active zone long enough for Python's WebMessage to arrive; the
  // native handler consumes it and clears it.
  clearLater(1500);
}

function onDragEnd(): void {
  clearLater(0);
}

function handleNativeDrop(payload: { paths: string[] }): boolean {
  const paths = Array.isArray(payload?.paths)
    ? payload.paths.filter((path): path is string => typeof path === "string" && path.length > 0).slice(0, 64)
    : [];
  if (paths.length === 0) return false;
  const zone = state.activeZone;
  if (!zone) {
    toast.info("请把文件拖到素材槽区域", "松手位置不在可接收素材的区域内。");
    setState("", 0);
    return false;
  }
  const handler = zones.get(zone);
  if (!handler) {
    toast.warn("该区域暂不支持拖拽", "请把文件拖到参考素材或首尾帧卡片上。");
    setState("", 0);
    return false;
  }
  try {
    const result = handler(paths);
    if (result && typeof (result as Promise<unknown>).catch === "function") {
      (result as Promise<unknown>).catch((error) => {
        toast.error("添加素材失败", error instanceof Error ? error.message : String(error));
      });
    }
  } catch (error) {
    toast.error("添加素材失败", error instanceof Error ? error.message : String(error));
  }
  setState("", 0);
  return true;
}

export function isNativeDropAvailable(): boolean {
  return Boolean(window.chrome?.webview?.postMessageWithAdditionalObjects);
}

/**
 * Install the page-side half of the WebView2 file-drop bridge.
 *
 * Safe to call more than once (StrictMode / re-renders). The drop listener is
 * always installed so a browser-mode drop is prevented from navigating to the
 * file; native paths only exist in the desktop WebView2 window.
 */
export function installNativeDrop(): void {
  if (installed) return;
  installed = true;
  document.addEventListener("dragenter", onDragOver, true);
  document.addEventListener("dragover", onDragOver, true);
  document.addEventListener("dragleave", onDragLeave, true);
  document.addEventListener("drop", onDrop, true);
  document.addEventListener("dragend", onDragEnd, true);
  window.__telaNativeDrop = handleNativeDrop;
}

export function registerDropZone(id: string, handler: DropHandler): () => void {
  zones.set(id, handler);
  return () => {
    if (zones.get(id) !== handler) return;
    zones.delete(id);
    if (state.activeZone === id) setState("", 0);
  };
}

/** Register a drop target for the lifetime of the component. */
export function useDropZone(id: string, handler: DropHandler): void {
  const handlerRef = useRef(handler);
  handlerRef.current = handler;
  useEffect(
    () => registerDropZone(id, (paths) => handlerRef.current(paths)),
    [id],
  );
}

export function useDropState(): NativeDropState {
  return useSyncExternalStore(subscribe, () => state, () => state);
}
