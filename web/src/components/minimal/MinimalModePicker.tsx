import clsx from "clsx";
import { Check, ImageIcon, Layers, Video } from "lucide-react";
import type { MinimalModeMeta } from "../../lib/types";
import { Spinner } from "../ui";

/**
 * Four-card picker for the fixed profile. Deliberately separate from the
 * workbench `ModePicker`: this page only offers the four modes the profile
 * supports, and the icons/descriptions come from `app/minimal.py`.
 */
export function MinimalModePicker({
  modes,
  current,
  pending = null,
  disabled = false,
  onSelect,
}: {
  modes: MinimalModeMeta[];
  current: string;
  pending?: string | null;
  disabled?: boolean;
  onSelect: (mode: string) => void;
}) {
  return (
    <section className="wb-card" aria-label="生成模式">
      <header className="wb-card-head">
        <Layers size={15} />
        <h3>生成模式</h3>
        <span className="muted small">切换会保留提示词与基础信息，清空不兼容素材</span>
      </header>
      <div className="wb-card-body">
        <div className="minimal-mode-grid">
          {modes.map((mode) => {
            const active = current === mode.id;
            const busy = pending === mode.id;
            return (
              <button
                key={mode.id}
                type="button"
                className={clsx("mode-card minimal-mode-card", active && "is-active", busy && "is-pending")}
                onClick={() => onSelect(mode.id)}
                disabled={disabled}
                aria-pressed={active}
                aria-busy={busy}
              >
                <span className="mode-card-top">
                  {busy ? (
                    <Spinner size={14} />
                  ) : mode.inputs.includes("refs") ? (
                    <ImageIcon size={14} />
                  ) : (
                    <Video size={14} />
                  )}
                  <span className="mode-card-label">{mode.label}</span>
                  {active && !busy && <Check size={14} className="mode-card-check" />}
                </span>
                <span className="mode-card-desc">{mode.description}</span>
              </button>
            );
          })}
        </div>
      </div>
    </section>
  );
}
