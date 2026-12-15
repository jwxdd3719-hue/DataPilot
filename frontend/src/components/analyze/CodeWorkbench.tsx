"use client";

/** 代码工作台（§10.2 CodeWorkbench）：SQL│R 标签 × CodeMirror × 版本下拉 × 保存/运行 × 执行与错误面板。

- M2：SQL 全功能（编辑/保存/执行/版本/错误）；R 标签可查看与保存（执行在 M3 实装）
- 执行状态轮询：执行进行中 1.5s（§10.4）
*/

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, CheckCircle2, Clock, Loader2, Play, RotateCcw, Save } from "lucide-react";
import { useState } from "react";
import CodeMirror from "@uiw/react-codemirror";
import { sql } from "@codemirror/lang-sql";
import { StreamLanguage } from "@codemirror/language";
import { r as rMode } from "@codemirror/legacy-modes/mode/r";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api } from "@/lib/api";
import type { CurrentCodeOut, ExecutionOut } from "@/lib/types";

const EXEC_STATUS: Record<string, { text: string; cls: string }> = {
  running: { text: "执行中", cls: "text-blue-600" },
  succeeded: { text: "成功", cls: "text-green-600" },
  failed: { text: "失败", cls: "text-red-600" },
  timeout: { text: "超时", cls: "text-amber-600" },
};

function langExtensions(lang: string) {
  return lang === "sql" ? [sql()] : [StreamLanguage.define(rMode)];
}

function CodeEditorPanel({ projectId, lang }: { projectId: string; lang: "sql" | "r" }) {
  const queryClient = useQueryClient();
  const current = useQuery({
    queryKey: ["code", projectId, lang],
    queryFn: () => api<CurrentCodeOut>(`/api/projects/${projectId}/code/${lang}`),
  });
  const [draft, setDraft] = useState<string | null>(null); // null = 未编辑（与已保存一致）
  const [selectedVersion, setSelectedVersion] = useState<string>("current");

  const save = useMutation({
    mutationFn: (content: string) =>
      api<{ id: string; version: number }>(`/api/projects/${projectId}/code/${lang}`, {
        method: "POST",
        body: JSON.stringify({ content }),
      }),
    onSuccess: () => {
      setDraft(null);
      queryClient.invalidateQueries({ queryKey: ["code", projectId, lang] });
      queryClient.invalidateQueries({ queryKey: ["artifacts", projectId] });
      queryClient.invalidateQueries({ queryKey: ["project", projectId] });
    },
  });

  const execute = useMutation({
    mutationFn: (versionId: string) =>
      api<{ execution_id: string; status: string }>(`/api/code-versions/${versionId}/execute`, {
        method: "POST",
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["code", projectId, lang] });
      queryClient.invalidateQueries({ queryKey: ["executions", projectId] });
      queryClient.invalidateQueries({ queryKey: ["artifacts", projectId] });
      queryClient.invalidateQueries({ queryKey: ["project", projectId] });
    },
  });

  const restore = useMutation({
    mutationFn: (versionId: string) =>
      api<{ id: string }>(`/api/code-versions/${versionId}/restore`, { method: "POST" }),
    onSuccess: () => {
      setDraft(null);
      queryClient.invalidateQueries({ queryKey: ["code", projectId, lang] });
    },
  });

  if (current.isLoading) return <Skeleton className="h-64 w-full" />;
  const code = current.data!;
  const effectiveContent = draft ?? code.content ?? "";
  const dirty = draft !== null && draft !== code.content;
  const currentVersionId = code.versions.find((v) => v.version === code.version)?.id;
  const latestExec = code.latest_execution;

  return (
    <div className="flex h-full flex-col gap-2">
      {/* 工具条：版本下拉 + 保存 + 运行 + 恢复 */}
      <div className="flex flex-wrap items-center gap-2">
        <Select
          value={selectedVersion}
          onValueChange={(v) => {
            setSelectedVersion(v);
            if (v === "current") {
              setDraft(code.content);
            } else {
              const hist = code.versions.find((x) => x.id === v);
              if (hist) setDraft(hist.content ?? "");
            }
          }}
        >
          <SelectTrigger className="h-8 w-44 text-xs">
            <SelectValue placeholder="版本" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="current">
              当前 · V{code.version ?? "-"}
              {dirty ? "（有未保存修改）" : ""}
            </SelectItem>
            {code.versions.map((v) => (
              <SelectItem key={v.id} value={v.id}>
                V{v.version} · {v.source} · {new Date(v.created_at).toLocaleString("zh-CN")}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        <Button
          size="sm"
          variant="outline"
          disabled={!dirty || save.isPending}
          onClick={() => draft && save.mutate(draft)}
        >
          <Save className="mr-1 h-3.5 w-3.5" /> 保存为新版本
        </Button>

        <Button
          size="sm"
          disabled={!currentVersionId || dirty || execute.isPending}
          title={dirty ? "先保存修改再运行" : "运行当前版本"}
          onClick={() => currentVersionId && execute.mutate(currentVersionId)}
        >
          {execute.isPending ? (
            <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
          ) : (
            <Play className="mr-1 h-3.5 w-3.5" />
          )}
          运行 V{code.version}
        </Button>

        {selectedVersion !== "current" && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              const vid = selectedVersion;
              if (confirm("恢复该历史版本为最新版本？")) restore.mutate(vid);
            }}
          >
            <RotateCcw className="mr-1 h-3.5 w-3.5" /> 恢复此版本
          </Button>
        )}

        <span className="ml-auto flex items-center gap-2 text-xs text-gray-400">
          {dirty ? (
            <Badge variant="outline" className="text-amber-600">未保存</Badge>
          ) : code.version ? (
            <>
              <span className="uppercase">{lang}</span> · V{code.version}
            </>
          ) : (
            <span>尚无代码</span>
          )}
        </span>
      </div>

      {/* 编辑器 */}
      <div className="min-h-0 flex-1 overflow-hidden rounded border">
        <CodeMirror
          value={effectiveContent}
          height="100%"
          theme="light"
          extensions={langExtensions(lang)}
          onChange={(v) => setDraft(v)}
          placeholder={lang === "sql" ? "-- 输入 SQL（只读环境，须以 SELECT 结尾）" : "# 输入 R 代码（M3 起可执行）"}
          basicSetup={{ lineNumbers: true, foldGutter: false }}
        />
      </div>

      {/* 最近执行状态（AC-22：错误可定位） */}
      {(execute.data || latestExec) && (
        <ExecStatus execId={(execute.data?.execution_id) ?? latestExec!.id} />
      )}
    </div>
  );
}

function ExecStatus({ execId }: { execId: string }) {
  const exec = useQuery({
    queryKey: ["execution", execId],
    queryFn: () => api<ExecutionOut>(`/api/executions/${execId}`),
    refetchInterval: (q) => (q.state.data?.status === "running" ? 1500 : false),
  });
  if (!exec.data) return null;
  const e = exec.data;
  const st = EXEC_STATUS[e.status] ?? { text: e.status, cls: "text-gray-500" };
  return (
    <div className="rounded border bg-gray-50 p-2 text-xs">
      <div className="flex items-center gap-3">
        {e.status === "succeeded" ? (
          <CheckCircle2 className="h-3.5 w-3.5 text-green-600" />
        ) : e.status === "running" ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin text-blue-600" />
        ) : (
          <AlertCircle className="h-3.5 w-3.5 text-red-600" />
        )}
        <span className={st.cls}>{st.text}</span>
        <span className="flex items-center gap-1 text-gray-400">
          <Clock className="h-3 w-3" />
          {e.duration_ms != null ? `${e.duration_ms} ms` : "…"}
        </span>
        <span className="text-gray-400">
          产物 {e.artifact_ids.length} 个
        </span>
      </div>
      {e.error && (
        <div className="mt-1 rounded bg-red-50 p-2 font-mono text-[11px] text-red-700">
          {e.error.stage}: {e.error.message}
          {e.error.line != null && <span className="ml-2">（第 {e.error.line} 行）</span>}
          {e.error.stderr_tail && (
            <pre className="mt-1 max-h-24 overflow-auto whitespace-pre-wrap text-gray-600">
              {e.error.stderr_tail}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}

export function CodeWorkbench({ projectId }: { projectId: string }) {
  return (
    <Tabs defaultValue="sql" className="flex h-full min-h-0 flex-col">
      <TabsList className="w-fit">
        <TabsTrigger value="sql" className="text-xs">SQL</TabsTrigger>
        <TabsTrigger value="r" className="text-xs">R</TabsTrigger>
      </TabsList>
      <TabsContent value="sql" className="mt-2 min-h-0 flex-1">
        <CodeEditorPanel projectId={projectId} lang="sql" />
      </TabsContent>
      <TabsContent value="r" className="mt-2 min-h-0 flex-1">
        <CodeEditorPanel projectId={projectId} lang="r" />
      </TabsContent>
    </Tabs>
  );
}
