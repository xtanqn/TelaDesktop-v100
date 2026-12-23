import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Clapperboard, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { api, ApiError } from "../lib/api";
import { useStoryboards } from "../lib/queries";
import { STORYBOARD_HOME_HASH, storyboardHash } from "../lib/router";
import type { StoryboardSummary } from "../lib/types";
import { toast } from "../stores/toasts";
import {
  Button,
  Card,
  CardBody,
  ConfirmDialog,
  EmptyState,
  IconButton,
  Spinner,
  usePageMeta,
} from "../components/ui";

/** `#/tools/storyboard/recent` — the saved storyboards page. */
export function StoryboardRecentPage({ onNavigate }: { onNavigate: (hash: string) => void }) {
  usePageMeta("最近的故事板", "打开、继续编辑或删除已保存的故事板");
  const queryClient = useQueryClient();
  const boardsQuery = useStoryboards();
  const [pendingDelete, setPendingDelete] = useState<StoryboardSummary | null>(null);

  const remove = useMutation({
    mutationFn: (board: StoryboardSummary) => api.deleteStoryboard(board.id),
    onSuccess: (_result, board) => {
      setPendingDelete(null);
      toast.success("故事板已删除", board.title);
      void queryClient.invalidateQueries({ queryKey: ["storyboards"] });
    },
    onError: (error) => toast.error("删除失败", error instanceof ApiError ? error.message : String(error)),
  });

  const boards = boardsQuery.data ?? [];

  return (
    <div className="page">
      <Card>
        <CardBody>
          <div className="workbench-head">
            <span className="row gap-2">
              <IconButton label="返回故事板" onClick={() => onNavigate(STORYBOARD_HOME_HASH)}>
                <ArrowLeft size={15} />
              </IconButton>
              <h2>最近的故事板</h2>
              <span className="muted small">{boardsQuery.isSuccess ? boards.length : "—"}</span>
            </span>
            <Button variant="primary" size="sm" icon={<Plus size={13} />} onClick={() => onNavigate(storyboardHash())}>
              新建故事板
            </Button>
          </div>
        </CardBody>
      </Card>

      <Card>
        <CardBody>
          {boardsQuery.isLoading && (
            <p className="muted row gap-1">
              <Spinner size={14} /> 正在读取…
            </p>
          )}
          {boardsQuery.isError && (
            <EmptyState
              compact
              icon={<Clapperboard size={22} />}
              title="故事板读取失败"
              description={
                boardsQuery.error instanceof ApiError ? boardsQuery.error.message : String(boardsQuery.error)
              }
              actions={
                <Button variant="secondary" size="sm" onClick={() => void boardsQuery.refetch()}>
                  重试
                </Button>
              }
            />
          )}
          {boardsQuery.isSuccess && boards.length === 0 && (
            <EmptyState
              compact
              icon={<Clapperboard size={22} />}
              title="还没有故事板"
              description="故事板保存在本地 config/storyboards/。"
              actions={
                <Button variant="secondary" size="sm" onClick={() => onNavigate(storyboardHash())}>
                  新建故事板
                </Button>
              }
            />
          )}
          {boards.length > 0 && (
            <ul className="checklist">
              {boards.map((board) => (
                <li key={board.id} className="checklist-item">
                  <Clapperboard size={14} className="checklist-mark" aria-hidden />
                  <span className="checklist-text">
                    <span className="checklist-title">{board.title}</span>
                    <span className="checklist-desc">
                      {board.shotCount} 镜 · 更新于 {board.updatedAt || "—"}
                    </span>
                  </span>
                  <span className="row gap-1 checklist-action">
                    <Button variant="secondary" size="sm" onClick={() => onNavigate(storyboardHash(board.id))}>
                      打开
                    </Button>
                    <IconButton
                      label={`删除故事板 ${board.title}`}
                      tone="danger"
                      onClick={() => setPendingDelete(board)}
                    >
                      <Trash2 size={13} />
                    </IconButton>
                  </span>
                </li>
              ))}
            </ul>
          )}
        </CardBody>
      </Card>

      <ConfirmDialog
        open={pendingDelete !== null}
        onOpenChange={(open) => {
          if (!open) setPendingDelete(null);
        }}
        title="删除故事板"
        description={`将删除「${pendingDelete?.title ?? ""}」。已入队的任务与产物不受影响。`}
        confirmLabel="删除"
        tone="danger"
        loading={remove.isPending}
        onConfirm={() => {
          if (pendingDelete) remove.mutate(pendingDelete);
        }}
      />
    </div>
  );
}
