import { ExternalLink, Wand2 } from "lucide-react";
import type { Spec } from "../../lib/types";
import { Button, Modal } from "../ui";
import { PromptAssistantPanel } from "./PromptAssistantPanel";

export function PromptOptimizeDialog({
  open,
  spec,
  onClose,
  onApply,
  onOpenTool,
}: {
  open: boolean;
  spec: Spec;
  onClose: () => void;
  onApply: (text: string) => void;
  onOpenTool: () => void;
}) {
  return (
    <Modal
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
      title={
        <span className="row gap-2">
          <Wand2 size={18} /> 提示词助手
        </span>
      }
      description="第 1 步完成素材理解（可跳过），第 2 步编辑参数并生成，第 3 步检查结果后应用。"
      size="xl"
      footer={
        <>
          <Button variant="ghost" icon={<ExternalLink size={14} />} onClick={onOpenTool}>
            在工具中心打开
          </Button>
          <span className="spacer" />
          <Button variant="secondary" onClick={onClose}>
            关闭
          </Button>
        </>
      }
    >
      {open && (
        <PromptAssistantPanel
          spec={spec}
          variant="dialog"
          onApply={onApply}
          onOpenSettings={() => {
            window.location.hash = "#/settings/prompt";
          }}
        />
      )}
    </Modal>
  );
}
