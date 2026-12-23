export function bytes(value?: number | null): string {
  if (value === null || value === undefined) return "—";
  const size = Number(value);
  if (!Number.isFinite(size)) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let index = 0;
  let current = Math.abs(size);
  while (current >= 1024 && index < units.length - 1) {
    current /= 1024;
    index += 1;
  }
  const sign = size < 0 ? "-" : "";
  return `${sign}${current >= 100 || index === 0 ? current.toFixed(0) : current.toFixed(1)} ${units[index]}`;
}

export function gb(mb?: number | null): string {
  if (!mb) return "—";
  return `${(mb / 1024).toFixed(mb >= 10240 ? 0 : 1)} GB`;
}

export function dateTime(iso?: string | null): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function dateOnly(iso?: string | null): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleDateString("zh-CN", { year: "numeric", month: "2-digit", day: "2-digit" });
}

export function relativeTime(iso?: string | null): string {
  if (!iso) return "从未";
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return iso;
  const delta = Date.now() - then;
  const minutes = Math.round(delta / 60000);
  if (minutes < 1) return "刚刚";
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  const days = Math.round(hours / 24);
  return `${days} 天前`;
}

export function pct(value?: number | null): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "";
  return `${value.toFixed(value >= 10 ? 0 : 1)}%`;
}

export function compareVersion(a?: string | null, b?: string | null): number {
  const parse = (value?: string | null) => {
    const match = String(value || "").match(/(\d+)\.(\d+)\.(\d+)/);
    return match ? [Number(match[1]), Number(match[2]), Number(match[3])] : [0, 0, 0];
  };
  const left = parse(a);
  const right = parse(b);
  for (let i = 0; i < 3; i += 1) {
    if (left[i] !== right[i]) return left[i] - right[i];
  }
  return 0;
}

export function basename(path?: string | null): string {
  if (!path) return "—";
  const normalized = path.replace(/[\\/]+$/, "");
  const parts = normalized.split(/[\\/]/);
  return parts[parts.length - 1] || normalized;
}

export function shortenPath(path?: string | null, max = 56): string {
  if (!path) return "—";
  if (path.length <= max) return path;
  const head = path.slice(0, 18);
  const tail = path.slice(-(max - 21));
  return `${head}…${tail}`;
}

export function uptime(seconds?: number): string {
  if (!seconds) return "—";
  const total = Math.floor(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
}
