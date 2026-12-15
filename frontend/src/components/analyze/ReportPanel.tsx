"use client";

/** 报告页（§10.2 ResultsPanel「报告」标签）：react-markdown 渲染 + 下载。 */

import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api, getToken } from "@/lib/api";
import type { ArtifactOut } from "@/lib/types";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

/** 报告下载（md / html 双格式，§9.1；带鉴权 blob 流）。 */
function downloadReport(artifactId: string, format: "md" | "html") {
  fetch(`${API_BASE}/api/artifacts/${artifactId}/download?format=${format}`, {
    headers: { Authorization: `Bearer ${getToken()}` },
  })
    .then((r) => r.blob())
    .then((b) => {
      const url = URL.createObjectURL(b);
      const a = document.createElement("a");
      a.href = url;
      a.download = `report.${format}`;
      a.click();
      URL.revokeObjectURL(url);
    });
}

/** 报告内图片：带鉴权 fetch → objectURL（产物接口不开放匿名）。 */
export function AuthedImg({ src, alt }: { src: string; alt: string }) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    const full = src.startsWith("http") ? src : `${API_BASE}/${src.replace(/^\//, "")}`;
    let revoke: string | null = null;
    fetch(full, { headers: { Authorization: `Bearer ${getToken()}` } })
      .then((r) => (r.ok ? r.blob() : null))
      .then((b) => {
        if (b) {
          revoke = URL.createObjectURL(b);
          setUrl(revoke);
        }
      })
      .catch(() => {});
    return () => {
      if (revoke) URL.revokeObjectURL(revoke);
    };
  }, [src]);
  if (!url) return <span role="img" aria-label={`正在加载${alt}`} className="my-2 block h-40 animate-pulse rounded-xl bg-slate-100" />;
  // eslint-disable-next-line @next/next/no-img-element
  return <img src={url} alt={alt} className="my-2 max-w-full rounded border" />;
}

export function ReportPanel({ projectId }: { projectId: string }) {
  const artifacts = useQuery({
    queryKey: ["artifacts", projectId, "report"],
    queryFn: () => api<{ items: ArtifactOut[] }>(`/api/projects/${projectId}/artifacts?kind=report`),
  });

  const reports = artifacts.data?.items ?? [];
  const current = reports.find((r) => r.status === "valid");
  const stale = reports.filter((r) => r.status === "stale");

  const markdown = useQuery({
    queryKey: ["report-md", current?.id],
    queryFn: async () => {
      const res = await fetch(`${API_BASE}/api/artifacts/${current!.id}/file`, {
        headers: { Authorization: `Bearer ${getToken()}` },
      });
      return res.text();
    },
    enabled: !!current,
  });

  if (artifacts.isLoading) return <Skeleton className="h-48 w-full" />;
  if (!current) {
    return (
      <div className="space-y-2">
        {stale.length > 0 && (
          <div className="rounded border border-amber-200 bg-amber-50 p-2 text-xs text-amber-700">
            历史报告已过期（{stale.length} 份）——上游数据或代码更新后请重跑生成新报告。
          </div>
        )}
        <p className="text-xs text-gray-400">
          尚无分析报告——通过对话发起分析并确认计划后，报告将自动生成。
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {stale.length > 0 && (
        <div className="rounded border border-amber-200 bg-amber-50 p-2 text-xs text-amber-700">
          有 {stale.length} 份过期历史报告（仅存档）。
        </div>
      )}
      <div className="flex items-center gap-2">
        <Badge>报告 · current</Badge>
        <Button size="sm" variant="outline" onClick={() => downloadReport(current!.id, "md")}>
          <Download className="mr-1 h-3.5 w-3.5" /> Markdown
        </Button>
        <Button size="sm" variant="outline" onClick={() => downloadReport(current!.id, "html")}>
          <Download className="mr-1 h-3.5 w-3.5" /> HTML（含图表）
        </Button>
      </div>

      {markdown.isLoading ? (
        <Skeleton className="h-64 w-full" />
      ) : (
        <article className="report-prose">
          <ReactMarkdown
            remarkPlugins={[remarkGfm]}
            components={{
              img: ({ src, alt }) => (
                <AuthedImg src={String(src)} alt={alt ?? ""} />
              ),
            }}
          >
            {markdown.data ?? ""}
          </ReactMarkdown>
        </article>
      )}
    </div>
  );
}
