import { useState } from "react";
import { DEFAULT_NAME_TEMPLATE } from "../../lib/spec";
import type { BatchRequest, FailurePolicy, Spec } from "../../lib/types";
import { Button, Input, Modal, Switch } from "../ui";

/** Backend caps a single batch at 50 expanded jobs (`JOB_BATCH_TOO_LARGE`). */
const BATCH_LIMIT = 50;

/** Comma-separated text -> numbers, dropping blanks; "" means "no axis". */
function parseNumbers(text: string): number[] | undefined {
  const values = text
    .split(/[,，\s]+/)
    .map((item) => item.trim())
    .filter(Boolean)
    .map(Number)
    .filter((item) => Number.isFinite(item));
  return values.length ? values : undefined;
}

function parseList(text: string): string[] | undefined {
  const values = text
    .split(/[,，\s]+/)
    .map((item) => item.trim())
    .filter(Boolean);
  return values.length ? values : undefined;
}

/**
 * Batch queue dialog (M4). The matrix is a cartesian product of the seed sweep
 * and the optional steps / sampler / size / cfg axes; the count shown on the
 * submit button is computed here so the 50-job cap is caught before the request
 * (the backend still rejects with `JOB_BATCH_TOO_LARGE` as the authority).
 */
export function BatchModal({
  open,
  onOpenChange,
  spec,
  onRun,
  pending,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  spec: Spec;
  onRun: (payload: Omit<BatchRequest, "spec">) => void;
  pending: boolean;
}) {
  const [tab, setTab] = useState<"matrix" | "naming" | "policy">("matrix");
  const [count, setCount] = useState(4);
  const [seedStep, setSeedStep] = useState(1);
  const [stepsText, setStepsText] = useState("");
  const [samplersText, setSamplersText] = useState("");
  const [sizesText, setSizesText] = useState("");
  const [cfgsText, setCfgsText] = useState("");
  const [template, setTemplate] = useState(spec.output.nameTemplate || DEFAULT_NAME_TEMPLATE);
  const [stopOnFailure, setStopOnFailure] = useState(false);

  const steps = parseNumbers(stepsText);
  const samplers = parseList(samplersText);
  const sizes = parseList(sizesText);
  const cfgs = parseNumbers(cfgsText);
  const perSeed = (steps?.length ?? 1) * (samplers?.length ?? 1) * (sizes?.length ?? 1) * (cfgs?.length ?? 1);
  const total = count * perSeed;
  const tooLarge = total > BATCH_LIMIT;
  const policy: FailurePolicy = stopOnFailure ? "stop" : "continue";

  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title="批量生成"
      description="同一个 Spec 在 seed / 步数 / 采样器 / 尺寸 / CFG 上展开；串行执行，不会并发占显存。"
      size="md"
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button
            variant="primary"
            disabled={tooLarge}
            loading={pending}
            onClick={() =>
              onRun({
                count,
                seedStep,
                steps,
                samplers,
                sizes,
                cfgs,
                failurePolicy: policy,
                nameTemplate: template.trim() || undefined,
              })
            }
          >
            入队 {tooLarge ? "—" : total} 个
          </Button>
        </>
      }
    >
      <div className="row gap-1" role="tablist" aria-label="批量设置">
        {(
          [
            ["matrix", "矩阵"],
            ["naming", "命名"],
            ["policy", "失败策略"],
          ] as const
        ).map(([key, label]) => (
          <Button
            key={key}
            size="sm"
            variant={tab === key ? "primary" : "ghost"}
            role="tab"
            aria-selected={tab === key}
            onClick={() => setTab(key)}
          >
            {label}
          </Button>
        ))}
      </div>

      {tab === "matrix" && (
        <div className="form-grid-2">
          <label className="field">
            <span className="field-label">seed 数量</span>
            <Input
              type="number"
              min={1}
              max={BATCH_LIMIT}
              value={count}
              onChange={(event) => setCount(Math.max(1, Math.min(BATCH_LIMIT, Number(event.target.value) || 1)))}
            />
          </label>
          <label className="field">
            <span className="field-label">seed 步进</span>
            <Input
              type="number"
              min={1}
              value={seedStep}
              onChange={(event) => setSeedStep(Math.max(1, Number(event.target.value) || 1))}
            />
          </label>
          <label className="field">
            <span className="field-label">步数（逗号分隔）</span>
            <Input
              value={stepsText}
              onChange={(event) => setStepsText(event.target.value)}
              placeholder="留空 = 当前值"
              spellCheck={false}
            />
          </label>
          <label className="field">
            <span className="field-label">采样器</span>
            <Input
              value={samplersText}
              onChange={(event) => setSamplersText(event.target.value)}
              placeholder="euler,lcm,dpmpp_2m"
              spellCheck={false}
            />
          </label>
          <label className="field">
            <span className="field-label">尺寸</span>
            <Input
              value={sizesText}
              onChange={(event) => setSizesText(event.target.value)}
              placeholder="0.32mp,0.92mp"
              spellCheck={false}
            />
          </label>
          <label className="field">
            <span className="field-label">CFG</span>
            <Input
              value={cfgsText}
              onChange={(event) => setCfgsText(event.target.value)}
              placeholder="1.0,2.5"
              spellCheck={false}
            />
          </label>
        </div>
      )}

      {tab === "naming" && (
        <label className="field">
          <span className="field-label">文件名模板</span>
          <Input
            value={template}
            onChange={(event) => setTemplate(event.target.value)}
            spellCheck={false}
            className="mono"
            aria-label="文件名模板"
          />
          <span className="muted small">
            可用 {"{mode} {seed} {steps} {frames} {size} {sampler}"}；不能含路径分隔符或 ..，不可用的模板会被校验阻断（V29）。
          </span>
        </label>
      )}

      {tab === "policy" && (
        <Switch
          checked={stopOnFailure}
          onCheckedChange={setStopOnFailure}
          label="任一任务失败就取消其余排队任务"
          description="关闭时失败任务被跳过，其余继续执行。只影响本批任务，不影响你手动开始的任务。"
        />
      )}

      <p className={tooLarge ? "warn-text small" : "muted small"}>
        共 {total} 个任务，上限 {BATCH_LIMIT}。起始 seed：
        {spec.output.seed >= 0 ? spec.output.seed : "随机（-1）时从 0 起算"}
      </p>
    </Modal>
  );
}
