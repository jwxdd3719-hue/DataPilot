"use client";
import {useQuery} from "@tanstack/react-query";
import {api} from "@/lib/api";
import {Markdown,AttachedImage,MaterialView} from "./LearningParts";
import type {ArchiveData} from "./types";
export function ArchiveView({id}:{id:string}) {
 const data=useQuery({queryKey:["archive",id],queryFn:()=>api<ArchiveData>(`/api/learning/archives/${id}`),retry:1});
 if(data.isLoading)return <p className="p-5 text-sm text-slate-400">正在读取历史存档…</p>;
 if(!data.data)return <p role="alert" className="p-5 text-sm text-slate-500">存档不存在、无权访问或暂时无法读取。<button className="ml-2 underline" onClick={()=>data.refetch()}>重试</button></p>;
 const a=data.data;
 return <div className="space-y-6"><p className="text-xs text-slate-400">旧版记录仅供查阅，不参与主对话上下文。</p><h2 className="text-lg font-semibold">{a.name}</h2>
  {a.turns.map(t=><article key={t.id} className="space-y-3 border-b pb-6"><p className="whitespace-pre-wrap rounded-xl bg-indigo-50 p-4 text-sm">{t.text}</p><div className="flex flex-wrap gap-2">{t.images.map(i=><AttachedImage key={i.id} image={i}/>)}</div><Markdown text={t.reply||t.error||"原回复未完成"}/>{a.materials.filter(m=>m.turn_id===t.id).map(m=><details key={m.id} className="rounded-xl border"><summary className="cursor-pointer p-4 text-sm">{m.title}</summary><MaterialView material={m} busy readOnly onReveal={()=>{}} onSave={async()=>{}} onTry={()=>{}}/></details>)}</article>)}
  {a.messages.length>0&&<details><summary className="cursor-pointer text-sm">旧版分析对话（{a.messages.length}条）</summary>{a.messages.map((m,i)=><div key={i} className="my-4"><p className="text-xs text-slate-400">{m.role==="user"?"你":"DataPilot"}</p><Markdown text={m.content}/></div>)}</details>}
  {a.reports.map((r,i)=><details key={r.id} className="rounded-xl border p-4"><summary className="cursor-pointer text-sm">历史报告 {i+1} · {r.status==="stale"?"已过期 · 存档可查":"原版结果"}</summary><Markdown text={r.markdown}/></details>)}
  {!a.turns.length&&!a.messages.length&&!a.reports.length&&<p className="text-sm text-slate-400">这个历史主题没有保存的教学记录。</p>}
 </div>;
}
