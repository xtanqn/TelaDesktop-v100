import { useEffect, useState } from "react";
import { FolderOpen, HardDriveDownload, Loader2 } from "lucide-react";
import { api, ApiError } from "../lib/api";
import type { ProbeResult } from "../lib/types";
import { bytes } from "../lib/format";
import { toast } from "../stores/toasts";
import { Button, CopyButton, Input } from "./ui";

export function PathPicker({
  value,
  onChange,
  kind = "dir",
  title = "选择文件夹",
  placeholder = "",
  hint,
  disabled = false,
  filters,
}: {
  value: string;
  onChange: (value: string) => void;
  kind?: "dir" | "file" | "save";
  title?: string;
  placeholder?: string;
  hint?: string;
  disabled?: boolean;
  filters?: { label: string; pattern: string }[];
}) {
  const [probe, setProbe] = useState<ProbeResult | null>(null);
  const [probing, setProbing] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!value.trim()) {
      setProbe(null);
      setError("");
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      setProbing(true);
      try {
        const result = await api.probe(value.trim());
        if (!cancelled) {
          setProbe(result);
          setError(result.exists ? "" : "路径尚不存在");
        }
      } catch (err) {
        if (!cancelled) {
          setProbe(null);
          setError(err instanceof ApiError ? err.message : "无法检查路径");
        }
      } finally {
        if (!cancelled) setProbing(false);
      }
    }, 500);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [value]);

  const choose = async () => {
    try {
      const result = await api.pick({ kind, title, filters });
      if (result.paths.length > 0) {
        onChange(result.paths[0]);
      }
    } catch (err) {
      toast.error("无法打开选择框", err instanceof ApiError ? err.message : String(err));
    }
  };

  const open = async () => {
    if (!probe?.exists) return;
    try {
      await api.openPath(probe.path);
    } catch (err) {
      toast.error("无法打开路径", err instanceof ApiError ? err.message : String(err));
    }
  };

  return (
    <div className="path-picker">
      <div className="path-input-row">
        <Input
          value={value}
          onChange={(event) => onChange(event.target.value)}
          placeholder={placeholder}
          spellCheck={false}
          className="mono"
          disabled={disabled}
        />
        <Button variant="secondary" icon={<FolderOpen size={14} />} onClick={() => void choose()} disabled={disabled}>
          选择
        </Button>
        {value && (
          <Button
            variant="ghost"
            icon={<HardDriveDownload size={14} />}
            onClick={() => void open()}
            disabled={!probe?.exists || disabled}
          >
            打开
          </Button>
        )}
        {value && <CopyButton value={value} label="复制" />}
      </div>
      <div className="path-meta">
        {probing ? (
          <span className="muted row gap-1">
            <Loader2 size={12} className="spin" /> 正在检查…
          </span>
        ) : probe ? (
          <span className={probe.exists ? "path-ok" : "path-missing"}>
            {probe.exists ? (
              <>
                {probe.isDir ? "目录存在" : "文件存在"} · {probe.writable ? "可写" : "不可写"} ·{" "}
                {probe.isDir ? `${bytes(probe.sizeBytes)} 已用` : bytes(probe.sizeBytes)}
                {probe.disk.freeBytes > 0 && probe.isDir ? ` · 可用 ${bytes(probe.disk.freeBytes)}` : ""}
              </>
            ) : (
              <>路径不存在（保存后由引擎创建）</>
            )}
          </span>
        ) : error ? (
          <span className="path-missing">{error}</span>
        ) : (
          <span className="muted">{hint || "留空使用默认路径"}</span>
        )}
        {hint && probe?.exists && <span className="muted">· {hint}</span>}
      </div>
    </div>
  );
}
