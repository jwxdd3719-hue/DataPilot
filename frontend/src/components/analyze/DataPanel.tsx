"use client";

/** Analyze 工作台左侧数据区（§10.2 DataPanel）：上传、数据集列表、画像与预览入口。 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileSpreadsheet, FileText, Loader2, Trash2, UploadCloud } from "lucide-react";
import { useCallback, useState } from "react";
import { useDropzone } from "react-dropzone";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { api, getToken } from "@/lib/api";
import type { DatasetBrief } from "@/lib/types";
import { DatasetProfileDialog } from "./DatasetProfileDialog";

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

const STATUS_BADGE: Record<string, { text: string; variant: "default" | "secondary" | "destructive" | "outline" }> = {
  processing: { text: "处理中", variant: "secondary" },
  ready: { text: "就绪", variant: "default" },
  failed: { text: "失败", variant: "destructive" },
  deleted: { text: "已删除", variant: "outline" },
};

export function DataPanel({ projectId }: { projectId: string }) {
  const queryClient = useQueryClient();
  const [profileDataset, setProfileDataset] = useState<DatasetBrief | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);

  const datasets = useQuery({
    queryKey: ["datasets", projectId],
    queryFn: () => api<DatasetBrief[]>(`/api/projects/${projectId}/datasets`),
    // 画像在后台进行：有 processing 项时轮询（§10.4）
    refetchInterval: (q) =>
      q.state.data?.some((d) => d.status === "processing") ? 1500 : false,
  });

  const upload = useMutation({
    mutationFn: async (file: File) => {
      const form = new FormData();
      form.append("file", file);
      const res = await fetch(`${API_BASE}/api/projects/${projectId}/datasets`, {
        method: "POST",
        headers: { Authorization: `Bearer ${getToken()}` },
        body: form,
      });
      const body = await res.json().catch(() => null);
      if (!res.ok) {
        throw new Error(body?.error?.message ?? `上传失败（HTTP ${res.status}）`);
      }
      return body as { datasets: DatasetBrief[]; skipped_sheets: string[] };
    },
    onSuccess: (body) => {
      setUploadError(
        body.skipped_sheets.length
          ? `已跳过空工作表：${body.skipped_sheets.join("、")}`
          : null
      );
      queryClient.invalidateQueries({ queryKey: ["datasets", projectId] });
      queryClient.invalidateQueries({ queryKey: ["project", projectId] });
    },
    onError: (e) => setUploadError(e instanceof Error ? e.message : "上传失败"),
  });

  const remove = useMutation({
    mutationFn: (id: string) => api<void>(`/api/datasets/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["datasets", projectId] });
      queryClient.invalidateQueries({ queryKey: ["project", projectId] });
    },
  });

  const onDrop = useCallback(
    (files: File[]) => {
      const file = files[0];
      if (file) {
        setUploadError(null);
        if (file.size > 100 * 1024 * 1024) {
          setUploadError("文件超过 100MB 上限");
          return;
        }
        upload.mutate(file);
      }
    },
    [upload]
  );

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop,
    multiple: false,
    accept: {
      "text/csv": [".csv"],
      "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": [".xlsx"],
    },
  });

  return (
    <aside className="data-panel" aria-label="数据资源">
      <div className="flex items-center justify-between"><h3 className="text-xs font-medium text-slate-500">项目数据集</h3><span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-400">{datasets.data?.filter(d=>d.status!=="deleted").length ?? 0}</span></div>

      {/* 上传区（AC-23）*/}
      <div
        {...getRootProps()}
        className={`flex cursor-pointer flex-col items-center gap-1 rounded-xl border border-dashed bg-slate-50/70 px-3 py-6 text-center transition-colors ${
          isDragActive ? "border-blue-500 bg-blue-50" : "border-slate-200 hover:border-indigo-400 hover:bg-indigo-50/40"
        }`}
      >
        <input {...getInputProps()} />
        {upload.isPending ? (
          <Loader2 className="h-5 w-5 animate-spin text-blue-600" />
        ) : (
          <UploadCloud className="h-5 w-5 text-gray-400" />
        )}
        <p className="text-xs text-gray-500">
          {upload.isPending ? "上传中…" : "拖拽或点击上传 CSV / XLSX"}
        </p>
        <p className="text-[10px] text-gray-400">单文件 ≤ 100MB · XLSX 多表自动拆分</p>
      </div>
      {uploadError && <p className="text-xs text-red-600">{uploadError}</p>}

      {/* 数据集列表 */}
      <div className="flex-1 space-y-2 overflow-y-auto">
        {datasets.isLoading ? (
          <p className="text-xs text-gray-400">加载…</p>
        ) : !datasets.data?.length ? (
          <p className="text-xs text-gray-400">尚无数据集</p>
        ) : (
          datasets.data
            .filter((d) => d.status !== "deleted")
            .map((d) => {
              const badge = STATUS_BADGE[d.status] ?? { text: d.status, variant: "outline" as const };
              return (
                <div
                  key={d.id}
                  role="button"
                  tabIndex={0}
                  aria-label={`查看${d.name}数据画像`}
                  onKeyDown={e=>{if(e.target===e.currentTarget && (e.key==="Enter"||e.key===" ")){e.preventDefault();if(d.status==="ready")setProfileDataset(d);}}}
                  className="group flex cursor-pointer flex-wrap items-center gap-2 rounded-xl border border-indigo-100 bg-indigo-50/30 p-3 transition-colors hover:bg-indigo-50"
                  onClick={() => d.status === "ready" && setProfileDataset(d)}
                >
                  {d.format === "xlsx" ? (
                    <FileSpreadsheet className="h-4 w-4 shrink-0 text-green-600" />
                  ) : (
                    <FileText className="h-4 w-4 shrink-0 text-blue-600" />
                  )}
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-xs font-medium" title={d.name}>{d.name}</p>
                    <p className="text-[10px] text-gray-400">
                      {d.row_count != null ? `${d.row_count} 行` : "画像中…"} · {badge.text}
                    </p>
                  </div>
                  <Button
                    variant="ghost"
                    size="sm"
                    aria-label={`删除数据集${d.name}`} className="ml-auto h-6 w-6 p-0 text-slate-300 opacity-60 hover:opacity-100"
                    onClick={(e) => {
                      e.stopPropagation();
                      if (confirm(`删除数据集「${d.name}」？`)) remove.mutate(d.id);
                    }}
                  >
                    <Trash2 className="h-3 w-3 text-red-500" />
                  </Button>
                </div>
              );
            })
        )}
      </div>

      {/* 画像与预览弹窗 */}
      <Dialog open={!!profileDataset} onOpenChange={(o) => !o && setProfileDataset(null)}>
        <DialogContent className="max-w-3xl">
          {profileDataset && <DatasetProfileDialog datasetId={profileDataset.id} name={profileDataset.name} />}
        </DialogContent>
      </Dialog>
    </aside>
  );
}
