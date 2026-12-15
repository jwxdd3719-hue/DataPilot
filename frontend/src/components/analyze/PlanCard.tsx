"use client";

/** 计划确认卡片（§4.2/附录 A）：任务理解/数据/变量/方法/分工/预期输出 + 确认/修改/取消。 */

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Pencil, XCircle } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";

export interface PlanCardContent {
  task_understanding: string;
  research_question: string;
  data_sources: { dataset_id: string; name: string; usage: string }[];
  key_variables: { name: string; role: string; type: string; description?: string }[];
  data_processing: string;
  tool_routing: Record<string, string>;
  statistical_method: {
    name: string; why: string; applicability: string[];
    diagnostics: string[]; fallback: string;
  };
  expected_outputs: string[];
  missing_info?: string[];
}

export function PlanCard({
  projectId, planId, version, content,
}: { projectId: string; planId: string; version: number; content: PlanCardContent }) {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [question, setQuestion] = useState(content.research_question);
  const [error, setError] = useState<string | null>(null);

  const refreshAll = () => {
    queryClient.invalidateQueries({ queryKey: ["messages", projectId] });
    queryClient.invalidateQueries({ queryKey: ["run", projectId] });
    queryClient.invalidateQueries({ queryKey: ["project", projectId] });
    queryClient.invalidateQueries({ queryKey: ["plans", projectId] });
    queryClient.invalidateQueries({ queryKey: ["artifacts", projectId] });
  };

  const approve = useMutation({
    mutationFn: () => api(`/api/plans/${planId}/approve`, { method: "POST" }),
    onSuccess: refreshAll,
    onError: (e) => setError(e instanceof Error ? e.message : "确认失败"),
  });

  const modify = useMutation({
    mutationFn: (changes: Record<string, unknown>) =>
      api<{ plan_id: string; version: number }>(`/api/plans/${planId}/modify`, {
        method: "POST",
        body: JSON.stringify({ changes }),
      }),
    onSuccess: () => {
      setEditing(false);
      refreshAll();
    },
    onError: (e) => setError(e instanceof Error ? e.message : "修改失败"),
  });

  const cancel = useMutation({
    mutationFn: () => api(`/api/plans/${planId}/cancel`, { method: "POST" }),
    onSuccess: refreshAll,
    onError: (e) => setError(e instanceof Error ? e.message : "取消失败"),
  });

  const m = content.statistical_method;
  return (
    <Card className="border-blue-200">
      <CardHeader className="pb-2">
        <CardTitle className="flex items-center justify-between text-sm">
          <span>分析计划 · V{version}</span>
          <span className="text-xs font-normal text-gray-400">待确认（确认后开始执行）</span>
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-3 text-xs">
        <section>
          <p className="mb-1 font-semibold text-gray-600">研究问题</p>
          {editing ? (
            <div className="space-y-2">
              <div className="space-y-1">
                <Label className="text-[10px]">研究问题</Label>
                <Input value={question} onChange={(e) => setQuestion(e.target.value)} className="text-xs" />
              </div>
              <div className="flex gap-2">
                <Button
                  size="sm"
                  onClick={() =>
                    modify.mutate({
                      research_question: question,
                      statistical_method: m, // 方法变更走高级改法（此处保真传递）
                    })
                  }
                  disabled={modify.isPending}
                >
                  保存修改
                </Button>
                <Button size="sm" variant="outline" onClick={() => setEditing(false)}>取消编辑</Button>
              </div>
            </div>
          ) : (
            <p className="rounded bg-gray-50 p-2 leading-relaxed">{content.research_question}</p>
          )}
        </section>

        <section className="grid gap-2 md:grid-cols-2">
          <div>
            <p className="mb-1 font-semibold text-gray-600">关键变量</p>
            <ul className="space-y-0.5 text-gray-600">
              {content.key_variables.map((v) => (
                <li key={v.name}>
                  <span className="font-mono">{v.name}</span>
                  <span className="text-gray-400">（{v.role} · {v.type}）</span>
                </li>
              ))}
            </ul>
          </div>
          <div>
            <p className="mb-1 font-semibold text-gray-600">数据与处理</p>
            <p className="text-gray-600">{content.data_processing}</p>
            <p className="mt-1 text-gray-400">
              数据集：{content.data_sources.map((d) => d.name).join("、")}
            </p>
          </div>
        </section>

        <section>
          <p className="mb-1 font-semibold text-gray-600">统计方法：{m?.name}</p>
          <p className="text-gray-600">{m?.why}</p>
          <p className="mt-1 text-gray-500">
            适用条件：{m?.applicability?.join("、")}
          </p>
          <p className="text-gray-500">诊断检查：{m?.diagnostics?.join("、")}</p>
          <p className="text-amber-600">前提不满足时：{m?.fallback}</p>
        </section>

        <section className="flex flex-wrap gap-1.5 text-gray-500">
          <span className="font-semibold text-gray-600">工具分工：</span>
          {Object.entries(content.tool_routing || {})
            .filter(([k]) => k !== "reason")
            .map(([k, v]) => (
              <span key={k} className="rounded bg-gray-100 px-1.5 py-0.5 text-[10px]">
                {k.toUpperCase()}：{v}
              </span>
            ))}
        </section>

        <section>
          <p className="mb-1 font-semibold text-gray-600">预期输出</p>
          <p className="text-gray-500">{content.expected_outputs?.join(" · ")}</p>
        </section>

        {error && <p className="text-red-600">{error}</p>}

        <div className="flex gap-2 border-t pt-3">
          <Button size="sm" onClick={() => approve.mutate()} disabled={approve.isPending || editing}>
            <CheckCircle2 className="mr-1 h-3.5 w-3.5 text-green-600" />
            {approve.isPending ? "启动中…" : "确认执行"}
          </Button>
          <Button size="sm" variant="outline" onClick={() => setEditing((v) => !v)} disabled={modify.isPending}>
            <Pencil className="mr-1 h-3.5 w-3.5" /> 修改计划
          </Button>
          <Button size="sm" variant="ghost" onClick={() => cancel.mutate()} disabled={cancel.isPending}>
            <XCircle className="mr-1 h-3.5 w-3.5 text-red-500" /> 取消
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}
