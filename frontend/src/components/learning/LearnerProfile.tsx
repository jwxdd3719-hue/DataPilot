"use client";

import {useState} from "react";
import {useMutation, useQuery, useQueryClient} from "@tanstack/react-query";
import {CalendarClock} from "lucide-react";
import {Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle} from "@/components/ui/dialog";
import {Button} from "@/components/ui/button";
import {api} from "@/lib/api";

type Skill = {
  skill: string; review_prompt: string; level: string; due: string; due_now: boolean; last: string;
  outcome: string; attempts: number; correct: number; causes: Record<string, number>;
  retention: number; half_life: number; spaced_attempts: number;
};
type Profile = {
  preferences: Record<string, string>; options: Record<string, string[]>;
  skills: Skill[]; due_count: number;
  untested: Pick<Skill, "skill" | "last" | "review_prompt">[]; target_retention: number;
};
const url = "/api/learning/profile";

function RecallCurve({item, target}: {item: Skill; target: number}) {
  const percent = (r: number) => Math.round(r * 100) + "%";
  const forecast = (days: number) => item.retention * 2 ** (-days / item.half_life);
  const path = Array.from({length: 31}, (_, i) => [i * 10, 60 - forecast(i) * 56].join(",")).join(" ");
  return <details className="rounded-lg bg-indigo-50/60 px-3 py-2">
    <summary className="cursor-pointer text-indigo-800">
      估计保留率 {percent(item.retention)} · {item.spaced_attempts < 3 ? "样本较少" : "查看曲线"}
    </summary>
    <svg className="my-2 h-16 w-full" viewBox="0 0 300 64" preserveAspectRatio="none" aria-hidden="true">
      <path d="M0 60 H300" stroke="#cbd5e1"/>
      <path d={`M0 ${60 - target * 56} H300`} stroke="#818cf8" strokeDasharray="4 4"/>
      <polyline points={path} stroke="#4f46e5" fill="none" strokeWidth="2" vectorEffect="non-scaling-stroke"/>
    </svg>
    <div className="flex justify-between"><span>今天</span><span>7 天后 {percent(forecast(7))}</span><span>30 天后 {percent(forecast(30))}</span></div>
    <p className="mt-2 leading-5">曲线假设期间不再练习，虚线为 {percent(target)} 复习目标。预计记忆半衰期约 {item.half_life.toFixed(1)} 天。</p>
  </details>;
}

export function LearnerProfile({userId, blocked, review}:{
  userId: string; blocked: string; review: (prompt: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const qc = useQueryClient();
  const key = ["learner-profile", userId];
  const query = useQuery({
    queryKey: key, queryFn: () => api<Profile>(url), refetchInterval: 300_000,
  });
  const save = useMutation({
    mutationFn: (change: {skill: string} | {key: string; value: string | null}) =>
      "skill" in change
        ? api<Profile>(url + "/skills/" + encodeURIComponent(change.skill), {method: "DELETE"})
        : api<Profile>(url + "/preferences", {method: "PATCH", body: JSON.stringify(change)}),
    onSuccess: async data => {
      await qc.cancelQueries({queryKey: key});
      qc.setQueryData(key, data);
    },
  });
  const data = query.data;
  const count = data?.due_count ?? 0;
  return <>
    <button aria-label={`学习画像，${count} 项待复习`} title="学习画像与复习计划"
      onClick={() => {setOpen(true); void query.refetch();}}
      className="relative flex items-center gap-1 rounded-lg px-1 py-2 text-xs text-slate-500 hover:bg-slate-50 hover:text-indigo-600">
      <CalendarClock size={16}/><span className="hidden sm:inline">学习画像</span>
      {count > 0 && <span className="rounded-full bg-indigo-600 px-1.5 text-[10px] text-white">{count}</span>}
    </button>
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent className="max-h-[88dvh] max-w-xl gap-5 overflow-y-auto p-5">
        <DialogHeader>
          <DialogTitle>学习画像与复习计划</DialogTitle>
          <DialogDescription>同账号各会话共享学习标签。删除会话后，系统会移除来自该会话的记录并重新计算。</DialogDescription>
        </DialogHeader>
        {query.isPending && <p>正在读取学习记录…</p>}
        {query.isError && <button onClick={() => void query.refetch()}>获取失败，点击重试</button>}
        {save.isError && <p role="alert" className="text-red-600">修改失败，请重试。</p>}
        {data && <>
          <div className="space-y-3">
            <h3 className="font-medium">讲解偏好</h3>
            {Object.entries(data.options).map(([name, options]) =>
              <div key={name} className="flex flex-wrap items-center gap-1.5 text-xs">
                <span className="mr-1 text-slate-500">{name}</span>
                {["", ...options].map(value => <button key={value} disabled={save.isPending}
                  aria-pressed={(data.preferences[name] ?? "") === value}
                  className="rounded-lg border px-2 py-1.5 aria-pressed:border-indigo-200 aria-pressed:bg-indigo-50 aria-pressed:text-indigo-700"
                  onClick={() => save.mutate({key: name, value: value || null})}>{value || "随题调整"}</button>)}
              </div>)}
          </div>
          <section className="space-y-3 border-t pt-4">
            <h3 className="flex items-center justify-between font-medium">知识点
              <span className="text-xs font-normal text-indigo-600">{count ? `${count} 项到期` : "暂无到期复习"}</span>
            </h3>
            <p className="text-xs leading-5 text-slate-500">根据历史作答和间隔估计记忆变化，保留率仅供安排复习。每题只计首次有效尝试。旧检查卡按创建日期估算，日期均为北京时间。</p>
            {!data.skills.length && !data.untested.length && <div className="rounded-xl bg-slate-50 p-4 text-xs text-slate-600">还没有可评估的作答。试试“来道练习”，再从练习卡提交你的解法。</div>}
            {blocked && !!(data.skills.length || data.untested.length) && <p className="text-xs text-amber-700">{blocked}</p>}
            {data.skills.map(s => <article key={s.skill} className="space-y-2 rounded-xl border p-3 text-xs text-slate-600">
              <div className="flex items-center justify-between gap-2">
                <strong className="text-sm text-slate-900">{s.skill}</strong>
                <span className="rounded-md bg-slate-100 px-2 py-1">{s.level}</span>
              </div>
              <p>独立答对 {s.correct} / {s.attempts} 题 · {s.last} {s.outcome}</p>
              <RecallCurve item={s} target={data.target_retention}/>
              {Object.keys(s.causes).length > 0 && <p className="text-amber-800">错因记录　{Object.entries(s.causes).map(([cause, n]) => cause + " × " + n).join("　")}</p>}
              <div className="flex flex-wrap items-center gap-2">
                <span className={s.due_now ? "text-indigo-600" : ""}>{s.due_now ? "已到期" : "下次复习"} · {s.due}</span>
                <button className="ml-auto text-slate-500 hover:text-red-600" disabled={save.isPending}
                  onClick={() => {if (window.confirm(`清除“${s.skill}”的掌握度、错因和复习安排？原会话保留。`)) save.mutate({skill: s.skill});}}>重置</button>
                <Button size="sm" disabled={!!blocked || save.isPending}
                  onClick={() => {setOpen(false); review(s.review_prompt);}}>{s.due_now ? "开始复习" : "提前练习"}</Button>
              </div>
            </article>)}
            {!!data.untested.length && <>
              <h3 className="pt-2 font-medium">接触过，待验证</h3>
              <p className="text-xs text-slate-500">这些话题缺少明确的作答结果，暂不计算掌握度。可以先做一道练习。</p>
              {data.untested.map(s => <div key={s.skill} className="flex flex-wrap items-center gap-2 border-t pt-3 text-xs">
                <span>{s.skill}</span><span className="text-slate-500">{s.last}</span>
                <button className="ml-auto text-slate-500" disabled={save.isPending}
                  onClick={() => {if (window.confirm(`移除“${s.skill}”的待验证记录？`)) save.mutate({skill: s.skill});}}>移除</button>
                <Button size="sm" variant="outline" disabled={!!blocked || save.isPending}
                  onClick={() => {setOpen(false); review(s.review_prompt);}}>练一题</Button>
              </div>)}
            </>}
          </section>
        </>}
      </DialogContent>
    </Dialog>
  </>;
}
