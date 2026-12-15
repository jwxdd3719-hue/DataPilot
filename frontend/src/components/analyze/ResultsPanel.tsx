"use client";

/** 结果区（§10.2 ResultsPanel）M2 版：SQL 产物表格（stale 徽章 + 分页）。R 结果与报告在 M3/M4。 */

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api } from "@/lib/api";
import type { ArtifactOut, PreviewPage } from "@/lib/types";
import { RResultPanel } from "./RResultPanel";
import { ReportPanel } from "./ReportPanel";

function SqlProductTable({ projectId }: { projectId: string }) {
  const artifacts = useQuery({
    queryKey: ["artifacts", projectId, "sql_product"],
    queryFn: () =>
      api<{ items: ArtifactOut[] }>(`/api/projects/${projectId}/artifacts?kind=sql_product`),
  });

  const valid = artifacts.data?.items.filter((a) => a.status === "valid") ?? [];
  const stale = artifacts.data?.items.filter((a) => a.status === "stale") ?? [];
  const current = valid[0];

  return (
    <div className="space-y-3">
      {stale.length > 0 && (
        <div className="rounded border border-amber-200 bg-amber-50 p-2 text-xs text-amber-700">
          有 {stale.length} 个已过期的历史产物（代码或依赖已更新，仅存档可查）。
        </div>
      )}
      {!current && !artifacts.isLoading && (
        <p className="text-xs text-gray-400">尚无 SQL 结果——在代码区运行 SQL 后，最新结果将显示在此。</p>
      )}
      {current && <ProductGrid artifactId={current.id} />}
    </div>
  );
}

function ProductGrid({ artifactId }: { artifactId: string }) {
  const [page, setPage] = useState(1);
  const pageSize = 20;
  const data = useQuery({
    queryKey: ["artifact-data", artifactId, page],
    queryFn: () =>
      api<PreviewPage>(`/api/artifacts/${artifactId}/data?page=${page}&page_size=${pageSize}`),
  });

  if (data.isLoading || !data.data) return <Skeleton className="h-48 w-full" />;
  const totalPages = Math.max(1, Math.ceil(data.data.total / pageSize));
  return (
    <div className="space-y-2">
      <div className="max-h-72 overflow-auto rounded border">
        <Table>
          <TableHeader>
            <TableRow>
              {data.data.columns.map((c) => (
                <TableHead key={c}>{c}</TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.data.rows.map((row, i) => (
              <TableRow key={i}>
                {data.data!.columns.map((c) => (
                  <TableCell key={c} className="whitespace-nowrap">
                    {row[c] === null || row[c] === undefined ? (
                      <span className="text-gray-300">NULL</span>
                    ) : (
                      String(row[c])
                    )}
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <div className="flex items-center justify-between text-xs text-gray-500">
        <span>
          第 {page} / {totalPages} 页 · 共 {data.data.total} 行
        </span>
        <div className="flex gap-2">
          <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => setPage(page - 1)}>
            上一页
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={page >= totalPages}
            onClick={() => setPage(page + 1)}
          >
            下一页
          </Button>
        </div>
      </div>
    </div>
  );
}

export function ResultsPanel({ projectId, defaultTab = "sql" }: { projectId: string; defaultTab?: string }) {
  return (
    <Tabs defaultValue={defaultTab} className="flex h-full min-h-0 flex-col">
      <TabsList className="w-fit gap-1 rounded-xl bg-slate-100 p-1">
        <TabsTrigger value="sql" className="px-3 py-2 text-xs">SQL 结果</TabsTrigger>
        <TabsTrigger value="r" className="px-3 py-2 text-xs">统计与图表</TabsTrigger>
        <TabsTrigger value="report" className="px-3 py-2 text-xs">报告</TabsTrigger>
      </TabsList>
      <TabsContent value="sql" className="mt-2 min-h-0 flex-1 overflow-auto">
        <SqlProductTable projectId={projectId} />
      </TabsContent>
      <TabsContent value="r" className="mt-2 min-h-0 flex-1 overflow-auto">
        <RResultPanel projectId={projectId} />
      </TabsContent>
      <TabsContent value="report" className="mt-2 min-h-0 flex-1 overflow-auto">
        <ReportPanel projectId={projectId} />
      </TabsContent>
    </Tabs>
  );
}
