import { useCallback, useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ListVideo, RefreshCw } from "lucide-react";
import { api, ApiError } from "../lib/api";
import type { Job } from "../lib/types";
import { useJob, useJobLogs, useJobs } from "../lib/queries";
import { toast } from "../stores/toasts";
import { Button, ConfirmDialog, EmptyState, Spinner, Tooltip, usePageMeta } from "../components/ui";
import { JobList } from "../components/queue/JobList";
import { EmptyDetail, JobDetail } from "../components/queue/JobDetail";
import { QueueActions } from "../components/queue/JobList";

const SELECTED_KEY = "tela-queue-selected";

export function QueuePage({ initialJobId = "" }: { initialJobId?: string }) {
  usePageMeta("任务队列", "运行、取消与失败诊断");

  const queryClient = useQueryClient();
  const [statusFilter, setStatusFilter] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(() => initialJobId || localStorage.getItem(SELECTED_KEY));
  const [confirmDelete, setConfirmDelete] = useState(false);

  const jobsQuery = useJobs(statusFilter);
  const jobQuery = useJob(selectedId);
  const logsQuery = useJobLogs(selectedId);

  const jobs = jobsQuery.data?.jobs ?? [];

  // Auto-select the first job once the list loads, so the page is never blank.
  useEffect(() => {
    if (selectedId) return;
    const first = jobs[0];
    if (first) setSelectedId(first.id);
  }, [jobs, selectedId]);

  useEffect(() => {
    if (selectedId) localStorage.setItem(SELECTED_KEY, selectedId);
  }, [selectedId]);

  const remember = useCallback((job: Job) => {
    void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    void queryClient.invalidateQueries({ queryKey: ["job", job.id] });
    setSelectedId(job.id);
  }, [queryClient]);

  const cancel = useMutation({
    mutationFn: (id: string) => api.cancelJob(id),
    onSuccess: (result) => {
      toast.warn("已请求取消", result.job.title);
      remember(result.job);
    },
    onError: (error) => toast.error("取消失败", error instanceof ApiError ? error.message : String(error)),
  });

  const retry = useMutation({
    mutationFn: (id: string) => api.retryJob(id),
    onSuccess: (result) => {
      toast.success("已重新入队", result.job.id);
      remember(result.job);
    },
    onError: (error) => toast.error("重试失败", error instanceof ApiError ? error.message : String(error)),
  });

  const reveal = useMutation({
    mutationFn: (id: string) => api.revealJob(id),
    onError: (error) => toast.error("无法定位产物", error instanceof ApiError ? error.message : String(error)),
  });

  const remove = useMutation({
    mutationFn: (id: string) => api.deleteJob(id),
    onSuccess: (result) => {
      toast.success("任务已删除", result.jobId);
      // The dialog is controlled: closing it is our job, not the mutation's.
      setConfirmDelete(false);
      setSelectedId(null);
      queryClient.removeQueries({ queryKey: ["job", result.jobId] });
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
    onError: (error) => toast.error("删除失败", error instanceof ApiError ? error.message : String(error)),
  });

  const selected = jobQuery.data ?? jobs.find((item) => item.id === selectedId) ?? null;
  const busy = cancel.isPending || retry.isPending;

  return (
    <div className="page queue-page">
      <div className="queue-head">
        <div>
          <h2>任务队列</h2>
          <p className="muted small">同一时刻只跑一个任务；取消会终止整棵进程树。</p>
        </div>
        <div className="row gap-2">
          <Tooltip content="重新读取队列">
            <span>
              <Button
                variant="ghost"
                size="sm"
                icon={<RefreshCw size={13} />}
                onClick={() => void jobsQuery.refetch()}
                loading={jobsQuery.isFetching}
              >
                刷新
              </Button>
            </span>
          </Tooltip>
        </div>
      </div>

      {jobsQuery.isError && (
        <EmptyState
          icon={<ListVideo size={20} />}
          title="无法读取队列"
          description={jobsQuery.error instanceof ApiError ? jobsQuery.error.message : "请检查本地服务是否仍在运行。"}
          actions={<Button onClick={() => void jobsQuery.refetch()}>重试</Button>}
        />
      )}

      <div className="queue-layout">
        <JobList
          jobs={jobs}
          selectedId={selectedId}
          statusFilter={statusFilter}
          onSelect={setSelectedId}
          onFilter={setStatusFilter}
          loading={jobsQuery.isLoading}
        />

        <div className="queue-detail-col">
          <div className="queue-detail-toolbar">
            <QueueActions
              job={selected}
              busy={busy}
              onCancel={() => selected && cancel.mutate(selected.id)}
              onRetry={() => selected && retry.mutate(selected.id)}
              onReveal={() => selected && reveal.mutate(selected.id)}
              onDelete={() => setConfirmDelete(true)}
            />
            {jobQuery.isFetching && <Spinner size={13} />}
          </div>

          {!selected ? (
            <EmptyDetail />
          ) : (
            <JobDetail
              job={selected}
              logs={logsQuery.data?.lines ?? []}
              logsLoading={logsQuery.isLoading}
              onReveal={() => selected && reveal.mutate(selected.id)}
              onOpenLibrary={() => {
                window.location.hash = "#/library";
              }}
            />
          )}
        </div>
      </div>

      <ConfirmDialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title="删除任务记录"
        description={`将删除任务「${selected?.title ?? ""}」的记录与日志。已生成的文件不会被删除。`}
        confirmLabel="删除"
        tone="danger"
        loading={remove.isPending}
        onConfirm={() => selected && remove.mutate(selected.id)}
      />
    </div>
  );
}
