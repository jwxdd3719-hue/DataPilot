import type { ReactNode } from "react";
import { ArrowRight, Check } from "lucide-react";
import { Brand } from "./Brand";
export function AuthShell({ children }: { children: ReactNode }) {
  return <main className="auth-layout">
    <section className="auth-story">
      <Brand light />
      <div className="relative z-10 my-auto max-w-lg py-16">
        <span className="eyebrow text-indigo-300">从好奇出发，学会独立思考</span>
        <h1 className="mt-6 text-5xl font-semibold leading-[1.25] tracking-tight">从每一个问题，<br />学会分析的思路。</h1>
        <p className="mt-6 max-w-sm text-base leading-8 text-slate-300">与 AI 老师一起理解代码、拆解问题，用例题与练习建立自己的分析思路。</p>
        <div className="auth-flow mt-12">
          {["提出问题", "循序练习", "学会分析"].map((x,i)=><div key={x} className="flex items-center gap-3"><span className="flex h-8 w-8 items-center justify-center rounded-full bg-white/10 text-xs text-indigo-200">{i+1}</span><span>{x}</span>{i<2 && <ArrowRight size={14} className="mx-1 text-slate-500" />}</div>)}
        </div>
        <div className="mt-10 rounded-2xl border border-white/10 bg-white/5 p-6">
          <div className="flex items-center gap-2 text-sm text-indigo-200"><Check size={16} /> 文字或图片提问，每一次尝试都有反馈</div>
          <div className="mt-6 flex h-24 items-end gap-3" aria-hidden="true">{[38,65,48,85,62,100,79,92].map((h,i)=><div key={i} style={{height:`${h}%`}} className={`flex-1 rounded-t-md ${i===5 ? "bg-indigo-400" : "bg-indigo-400/20"}`} />)}</div>
        </div>
      </div>
      <p className="relative z-10 text-xs text-slate-400">DataPilot · 数据分析学习空间</p>
    </section>
    <section className="flex min-w-0 items-center justify-center px-7 py-12"><div className="w-full max-w-sm"><div className="mb-10 lg:hidden"><Brand /></div>{children}</div></section>
  </main>;
}
