import { Clapperboard, Layers, Mic, Paintbrush, Wand2, Wrench } from "lucide-react";
import { STORYBOARD_HOME_HASH } from "../lib/router";
import {
  Badge,
  Button,
  Card,
  CardBody,
  usePageMeta,
} from "../components/ui";

/**
 * `#/tools` — the creative toolbox. Each card opens its own tool page;
 * 新建故事板 / 最近的故事板 are the storyboard tool's second-level pages.
 */
export function ToolsPage({ onNavigate }: { onNavigate: (hash: string) => void }) {
  usePageMeta("创作工具", "故事板、提示词助手、RefMod、配音与局部重绘");

  return (
    <div className="page">
      <Card>
        <CardBody>
          <div className="workbench-head">
            <div>
              <h2>
                <Wrench size={18} /> 创作工具
              </h2>
              <p className="muted small">围绕创作流程的增强工具，复用同一套任务与资产管线。</p>
            </div>
          </div>
        </CardBody>
      </Card>

      <div className="tools-grid">
        <Card className="tool-card">
          <CardBody>
            <div className="row gap-2">
              <Clapperboard size={18} />
              <h3>故事板</h3>
              <Badge tone="success">可用</Badge>
            </div>
            <p className="muted small">
              把多镜头写成镜头卡片，一次 <code className="mono">tela render --shots</code> 出片。当前引擎各镜独立生成，不做首尾帧串接。
            </p>
            <Button variant="secondary" size="sm" onClick={() => onNavigate(STORYBOARD_HOME_HASH)}>
              打开工具
            </Button>
          </CardBody>
        </Card>

        <Card className="tool-card">
          <CardBody>
            <div className="row gap-2">
              <Wand2 size={18} />
              <h3>提示词助手</h3>
              <Badge tone="success">可用</Badge>
            </div>
            <p className="muted small">
              把一句描述编译成 MiniMax H3 规范提示词；支持 T2VA / I2VA / FL2VA / L2VA / Ref2VA，
              云端与本地模型二选一。
            </p>
            <Button variant="secondary" size="sm" onClick={() => onNavigate("#/tools/prompt")}>
              打开工具
            </Button>
          </CardBody>
        </Card>

        <Card className="tool-card">
          <CardBody>
            <div className="row gap-2">
              <Layers size={18} />
              <h3>RefMod 构建</h3>
              <Badge tone="success">可用</Badge>
            </div>
            <p className="muted small">
              从参考素材构建可复用的参考潜变量（.safetensors）。三步向导，产物直接写入模型根的{" "}
              <code className="mono">refmods/</code>。
            </p>
            <Button variant="secondary" size="sm" onClick={() => onNavigate("#/tools/refmod")}>
              打开构建器
            </Button>
          </CardBody>
        </Card>

        <Card className="tool-card">
          <CardBody>
            <div className="row gap-2">
              <Mic size={18} />
              <h3>配音</h3>
              <Badge tone="success">可用</Badge>
            </div>
            <p className="muted small">
              输入一段已有视频和提示词，只重新生成音频并重封装；画面不重绘，mp4 直接复制视频轨。
            </p>
            <Button variant="secondary" size="sm" onClick={() => onNavigate("#/tools/dub")}>
              打开配音
            </Button>
          </CardBody>
        </Card>

        <Card className="tool-card">
          <CardBody>
            <div className="row gap-2">
              <Paintbrush size={18} />
              <h3>局部重绘 · FaceFix</h3>
              <Badge tone="success">可用</Badge>
            </div>
            <p className="muted small">
              用遮罩指定重绘区域；可配合 FaceFix 裁剪放大、保留原音轨，并在完成后对比原画与结果。
            </p>
            <Button variant="secondary" size="sm" onClick={() => onNavigate("#/tools/inpaint")}>
              打开工具
            </Button>
          </CardBody>
        </Card>
      </div>
    </div>
  );
}
