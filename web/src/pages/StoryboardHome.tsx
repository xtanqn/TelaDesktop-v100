import { ArrowLeft, Clapperboard, History, Plus } from "lucide-react";
import { useStoryboards } from "../lib/queries";
import { STORYBOARD_RECENT_HASH, storyboardHash } from "../lib/router";
import { Badge, Button, Card, CardBody, IconButton, usePageMeta } from "../components/ui";

/**
 * `#/tools/storyboard` — the storyboard tool entry.
 *
 * The tools page only links here; creating a board and browsing saved boards
 * are the two second-level pages below this one.
 */
export function StoryboardHomePage({ onNavigate }: { onNavigate: (hash: string) => void }) {
  usePageMeta("故事板", "新建故事板或打开最近的故事板");
  const boardsQuery = useStoryboards();
  const count = boardsQuery.data?.length ?? 0;

  return (
    <div className="page">
      <Card>
        <CardBody>
          <div className="workbench-head">
            <span className="row gap-2">
              <IconButton label="返回工具页" onClick={() => onNavigate("#/tools")}>
                <ArrowLeft size={15} />
              </IconButton>
              <Clapperboard size={18} />
              <h2>故事板</h2>
            </span>
          </div>
          <p className="muted small">
            把多镜头写成镜头卡片，一次 <code className="mono">tela render --shots</code> 出片。当前引擎各镜独立生成，不做首尾帧串接。
          </p>
        </CardBody>
      </Card>

      <div className="tools-grid">
        <Card className="tool-card">
          <CardBody>
            <div className="row gap-2">
              <Plus size={18} />
              <h3>新建故事板</h3>
            </div>
            <p className="muted small">从空白故事板开始，添加镜头、写提示词，并一次渲染整板。</p>
            <Button variant="primary" size="sm" icon={<Plus size={13} />} onClick={() => onNavigate(storyboardHash())}>
              新建故事板
            </Button>
          </CardBody>
        </Card>

        <Card className="tool-card">
          <CardBody>
            <div className="row gap-2">
              <History size={18} />
              <h3>最近的故事板</h3>
              <Badge>{boardsQuery.isSuccess ? count : "—"}</Badge>
            </div>
            <p className="muted small">打开、继续编辑或删除已保存在本地的故事板。</p>
            <Button variant="secondary" size="sm" onClick={() => onNavigate(STORYBOARD_RECENT_HASH)}>
              查看最近的故事板
            </Button>
          </CardBody>
        </Card>
      </div>
    </div>
  );
}
