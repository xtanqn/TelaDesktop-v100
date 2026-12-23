import * as DialogPrimitive from "@radix-ui/react-dialog";
import * as SwitchPrimitive from "@radix-ui/react-switch";
import * as TooltipPrimitive from "@radix-ui/react-tooltip";
import clsx from "clsx";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  Info,
  Loader2,
  X,
  XCircle,
} from "lucide-react";
import {
  createContext,
  forwardRef,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
  type ReactNode,
  type SelectHTMLAttributes,
} from "react";

export const cn = clsx;

/* ------------------------------------------------------------------ */
/* buttons                                                            */
/* ------------------------------------------------------------------ */
type ButtonVariant = "primary" | "secondary" | "ghost" | "danger" | "outline" | "warning";
type ButtonSize = "sm" | "md" | "lg";

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  loading?: boolean;
  icon?: ReactNode;
  trailing?: ReactNode;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "secondary", size = "md", loading = false, icon, trailing, className, children, disabled, ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      type={rest.type ?? "button"}
      className={cn("btn", `btn-${variant}`, `btn-${size}`, loading && "is-loading", className)}
      disabled={disabled || loading}
      {...rest}
    >
      {loading ? <Loader2 size={14} className="spin" aria-hidden /> : icon}
      <span className="btn-label">{children}</span>
      {trailing}
    </button>
  );
});

interface IconButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  label: string;
  tone?: "default" | "danger";
}

export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  { label, tone = "default", className, children, ...rest },
  ref,
) {
  return (
    <Tooltip content={label}>
      <button
        ref={ref}
        type="button"
        aria-label={label}
        className={cn("icon-btn", tone === "danger" && "is-danger", className)}
        {...rest}
      >
        {children}
      </button>
    </Tooltip>
  );
});

/* ------------------------------------------------------------------ */
/* feedback                                                           */
/* ------------------------------------------------------------------ */
export function Spinner({ size = 16, className }: { size?: number; className?: string }) {
  return <Loader2 size={size} className={cn("spin", className)} aria-hidden />;
}

const badgeTones = {
  neutral: "badge-neutral",
  accent: "badge-accent",
  success: "badge-success",
  warn: "badge-warn",
  danger: "badge-danger",
  info: "badge-info",
} as const;

export type BadgeTone = keyof typeof badgeTones;

export function Badge({
  tone = "neutral",
  children,
  className,
  dot = false,
}: {
  tone?: BadgeTone;
  children: ReactNode;
  className?: string;
  dot?: boolean;
}) {
  return (
    <span className={cn("badge", badgeTones[tone], className)}>
      {dot && <span className="badge-dot" aria-hidden />}
      {children}
    </span>
  );
}

export function StatusPill({
  tone,
  children,
  className,
}: {
  tone: "ok" | "warn" | "error" | "idle" | "running";
  children: ReactNode;
  className?: string;
}) {
  const icon =
    tone === "ok" ? (
      <CheckCircle2 size={13} />
    ) : tone === "warn" ? (
      <AlertTriangle size={13} />
    ) : tone === "error" ? (
      <XCircle size={13} />
    ) : tone === "running" ? (
      <Loader2 size={13} className="spin" />
    ) : (
      <span className="dot" />
    );
  const color =
    tone === "ok"
      ? "var(--success)"
      : tone === "warn"
        ? "var(--warn)"
        : tone === "error"
          ? "var(--danger-text)"
          : tone === "running"
            ? "var(--info)"
            : "var(--text-faint)";
  return (
    <span className={cn("status-pill", className)} style={{ color }}>
      {icon}
      <span>{children}</span>
    </span>
  );
}

export function Progress({
  value,
  tone = "accent",
  indeterminate = false,
  height = 6,
}: {
  value?: number | null;
  tone?: "accent" | "success" | "danger";
  indeterminate?: boolean;
  height?: number;
}) {
  const clamped = Math.max(0, Math.min(100, value ?? 0));
  return (
    <div
      className={cn("progress", indeterminate && "is-indeterminate", `progress-${tone}`)}
      style={{ height }}
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={indeterminate ? undefined : Math.round(clamped)}
    >
      <div className="progress-fill" style={{ width: indeterminate ? "38%" : `${clamped}%` }} />
    </div>
  );
}

export function InlineAlert({
  tone = "info",
  title,
  children,
  actions,
}: {
  tone?: "info" | "warn" | "danger" | "success";
  title?: ReactNode;
  children?: ReactNode;
  actions?: ReactNode;
}) {
  const icon =
    tone === "warn" ? <AlertTriangle size={16} /> : tone === "danger" ? <XCircle size={16} /> : tone === "success" ? <CheckCircle2 size={16} /> : <Info size={16} />;
  return (
    <div className={cn("inline-alert", `alert-${tone}`)} role={tone === "danger" ? "alert" : "status"}>
      <div className="alert-icon">{icon}</div>
      <div className="alert-body">
        {title && <div className="alert-title">{title}</div>}
        {children && <div className="alert-text">{children}</div>}
        {actions && <div className="alert-actions">{actions}</div>}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* layout                                                             */
/* ------------------------------------------------------------------ */
export function Card({
  children,
  className,
  as: Tag = "section",
}: {
  children: ReactNode;
  className?: string;
  as?: "section" | "div" | "article";
}) {
  return <Tag className={cn("card", className)}>{children}</Tag>;
}

export function CardHeader({
  title,
  subtitle,
  actions,
  icon,
  className,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  icon?: ReactNode;
  className?: string;
}) {
  return (
    <header className={cn("card-header", className)}>
      {icon && <div className="card-icon">{icon}</div>}
      <div className="card-heading">
        <h2 className="card-title">{title}</h2>
        {subtitle && <p className="card-subtitle">{subtitle}</p>}
      </div>
      {actions && <div className="card-actions">{actions}</div>}
    </header>
  );
}

export function CardBody({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("card-body", className)}>{children}</div>;
}

export function CardFooter({ children, className }: { children: ReactNode; className?: string }) {
  return <footer className={cn("card-footer", className)}>{children}</footer>;
}

export function SectionTitle({
  children,
  hint,
  actions,
}: {
  children: ReactNode;
  hint?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="section-title">
      <div className="section-title-main">
        <h3>{children}</h3>
        {hint && <span className="section-hint">{hint}</span>}
      </div>
      {actions && <div className="section-actions">{actions}</div>}
    </div>
  );
}

export function KeyValue({ label, children, mono = false }: { label: ReactNode; children: ReactNode; mono?: boolean }) {
  return (
    <div className="kv">
      <span className="kv-label">{label}</span>
      <span className={cn("kv-value", mono && "mono")}>{children}</span>
    </div>
  );
}

export function EmptyState({
  icon,
  title,
  description,
  actions,
  compact = false,
}: {
  icon?: ReactNode;
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  compact?: boolean;
}) {
  return (
    <div className={cn("empty-state", compact && "is-compact")}>
      {icon && <div className="empty-icon">{icon}</div>}
      <div className="empty-title">{title}</div>
      {description && <div className="empty-description">{description}</div>}
      {actions && <div className="empty-actions">{actions}</div>}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* form controls                                                      */
/* ------------------------------------------------------------------ */
export function Field({
  label,
  htmlFor,
  hint,
  error,
  children,
  trailing,
  className,
}: {
  label?: ReactNode;
  htmlFor?: string;
  hint?: ReactNode;
  error?: ReactNode;
  children: ReactNode;
  trailing?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("field", error && "has-error", className)}>
      {(label || trailing) && (
        <div className="field-head">
          {label && (
            <label className="field-label" htmlFor={htmlFor}>
              {label}
            </label>
          )}
          {trailing}
        </div>
      )}
      {children}
      {error ? (
        <div className="field-error" role="alert">
          {error}
        </div>
      ) : (
        hint && <div className="field-hint">{hint}</div>
      )}
    </div>
  );
}

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(function Input(
  { className, ...rest },
  ref,
) {
  return <input ref={ref} className={cn("input", className)} {...rest} />;
});

export const Select = forwardRef<HTMLSelectElement, SelectHTMLAttributes<HTMLSelectElement>>(function Select(
  { className, children, ...rest },
  ref,
) {
  return (
    <select ref={ref} className={cn("select", className)} {...rest}>
      {children}
    </select>
  );
});

export function Switch({
  checked,
  onCheckedChange,
  disabled,
  label,
  description,
}: {
  checked: boolean;
  onCheckedChange: (value: boolean) => void;
  disabled?: boolean;
  label?: ReactNode;
  description?: ReactNode;
}) {
  return (
    <label className={cn("switch-row", disabled && "is-disabled")}>
      <span className="switch-text">
        {label && <span className="switch-label">{label}</span>}
        {description && <span className="switch-description">{description}</span>}
      </span>
      <SwitchPrimitive.Root
        className="switch"
        checked={checked}
        onCheckedChange={onCheckedChange}
        disabled={disabled}
      >
        <SwitchPrimitive.Thumb className="switch-thumb" />
      </SwitchPrimitive.Root>
    </label>
  );
}

/* ------------------------------------------------------------------ */
/* tooltip                                                            */
/* ------------------------------------------------------------------ */
export function TooltipProvider({ children }: { children: ReactNode }) {
  return (
    <TooltipPrimitive.Provider delayDuration={220} skipDelayDuration={80}>
      {children}
    </TooltipPrimitive.Provider>
  );
}

export function Tooltip({ content, children, side = "top" }: { content: ReactNode; children: ReactNode; side?: "top" | "bottom" | "left" | "right" }) {
  if (!content) return <>{children}</>;
  return (
    <TooltipPrimitive.Root>
      <TooltipPrimitive.Trigger asChild>{children}</TooltipPrimitive.Trigger>
      <TooltipPrimitive.Portal>
        <TooltipPrimitive.Content className="tooltip-content" sideOffset={6} side={side}>
          {content}
          <TooltipPrimitive.Arrow className="tooltip-arrow" />
        </TooltipPrimitive.Content>
      </TooltipPrimitive.Portal>
    </TooltipPrimitive.Root>
  );
}

/* ------------------------------------------------------------------ */
/* dialog                                                             */
/* ------------------------------------------------------------------ */
export function Modal({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  size = "md",
  preventClose = false,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
  footer?: ReactNode;
  size?: "sm" | "md" | "lg" | "xl";
  preventClose?: boolean;
}) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={(next) => (preventClose ? undefined : onOpenChange(next))}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="dialog-overlay" />
        <DialogPrimitive.Content
          className={cn("dialog-content", `dialog-${size}`)}
          onEscapeKeyDown={(event) => {
            if (preventClose) event.preventDefault();
          }}
          onPointerDownOutside={(event) => {
            if (preventClose) event.preventDefault();
          }}
        >
          <div className="dialog-head">
            <div>
              <DialogPrimitive.Title className="dialog-title">{title}</DialogPrimitive.Title>
              {description && (
                <DialogPrimitive.Description className="dialog-description">{description}</DialogPrimitive.Description>
              )}
            </div>
            {!preventClose && (
              <DialogPrimitive.Close asChild>
                <button className="icon-btn" aria-label="关闭">
                  <X size={16} />
                </button>
              </DialogPrimitive.Close>
            )}
          </div>
          {/* Skip the body entirely when there is nothing to show: the padded
              container would otherwise render as a stray blank band. */}
          {children ? <div className="dialog-body">{children}</div> : null}
          {footer && <div className="dialog-footer">{footer}</div>}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel = "确认",
  cancelLabel = "取消",
  tone = "primary",
  loading = false,
  onConfirm,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  description?: ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  tone?: "primary" | "danger";
  loading?: boolean;
  onConfirm: () => void;
}) {
  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title={title}
      description={description}
      size="sm"
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)} disabled={loading}>
            {cancelLabel}
          </Button>
          <Button variant={tone === "danger" ? "danger" : "primary"} onClick={onConfirm} loading={loading}>
            {confirmLabel}
          </Button>
        </>
      }
    />
  );
}

/* ------------------------------------------------------------------ */
/* copy                                                               */
/* ------------------------------------------------------------------ */
export function CopyButton({ value, label = "复制", size }: { value: string; label?: string; size?: "sm" | "md" }) {
  const [copied, setCopied] = useState(false);
  const timer = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (timer.current) window.clearTimeout(timer.current);
    },
    [],
  );

  const copy = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      if (timer.current) window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setCopied(false), 1600);
    } catch {
      /* clipboard unavailable */
    }
  }, [value]);

  return (
    <Button
      variant="ghost"
      size={size ?? "sm"}
      icon={copied ? <Check size={14} /> : <Copy size={14} />}
      onClick={() => void copy()}
      aria-label={label}
    >
      {copied ? "已复制" : label}
    </Button>
  );
}

export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="kbd">{children}</kbd>;
}

/* ------------------------------------------------------------------ */
/* lightweight markdown-ish text                                      */
/* ------------------------------------------------------------------ */
export function Preformatted({ text, className }: { text: string; className?: string }) {
  return <pre className={cn("preformatted", className)}>{text}</pre>;
}

/* ------------------------------------------------------------------ */
/* page context (title used by the top bar)                           */
/* ------------------------------------------------------------------ */
interface PageMeta {
  title: string;
  subtitle?: string;
}

const PageMetaContext = createContext<{
  meta: PageMeta;
  setMeta: (meta: PageMeta) => void;
}>({ meta: { title: "" }, setMeta: () => undefined });

export function PageMetaProvider({ children }: { children: ReactNode }) {
  const [meta, setMeta] = useState<PageMeta>({ title: "" });
  const value = useMemo(() => ({ meta, setMeta }), [meta]);
  return <PageMetaContext.Provider value={value}>{children}</PageMetaContext.Provider>;
}

export function usePageMeta(title: string, subtitle?: string): void {
  const { setMeta } = useContext(PageMetaContext);
  useEffect(() => {
    setMeta({ title, subtitle });
  }, [setMeta, subtitle, title]);
}

export function usePageMetaValue(): PageMeta {
  return useContext(PageMetaContext).meta;
}
