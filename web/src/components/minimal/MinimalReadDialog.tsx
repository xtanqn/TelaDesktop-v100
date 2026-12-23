import { BookOpen, FolderOpen, TriangleAlert } from "lucide-react";
import type { MinimalDependency, MinimalProfile } from "../../lib/types";
import { Badge, Button, Modal } from "../ui";

const STATE_LABEL: Record<MinimalDependency["state"], string> = {
  ok: "已找到",
  missing: "缺失",
  unsupported: "布局不支持",
  unreachable: "目录层级不对",
  external: "外部目录",
};

const STATE_TONE: Record<
  MinimalDependency["state"],
  "success" | "warn" | "danger" | "neutral"
> = {
  ok: "success",
  missing: "danger",
  unsupported: "danger",
  unreachable: "warn",
  external: "warn",
};

export function MinimalReadDialog({
  open,
  onOpenChange,
  profile,
  onOpenAssets,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  profile: MinimalProfile;
  onOpenAssets: () => void;
}) {
  const { fixed } = profile;
  const tree = directoryTree(profile);

  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title={
        <span className="row gap-2">
          <BookOpen size={18} /> 极简生成 · 必读
        </span>
      }
      description="模型与采样、依赖模型与目录结构。页面可改素材、提示词、主模型、SelfLift、宽高比、分辨率、时长和模式。"
      size="lg"
      footer={
        <>
          <Button variant="ghost" icon={<FolderOpen size={14} />} onClick={onOpenAssets}>
            打开模型资产页
          </Button>
          <span className="spacer" />
          <Button variant="secondary" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
        </>
      }
    >
      <div className="minimal-read">
        <section>
          <h4>默认参数</h4>
          <dl className="minimal-read-grid">
            <ReadItem label="运行参数" value={profile.presetLabel || "官方极简 · 8 步"} />
            <ReadItem label="主模型" value={`优先使用资产页设定的默认模型；未设置时取名称包含 ${fixed.checkpointMatch} 的第一个`} />
            <ReadItem label="LoRA" value={`${fixed.lora} · ${fixed.loraMode} · ${fixed.loraStrength}`} />
            <ReadItem label="LoRA 切换" value="全能参考 → Ref2VA；其他模式 → FL2VA" />
            <ReadItem label="采样器" value={fixed.sampler} />
            <ReadItem label="步数" value={`${fixed.steps}`} />
            <ReadItem
              label="SelfLift"
              value={`${fixed.latentUpscaler} · ${fixed.stage1Steps}+${fixed.stage2Steps} · ${fixed.scale}×（默认启用，可关闭）`}
            />
            <ReadItem label="DiT 精度" value={`跟随主模型（默认 dit=${fixed.quantDit}）`} />
            <ReadItem label="宽高比 / 分辨率" value={`${fixed.aspect} / ${fixed.megapixels} MP`} />
            <ReadItem label="时长" value={`${fixed.durationS} 秒`} />
            <ReadItem label="音频" value="generate（可改为沿用 / 无）" />
            <ReadItem label="seed / 元数据" value="-1 / embed" />
          </dl>
        </section>

        <section>
          <h4>依赖模型</h4>
          <div className="minimal-dep-list">
            {profile.dependencies.map((dep) => (
              <div key={dep.key} className={`minimal-dep-row${dep.required ? "" : " is-inactive"}`}>
                <span className="minimal-dep-main">
                  <span className="minimal-dep-label">
                    {dep.label}
                    {dep.required ? (
                      <span className="muted small">
                        {" "}
                        · {dep.key === "audioVae" ? "默认必需" : "必需"}
                      </span>
                    ) : null}
                  </span>
                  <span className="mono small truncate">{dep.name || dep.expected}</span>
                  <span className="muted small">
                    {dep.dir}/ · {dep.relPath || dep.expected}
                  </span>
                </span>
                {dep.required ? (
                  <Badge tone={STATE_TONE[dep.state]}>{STATE_LABEL[dep.state]}</Badge>
                ) : (
                  <Badge tone="neutral">未使用</Badge>
                )}
              </div>
            ))}
          </div>
          <p className="field-hint row gap-1 minimal-read-note">
            <TriangleAlert size={12} />
            模型根与 ComfyUI 根顶层都会扫描；在资产页设为默认后，极简生成会直接使用默认模型路径。
          </p>
        </section>

        <section>
          <h4>目录结构</h4>
          <p className="muted small minimal-tree-root">
            模型根：<code className="mono">{profile.modelsRoot || "（未设置）"}</code>
          </p>
          <pre className="minimal-tree mono">{tree}</pre>
        </section>
      </div>
    </Modal>
  );
}

function ReadItem({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}

function directoryTree(profile: MinimalProfile): string {
  const byDir = new Map<string, string[]>();
  const selectedCheckpoint =
    profile.checkpoints.find((item) => item.selected)?.name || profile.fixed.checkpointExpected;
  for (const dep of profile.dependencies) {
    const name = dep.key === "checkpoint" ? selectedCheckpoint : dep.expected;
    const list = byDir.get(dep.dir) ?? [];
    list.push(name);
    byDir.set(dep.dir, list);
  }
  const lines = [`${profile.modelsRoot || "<模型根>"}/`];
  for (const [dir, names] of byDir) {
    lines.push(`  ${dir}/`);
    for (const name of names) lines.push(`    ${name}`);
  }
  return lines.join("\n");
}
