import clsx from "clsx";
import { AlertTriangle, CheckCircle2, Info, X, XCircle } from "lucide-react";
import { useToastStore } from "../stores/toasts";

export function Toaster() {
  const toasts = useToastStore((state) => state.toasts);
  const dismiss = useToastStore((state) => state.dismiss);

  return (
    <div className="toaster" aria-live="polite" aria-atomic="false">
      {toasts.map((item) => {
        const icon =
          item.kind === "success" ? (
            <CheckCircle2 size={16} />
          ) : item.kind === "error" ? (
            <XCircle size={16} />
          ) : item.kind === "warn" ? (
            <AlertTriangle size={16} />
          ) : (
            <Info size={16} />
          );
        return (
          <div key={item.id} className={clsx("toast", `toast-${item.kind}`)} role="status">
            <span className="toast-icon">{icon}</span>
            <div className="toast-body">
              <div className="toast-title">{item.title}</div>
              {item.message && <div className="toast-message">{item.message}</div>}
            </div>
            <button type="button" className="icon-btn" aria-label="关闭通知" onClick={() => dismiss(item.id)}>
              <X size={14} />
            </button>
          </div>
        );
      })}
    </div>
  );
}
