"use client";

/** 对话面板（§10.2 ChatPanel）：消息流（路由徽章/计划卡引用/澄清问题）+ 输入框。 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, Loader2, Send, User } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import type { RunBrief } from "@/lib/types";

export interface ChatMessage {
  id: string;
  role: string;
  content: string;
  payload: Record<string, unknown>;
  created_at: string;
}

const RUN_STATUS_TEXT: Record<string, string> = {
  routing: "规划中…",
  awaiting_approval: "等待确认",
  executing: "执行中",
  evaluating: "验证中",
  report_ready: "已完成",
  error: "出错",
  cancelled: "已取消",
  superseded: "已作废",
};

function RoutingBadge({ routing }: { routing: { task_type: string; selected_tools: string[]; reason: string } }) {
  if (!routing) return null;
  return (
    <div className="mt-1 flex flex-wrap items-center gap-1">
      {routing.selected_tools.map((t) => (
        <Badge key={t} variant="outline" className="text-[10px] uppercase">{t}</Badge>
      ))}
      <span className="text-[10px] text-gray-400" title={routing.reason}>
        {routing.reason.slice(0, 50)}
        {routing.reason.length > 50 ? "…" : ""}
      </span>
    </div>
  );
}

export function ChatPanel({ projectId }: { projectId: string }) {
  const queryClient = useQueryClient();
  const [input, setInput] = useState("");
  const bottomRef = useRef<HTMLDivElement>(null);

  const run = useQuery({
    queryKey: ["run", projectId],
    queryFn: () => api<{ run: (RunBrief & { created_at: string }) | null }>(
      `/api/projects/${projectId}/runs/current`
    ),
    // 活动 run 期间轮询（§10.4：2s）
    refetchInterval: (q) => {
      const st = q.state.data?.run?.status;
      return st && ["routing", "awaiting_approval", "executing", "evaluating"].includes(st)
        ? 2000
        : false;
    },
  });

  const messages = useQuery({
    queryKey: ["messages", projectId],
    queryFn: () => api<ChatMessage[]>(`/api/projects/${projectId}/messages`),
    refetchInterval: () => {
      const st = run.data?.run?.status;
      return st && ["routing", "executing", "evaluating"].includes(st) ? 2000 : false;
    },
  });

  // 历史遗留的 error run（项目仍有有效报告）→ 状态条降调为中性提示
  const detail = useQuery({
    queryKey: ["project", projectId],
    queryFn: () =>
      api<{ artifacts: { kind: string; status: string }[] }>(`/api/projects/${projectId}`),
  });
  const legacyError =
    run.data?.run?.status === "error" &&
    (detail.data?.artifacts ?? []).some((a) => a.kind === "report" && a.status === "valid");

  // run 推进时刷新消息与产物
  const runStatus = run.data?.run?.status;
  useEffect(() => {
    if (runStatus && ["awaiting_approval", "report_ready", "error"].includes(runStatus)) {
      queryClient.invalidateQueries({ queryKey: ["messages", projectId] });
      queryClient.invalidateQueries({ queryKey: ["code", projectId] });
      queryClient.invalidateQueries({ queryKey: ["artifacts", projectId] });
      queryClient.invalidateQueries({ queryKey: ["project", projectId] });
    }
  }, [runStatus, projectId, queryClient]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.data?.length]);

  const send = useMutation({
    mutationFn: (content: string) =>
      api<{ run_id: string }>(`/api/projects/${projectId}/messages`, {
        method: "POST",
        body: JSON.stringify({ content }),
      }),
    onSuccess: () => {
      setInput("");
      queryClient.invalidateQueries({ queryKey: ["messages", projectId] });
      queryClient.invalidateQueries({ queryKey: ["run", projectId] });
    },
  });

  const active = run.data?.run;
  const busy = active && ["routing", "executing", "evaluating"].includes(active.status);

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* 运行状态条 */}
      {active && (
        <div className="flex items-center gap-2 border-b border-slate-100 bg-slate-50/50 px-5 py-2 text-[10px]">
          {busy ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-600" />
          ) : null}
          <span className={legacyError ? "text-gray-400" : "text-gray-500"}>
            {legacyError
              ? "上次运行中断（当前结果仍有效，可继续追问或重跑）"
              : RUN_STATUS_TEXT[active.status] ?? active.status}
          </span>
          {active.waiting_on?.type === "clarify" && (
            <span className="text-amber-600">（正在等待你的补充回答）</span>
          )}
        </div>
      )}

      {/* 消息流 */}
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-4 py-5">
        {!messages.data?.length && (
          <div className="rounded-2xl bg-indigo-50/50 p-5 text-center">
            <p className="text-sm text-gray-500">用自然语言描述你的分析问题，例如：</p>
            <p className="mt-2 text-sm font-medium text-gray-700">
              「分析不同地区的销售表现，并检验不同地区的平均销售额是否存在显著差异」
            </p>
            <p className="mt-2 text-xs text-gray-400">
              概念问题（如「什么是窗口函数」）会直接回答，不会执行代码。
            </p>
          </div>
        )}
        {messages.isLoading && <Skeleton className="h-16 w-full" />}
        {messages.data?.map((m) => (
          <div key={m.id} className={`flex gap-2 ${m.role === "user" ? "justify-end" : ""}`}>
            {m.role !== "user" && (
              <div className="mt-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-indigo-50">
                <Bot className="h-3.5 w-3.5 text-indigo-600" />
              </div>
            )}
            <div
              className={`chat-message max-w-[88%] ${
                m.role === "user"
                  ? "chat-user"
                  : "chat-assistant"
              }`}
            >
              <div className="mb-1.5 text-[9px] font-medium uppercase tracking-wider opacity-50">{m.role === "user" ? "YOU" : "DATAPILOT"}</div>
              {m.content.length > 400 ? <details className="group"><summary className="cursor-pointer list-none"><span className="line-clamp-3 whitespace-pre-wrap">{m.content.slice(0,140)}…</span><span className="mt-1 block text-[10px] opacity-60 group-open:hidden">展开完整内容 ↗</span></summary><p className="mt-2 whitespace-pre-wrap border-t border-current/10 pt-2">{m.content}</p></details> : <p className="whitespace-pre-wrap">{String(m.content)}</p>}
              {m.payload?.routing ? (
                <RoutingBadge routing={m.payload.routing as never} />
              ) : null}
            </div>
            {m.role === "user" && (
              <div className="mt-1 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-gray-200">
                <User className="h-3.5 w-3.5 text-gray-600" />
              </div>
            )}
          </div>
        ))}
        <div ref={bottomRef} />
      </div>

      {/* 输入区 */}
      <div className="border-t border-slate-100 bg-white px-4 pb-3 pt-4">
        {send.isError && (
          <p className="mb-1 text-xs text-red-600">
            {send.error instanceof Error ? send.error.message : "发送失败"}
          </p>
        )}
        <div className="flex items-end gap-2 rounded-xl border border-slate-200 bg-slate-50 p-2 focus-within:border-indigo-300 focus-within:ring-2 focus-within:ring-indigo-50">
          <Textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={
              active?.waiting_on?.type === "clarify"
                ? "输入你的回答…"
                : "描述分析任务或提问…（Enter 发送 / Shift+Enter 换行）"
            }
            rows={2}
            className="min-h-[60px] resize-none border-0 bg-transparent text-[13px] shadow-none focus-visible:ring-0 focus-visible:outline-none"
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing && !send.isPending && !busy && input.trim()) {
                e.preventDefault();
                send.mutate(input.trim());
              }
            }}
          />
          <Button
            size="icon-sm"
            aria-label="发送消息"
            className="mb-1 rounded-lg"
            disabled={!input.trim() || send.isPending || !!busy}
            onClick={() => send.mutate(input.trim())}
          >
            <Send className="h-4 w-4" />
          </Button>
        </div>
        <p className="mt-2 text-center text-[9px] text-slate-400">Enter 发送 · Shift + Enter 换行 · 分析前需确认计划</p>
      </div>
    </div>
  );
}
