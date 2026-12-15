"use client";

/** R 结果区（§10.2 ResultsPanel「统计与图表」标签）：统计卡片 + 诊断表 + 事后检验 + 图表。 */

import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, XCircle } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from "@/components/ui/table";
import { AuthedImg } from "./ReportPanel";
import { api, getToken } from "@/lib/api";
import type { ArtifactOut } from "@/lib/types";

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

interface RResult {
  method: string;
  inputs: { dependent?: string; group?: string; n?: number; groups?: string[] };
  statistics: Record<string, number>;
  posthoc?: { pair: string; estimate: number; p_adj: number }[];
  diagnostics: { name: string; statistic?: number; p_value?: number; passed?: boolean; note?: string }[];
  tables?: { name: string; columns: string[]; rows: (string | number)[][] }[];
  narrative: string;
  charts: string[];
}

function StatCard({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="min-w-0 rounded-xl border border-slate-100 bg-slate-50/70 p-4">
      <p className="break-words text-[10px] uppercase tracking-wide text-slate-400">{label}</p>
      <p className="mt-2 break-words font-mono text-base font-semibold text-slate-800">{value}</p>
      {sub && <p className="text-[10px] text-gray-400">{sub}</p>}
    </div>
  );
}

function fmt(v: number | undefined | null): string {
  if (v == null) return "—";
  if (typeof v !== "number") return String(v);
  if (v !== 0 && (Math.abs(v) < 0.001 || Math.abs(v) >= 1e6)) return v.toExponential(3);
  return v.toFixed(4).replace(/\.?0+$/, "");
}

export function RResultPanel({ projectId }: { projectId: string }) {
  const artifacts = useQuery({
    queryKey: ["artifacts", projectId, "r_result"],
    queryFn: () => api<{ items: ArtifactOut[] }>(`/api/projects/${projectId}/artifacts?kind=r_result`),
  });

  const valid = artifacts.data?.items.filter((a) => a.status === "valid") ?? [];
  const stale = artifacts.data?.items.filter((a) => a.status === "stale") ?? [];
  const current = valid[0];

  const result = useQuery({
    queryKey: ["r-result", current?.id],
    queryFn: async (): Promise<RResult> => {
      const token = getToken();
      const res = await fetch(`${API_BASE}/api/artifacts/${current!.id}/file?normalized=true`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      return res.json();
    },
    enabled: !!current,
  });

  if (artifacts.isLoading) return <Skeleton className="h-40 w-full" />;
  if (!current) {
    return (
      <div className="space-y-2">
        {stale.length > 0 && (
          <div className="rounded border border-amber-200 bg-amber-50 p-2 text-xs text-amber-700">
            有 {stale.length} 个已过期的 R 结果（上游数据或代码已更新，重跑 R 后恢复）。
          </div>
        )}
        <p className="text-xs text-gray-400">尚无 R 统计结果——在代码区 R 标签运行分析代码后，结果将显示在此。</p>
      </div>
    );
  }

  if (result.isLoading || !result.data) return <Skeleton className="h-40 w-full" />;
  const r = result.data;

  return (
    <div className="space-y-4">
      {stale.length > 0 && (
        <div className="rounded border border-amber-200 bg-amber-50 p-2 text-xs text-amber-700">
          有 {stale.length} 个已过期的历史结果（仅存档）。
        </div>
      )}

      {/* 方法与统计卡片 */}
      <div>
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <Badge>{r.method}</Badge>
          {r.inputs.n != null && (
            <span className="text-xs text-gray-400">
              n = {r.inputs.n} · 因变量 {r.inputs.dependent} · 分组 {r.inputs.group}
            </span>
          )}
        </div>
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-3">
          {Object.entries(r.statistics).map(([k, v]) => (
            <StatCard key={k} label={k} value={fmt(v)} />
          ))}
        </div>
      </div>

      {/* 诊断表（AC-29 数据源） */}
      {r.diagnostics?.length > 0 && (
        <div>
          <h4 className="mb-1 text-xs font-semibold text-gray-600">前提诊断</h4>
          <div className="overflow-auto rounded-xl border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>诊断项</TableHead>
                  <TableHead className="text-right">统计量</TableHead>
                  <TableHead className="text-right">p 值</TableHead>
                  <TableHead className="text-center">判定</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {r.diagnostics.map((d, i) => (
                  <TableRow key={i}>
                    <TableCell>{d.name}{d.note && <p className="mt-1 text-xs text-gray-400">{d.note}</p>}</TableCell>
                    <TableCell className="text-right font-mono">{fmt(d.statistic)}</TableCell>
                    <TableCell className="text-right font-mono">{fmt(d.p_value)}</TableCell>
                    <TableCell className="text-center">
                      {d.passed == null ? (
                        <span className="text-xs text-gray-400">未判定</span>
                      ) : d.passed ? (
                        <span className="inline-flex items-center gap-1 text-xs text-green-600">
                          <CheckCircle2 className="h-3.5 w-3.5" /> 满足
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 text-xs text-red-600">
                          <XCircle className="h-3.5 w-3.5" /> 不满足
                        </span>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </div>
      )}

      {/* 事后检验 */}
      {(r.posthoc?.length ?? 0) > 0 && (
        <div>
          <h4 className="mb-1 text-xs font-semibold text-gray-600">事后检验（Tukey 校正）</h4>
          <div className="overflow-auto rounded-xl border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>组间对比</TableHead>
                  <TableHead className="text-right">差值估计</TableHead>
                  <TableHead className="text-right">校正 p 值</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {r.posthoc?.map((p, i) => (
                  <TableRow key={i}>
                    <TableCell>{p.pair}</TableCell>
                    <TableCell className="text-right font-mono">{fmt(p.estimate)}</TableCell>
                    <TableCell className={`text-right font-mono ${p.p_adj < 0.05 ? "font-semibold" : ""}`}>
                      {fmt(p.p_adj)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </div>
      )}

      {/* 描述统计表 */}
      {r.tables?.map((t, ti) => (
        <div key={ti}>
          <h4 className="mb-1 text-xs font-semibold text-gray-600">{t.name}</h4>
          <div className="overflow-auto rounded-xl border">
            <Table>
              <TableHeader>
                <TableRow>
                  {t.columns.map((c) => <TableHead key={c}>{c}</TableHead>)}
                </TableRow>
              </TableHeader>
              <TableBody>
                {t.rows.map((row, i) => (
                  <TableRow key={i}>
                    {row.map((cell, j) => (
                      <TableCell key={j} className="font-mono">{String(cell)}</TableCell>
                    ))}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </div>
      ))}

      {/* 图表 */}
      {r.charts?.length > 0 && (
        <div className="space-y-2">
          <h4 className="text-xs font-semibold text-gray-600">图表</h4>
          {r.charts.map((c) => (
            <AuthedImg
              key={c}
              src={`${API_BASE}/api/artifacts/${current.id}/file?name=${encodeURIComponent(c)}`}
              alt={c}
            />
          ))}
        </div>
      )}

      <p className="rounded bg-gray-50 p-3 text-xs leading-relaxed text-gray-600">{r.narrative}</p>
    </div>
  );
}
