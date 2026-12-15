"use client";
import {useEffect,useState} from "react";
import {useSaveModelSettings} from "./useModelSettings";
import {Loader2} from "lucide-react";
import {Button} from "@/components/ui/button";
import {Dialog,DialogContent,DialogDescription,DialogFooter,DialogHeader,DialogTitle} from "@/components/ui/dialog";

import type {LlmSettings} from "./types";

const effortLabels:Record<string,string>={off:"关闭",low:"低",medium:"中",high:"高"};
const effortHints:Record<string,string>={
 off:"适合简短问答，长回答可能被截断",
 low:"少量推理，响应更快",
 medium:"常规推理，讲解更稳",
 high:"最长推理，耗时与费用最高",
};

export function ModelSettings({open,onOpenChange,settings,failed,retry}:{failed:boolean;retry:()=>void;open:boolean;onOpenChange:(open:boolean)=>void;settings?:LlmSettings}){
 const save=useSaveModelSettings();
 const [model,setModel]=useState("");const [effort,setEffort]=useState("off");
 useEffect(()=>{if(open&&settings){setModel(settings.model);setEffort(settings.reasoning_effort);}},[open,settings]);
 const profile=settings?.models.find(m=>m.id===model);
 const preview=profile?.effort_preview[effort];
 const dirty=!!settings&&(model!==settings.model||effort!==settings.reasoning_effort);
 const paramText=preview?Object.entries(preview.provider_params).map(([key,value])=>`${key}=${JSON.stringify(value)}`).join("，"):"";
 return <Dialog open={open} onOpenChange={onOpenChange}>
  <DialogContent className="max-h-[85dvh] !max-w-2xl overflow-auto">
   <DialogHeader><DialogTitle>模型与思考档位</DialogTitle><DialogDescription>更改会影响当前服务中所有用户之后的新轮次。历史练习保持原样。</DialogDescription></DialogHeader>
   {!settings&&failed?<div role="alert">暂时无法读取模型配置 <Button variant="outline" onClick={retry}>重试</Button></div>:!settings?<p className="text-sm text-slate-400">读取模型档案中…</p>:<div className="space-y-5">
    <div className="space-y-2">
     <p className="eyebrow text-slate-400">{settings.provider} · {settings.llm_mode==="real"?"真实调用":"本地模拟"}</p>
     {settings.models.map(m=><button key={m.id} aria-pressed={m.id===model} onClick={()=>{setModel(m.id);if(!m.efforts.includes(effort))setEffort("off");}}
      className={`block w-full rounded-2xl border p-4 text-left transition ${m.id===model?"border-indigo-300 bg-indigo-50/40":"hover:border-indigo-200"}`}>
      <span className="flex flex-wrap items-center justify-between gap-2">
       <span className="text-sm font-medium text-slate-700">{m.label}{m.id===settings.model&&<span className="ml-2 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-normal text-emerald-700">当前生效</span>}</span>
       <span className="text-[10px] text-slate-400">{m.family}</span>
      </span>
      <span className="mt-2 flex flex-wrap gap-1.5 text-[10px]">
       {[["思考档",m.thinking?"支持":"不支持"],["题图",m.vision?"支持":"不支持"],["JSON 输出",m.json_mode?"支持":"不支持"],[`上下文 ${(m.context_tokens/1_000_000).toFixed(0)}M`,"总是"],[`输出上限 ${m.max_output_tokens.toLocaleString()}`,"tokens"]].map(([label,value])=><span key={label} className="rounded-full bg-slate-100 px-2 py-1 text-slate-500">{label} · {value}</span>)}
      </span>
      {m.rates_per_million_usd?<p className="mt-2 text-[10px] leading-5 text-slate-400">每 100 万 token 低谷价：命中 ${m.rates_per_million_usd.off_peak.hit} · 未命中 ${m.rates_per_million_usd.off_peak.miss} · 输出 ${m.rates_per_million_usd.off_peak.output}（高峰翻倍）</p>:<span className="mt-3 block text-xs text-slate-500">用量按 token 统计，费用以{settings.provider}账单为准。</span>}
     </button>)}
    </div>
    <div className="space-y-2">
     <p className="eyebrow text-slate-400">思考档位</p>
     <div className="grid gap-2 sm:grid-cols-4">{(profile?.efforts??[]).map(key=><button key={key} onClick={()=>setEffort(key)} aria-pressed={effort===key}
      className={`rounded-xl border px-3 py-3 text-left transition ${effort===key?"border-indigo-300 bg-indigo-50/40":"hover:border-indigo-200"}`}>
      <span className="block text-xs font-medium text-slate-700">{effortLabels[key]}</span>
      <span className="mt-1 block text-[10px] leading-5 text-slate-400">{key==="low"&&profile?.effort_preview.low.provider_params.reasoning_effort==="high"?"与中档推理强度相同，输出预算较小":effortHints[key]}</span>
     </button>)}</div>
     {!!profile&&!profile.thinking&&<p className="text-[11px] text-slate-500">该模型不支持思考档，只能关闭。</p>}
     {preview&&<p className="rounded-xl bg-slate-50 px-4 py-3 text-[11px] leading-6 text-slate-500">
      实际发送：<code className="font-mono text-[10px] text-slate-700">{paramText||"（无额外参数）"}</code>，输出预算 <span className="font-mono text-slate-700">{preview.output_budget_tokens.toLocaleString()}</span> tokens。
      思考档不是温度：思考模式下 provider 会忽略 temperature 采样差异。
     </p>}
    </div>
    {profile&&!profile.vision&&<p className="rounded-xl border border-amber-200 bg-amber-50/60 px-4 py-3 text-[11px] leading-6 text-amber-800">该模型档案标记为不支持题图。含图片的提问建议留在 DeepSeek V4.1 Flash，否则模型可能读不到题目内容。</p>}
    {save.isError&&<p role="alert" className="text-xs text-red-600">{save.error instanceof Error?save.error.message:"设置失败"}</p>}
    <p className="text-[10px] leading-5 text-slate-400">{settings.note} 当前契约 <span className="font-mono">{settings.contract.fp.slice(0,8)}</span>。</p>
   </div>}
   <DialogFooter>
    <Button variant="ghost" size="sm" onClick={()=>onOpenChange(false)}>关闭</Button>
    <Button size="sm" disabled={!dirty||save.isPending} onClick={()=>save.mutate({model,reasoning_effort:effort})}>{save.isPending?<Loader2 size={13} className="animate-spin"/>:null}应用</Button>
   </DialogFooter>
  </DialogContent>
 </Dialog>;
}
