import { Plus } from "lucide-react";
import type { StoryboardShot } from "../../lib/types";
import { Badge, Button, EmptyState } from "../ui";
import { ShotCard } from "./ShotCard";

/**
 * The board's hard shot ceiling, mirroring `MAX_STORYBOARD_SHOTS` in
 * `app/spec.py`. The server truncates anything past it on save, so offering an
 * add button that silently loses the shot would be worse than refusing.
 *
 * Prefer the value from `/api/storyboards/limits` (`maxShots`); this constant is
 * only the fallback for a backend that predates that endpoint.
 */
export const MAX_SHOTS = 100;

/**
 * The ordered shot list. Every mutation produces a fresh array so the page's
 * `onChange` can treat it as an immutable edit (the autosave effect compares the
 * serialized array, so in-place mutation would silently skip a save).
 */
export function ShotList({
  shots,
  globalFrames,
  onChange,
  disabled = false,
  maxShots = MAX_SHOTS,
  supportsChain = false,
}: {
  shots: StoryboardShot[];
  globalFrames: number;
  onChange: (next: StoryboardShot[]) => void;
  disabled?: boolean;
  /** Server-reported ceiling; defaults to the compiled-in mirror. */
  maxShots?: number;
  /** tela 0.5.22+: show per-shot chain/refs controls. */
  supportsChain?: boolean;
}) {
  const replace = (index: number, next: StoryboardShot) => {
    const copy = shots.slice();
    copy[index] = next;
    onChange(copy);
  };
  const move = (index: number, delta: number) => {
    const target = index + delta;
    if (target < 0 || target >= shots.length) return;
    const copy = shots.slice();
    const [item] = copy.splice(index, 1);
    copy.splice(target, 0, item);
    onChange(copy);
  };
  const duplicate = (index: number) => {
    if (shots.length >= maxShots) return;
    const copy = shots.slice();
    // Copy the values but not the identity: `prompt_neg` and length overrides
    // come along, which is what "再拍一条一样的" should mean.
    copy.splice(index + 1, 0, { ...shots[index] });
    onChange(copy);
  };
  const remove = (index: number) => {
    onChange(shots.filter((_item, at) => at !== index));
  };
  const append = () => {
    if (shots.length >= maxShots) return;
    onChange([...shots, { prompt: "" }]);
  };
  const atLimit = shots.length >= maxShots;

  return (
    // `data-field` matches rule 30's board-level issues so IssueList's 定位字段
    // can bring the list into view when it has no per-shot field.
    <div className="shot-list" data-field="storyboard.shots">
      {shots.length === 0 ? (
        <EmptyState
          icon={<Plus size={24} />}
          title="还没有镜头"
          description="每个镜头写一段提示词，按顺序拼成整块故事板。"
          actions={
            <Button
              variant="primary"
              size="sm"
              icon={<Plus size={13} />}
              onClick={append}
              disabled={disabled}
            >
              添加第一个镜头
            </Button>
          }
        />
      ) : (
        shots.map((shot, index) => (
          <ShotCard
            key={index}
            shot={shot}
            index={index}
            total={shots.length}
            globalFrames={globalFrames}
            onChange={(next) => replace(index, next)}
            onMove={(delta) => move(index, delta)}
            onDuplicate={() => duplicate(index)}
            onRemove={() => remove(index)}
            disabled={disabled}
            supportsChain={supportsChain}
          />
        ))
      )}
      {shots.length > 0 && (
        <div className="row gap-2 wrap">
          <Button
            variant="secondary"
            size="sm"
            icon={<Plus size={13} />}
            onClick={append}
            disabled={disabled || atLimit}
          >
            添加镜头
          </Button>
          {atLimit && <Badge tone="warn">已达上限 {maxShots} 镜</Badge>}
        </div>
      )}
    </div>
  );
}
