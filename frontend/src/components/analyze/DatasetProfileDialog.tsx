"use client";

/** 数据集画像弹窗（§5.1 DataPanel「画像弹窗」）：字段/缺失/重复 + 分页预览。 */

import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2 } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DialogHeader, DialogTitle } from "@/components/ui/dialog";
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
import type { DatasetDetail, PreviewPage } from "@/lib/types";

const TYPE_TEXT: Record<string, string> = {
  numeric: "数值",
  date: "日期",
  boolean: "布尔",
  string: "文本",
};

export function DatasetProfileDialog({ datasetId, name }: { datasetId: string; name: string }) {
  const [page, setPage] = useState(1);
  const pageSize = 20;

  const detail = useQuery({
    queryKey: ["dataset", datasetId],
    queryFn: () => api<DatasetDetail>(`/api/datasets/${datasetId}`),
  });

  const preview = useQuery({
    queryKey: ["dataset-preview", datasetId, page],
    queryFn: () =>
      api<PreviewPage>(`/api/datasets/${datasetId}/preview?page=${page}&page_size=${pageSize}`),
    enabled: !!detail.data && detail.data.status === "ready",
  });

  if (detail.isLoading) {
    return (
      <>
        <DialogHeader>
          <DialogTitle>{name}</DialogTitle>
        </DialogHeader>
        <div className="space-y-2">
          <Skeleton className="h-6 w-2/3" />
          <Skeleton className="h-24 w-full" />
        </div>
      </>
    );
  }
  if (detail.isError || !detail.data?.profile) {
    return (
      <>
        <DialogHeader>
          <DialogTitle>{name}</DialogTitle>
        </DialogHeader>
        <p className="text-sm text-red-600">画像不可用（{detail.data?.status ?? "未知错误"}）</p>
      </>
    );
  }

  const p = detail.data.profile;
  const totalMissing = p.columns.reduce((s, c) => s + c.missing_count, 0);
  const totalPages = Math.max(1, Math.ceil((preview.data?.total ?? 1) / pageSize));

  return (
    <>
      <DialogHeader>
        <DialogTitle className="flex items-center gap-2">
          {name}
          <span className="text-xs font-normal text-gray-500">
            {p.row_count} 行 × {p.column_count} 列
          </span>
        </DialogTitle>
      </DialogHeader>

      <Tabs defaultValue="profile">
        <TabsList>
          <TabsTrigger value="profile">数据画像</TabsTrigger>
          <TabsTrigger value="preview">数据预览</TabsTrigger>
        </TabsList>

        <TabsContent value="profile" className="space-y-3">
          {/* 质量概要（AC-24/25 摘要）*/}
          <div className="flex flex-wrap gap-2 text-xs">
            <Badge variant={totalMissing ? "secondary" : "default"}>
              {totalMissing ? `缺失值 ${totalMissing}` : "无缺失值"}
            </Badge>
            <Badge variant={p.full_row_duplicates ? "secondary" : "default"}>
              {p.full_row_duplicates ? `重复行 ${p.full_row_duplicates}` : "无重复行"}
            </Badge>
            {p.warnings.map((w, i) => (
              <Badge key={i} variant="outline" className="gap-1 text-amber-600">
                <AlertTriangle className="h-3 w-3" /> {w}
              </Badge>
            ))}
            {!p.warnings.length && (
              <Badge variant="outline" className="gap-1 text-green-600">
                <CheckCircle2 className="h-3 w-3" /> 数据质量良好
              </Badge>
            )}
          </div>

          {/* 字段画像表 */}
          <div className="max-h-80 overflow-y-auto rounded border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>字段</TableHead>
                  <TableHead>类型</TableHead>
                  <TableHead className="text-right">缺失</TableHead>
                  <TableHead className="text-right">唯一值</TableHead>
                  <TableHead className="text-right">均值</TableHead>
                  <TableHead className="text-right">最小 / 最大</TableHead>
                  <TableHead className="text-right">离群值</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {p.columns.map((c) => (
                  <TableRow key={c.name}>
                    <TableCell className="font-medium">
                      {c.name}
                      {c.is_constant && (
                        <span className="ml-1 text-[10px] text-amber-600">常量</span>
                      )}
                    </TableCell>
                    <TableCell>{TYPE_TEXT[c.type] ?? c.type}</TableCell>
                    <TableCell className={`text-right ${c.missing_count ? "text-amber-600" : ""}`}>
                      {c.missing_count}
                      {c.missing_rate > 0 && (
                        <span className="text-[10px] text-gray-400">
                          {" "}
                          ({(c.missing_rate * 100).toFixed(0)}%)
                        </span>
                      )}
                    </TableCell>
                    <TableCell className="text-right">{c.unique_count}</TableCell>
                    <TableCell className="text-right">{c.mean ?? "—"}</TableCell>
                    <TableCell className="text-right">
                      {c.min != null ? `${c.min} / ${c.max}` : "—"}
                    </TableCell>
                    <TableCell className="text-right">{c.outlier_count ?? "—"}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </TabsContent>

        <TabsContent value="preview" className="space-y-2">
          {preview.isLoading || !preview.data ? (
            <Skeleton className="h-48 w-full" />
          ) : (
            <>
              <div className="max-h-80 overflow-auto rounded border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      {preview.data.columns.map((c) => (
                        <TableHead key={c}>{c}</TableHead>
                      ))}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {preview.data.rows.map((row, i) => (
                      <TableRow key={i}>
                        {preview.data!.columns.map((c) => (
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
                  第 {page} / {totalPages} 页 · 共 {preview.data.total} 行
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
            </>
          )}
        </TabsContent>
      </Tabs>
    </>
  );
}
