import { api, ApiError } from "./api";
import { bytes } from "./format";
import type { Spec } from "./types";
import { toast } from "../stores/toasts";

/**
 * Ask for a target path with the native save dialog, then let the backend
 * write the script. The backend also materialises `<stem>.prompt.txt` next to
 * the script so the exported command is runnable outside the app.
 */
export async function exportCommandScript(opts: {
  spec?: Spec;
  jobId?: string;
  format: "ps1" | "bat";
}): Promise<void> {
  if (!opts.spec && !opts.jobId) return;
  try {
    const stem = `tela-${opts.jobId ?? opts.spec?.mode ?? "command"}`.replace(/[^A-Za-z0-9._-]+/g, "-");
    const picked = await api.pick({
      kind: "save",
      title: "导出命令脚本",
      defaultName: `${stem}.${opts.format}`,
      filters: [
        {
          label: opts.format === "ps1" ? "PowerShell 脚本" : "批处理脚本",
          pattern: `*.${opts.format}`,
        },
      ],
    });
    const path = picked.paths[0];
    if (!path) return;
    const result = await api.exportCommand({ spec: opts.spec, jobId: opts.jobId, format: opts.format, path });
    toast.success("命令已导出", `${result.path} · ${bytes(result.sizeBytes)}`);
  } catch (error) {
    const detail = error instanceof ApiError ? [error.message, error.detail].filter(Boolean).join("：") : String(error);
    toast.error("导出失败", detail);
  }
}
