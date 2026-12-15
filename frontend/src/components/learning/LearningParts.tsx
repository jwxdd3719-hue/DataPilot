"use client";
import { useEffect,useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {Check,Copy,Lightbulb,Pencil} from "lucide-react";
import {Button} from "@/components/ui/button";
import {Textarea} from "@/components/ui/textarea";
import {getToken} from "@/lib/api";
import type {Material,LearningImage} from "./types";
const API_BASE=process.env.NEXT_PUBLIC_API_URL??"http://localhost:8000";
const fields:Record<string,string>={question:"研究问题",unit:"研究对象与分析单位",variables:"变量定义与编码",cleaning:"数据清理决策",methods:"候选方法与选择理由",checks:"检查与诊断计划",limits:"解释边界与待确认事项"};
export function Markdown({text}:{text:string}) { return <div className="learning-markdown"><ReactMarkdown remarkPlugins={[remarkGfm]} components={{img:({alt})=><span className="text-xs text-slate-400">[图片：{alt??"历史图表"}，请以原始材料为准]</span>,a:({href,children})=><a href={href} target="_blank" rel="noreferrer" className="text-indigo-600 underline">{children}</a>}}>{text}</ReactMarkdown></div>; }
export function AttachedImage({image}:{image:LearningImage}) {
 const [url,setUrl]=useState("");const [failed,setFailed]=useState(false);
 useEffect(()=>{let active=true;let blobUrl="";const abort=new AbortController();setFailed(false);setUrl("");fetch(`${API_BASE}${image.url}`,{headers:{Authorization:`Bearer ${getToken()}`},signal:abort.signal}).then(r=>{if(!r.ok)throw Error();return r.blob();}).then(b=>{blobUrl=URL.createObjectURL(b);if(active)setUrl(blobUrl);else URL.revokeObjectURL(blobUrl);}).catch(()=>{if(active)setFailed(true);});return()=>{active=false;abort.abort();if(blobUrl)URL.revokeObjectURL(blobUrl);};},[image.url]);
 return url?<a href={url} target="_blank" rel="noreferrer" aria-label={`查看图片${image.name}`}><img src={url} alt={image.name} className="max-h-44 max-w-full rounded-xl border object-contain"/></a>:<span className="block rounded-xl bg-slate-100 p-4 text-xs text-slate-500">{failed?"图片暂不可用":"加载图片…"}</span>;
}
function ChoiceText({text}:{text:string}) {
 return <>{text.split(/`([^`]+)`/g).map((part,i)=>i%2?<code key={i} className="rounded bg-slate-100 px-1 py-0.5 font-mono text-[11px] text-slate-700">{part}</code>:<span key={i}>{part}</span>)}</>;
}
function CheckCard({material,busy,readOnly,onCheck}:{material:Material;busy:boolean;readOnly?:boolean;onCheck?:(id:string,body:Record<string,unknown>)=>void}) {
 const content=material.content;const choices=(content.choices??[]) as string[];const attempts=(content.attempts??[]) as {choice:number;correct:boolean}[];
 const status=String(content.status??"pending");const wrong=new Set(attempts.filter(a=>!a.correct).map(a=>a.choice));
 const picked=attempts.length?attempts[attempts.length-1].choice:null;const misread=status==="pending"&&content.last_misread?String(content.last_misread):"";
 return <div className="space-y-4">
  <div className="flex flex-wrap items-center gap-2 text-[10px]"><span className="rounded-full bg-indigo-50 px-2 py-1 text-indigo-600">刚讲的步骤 · {String(content.step??material.title)}</span><span className={`rounded-full px-2 py-1 ${status==="passed"?"bg-emerald-50 text-emerald-700":status==="dismissed"?"bg-slate-100 text-slate-500":"bg-amber-50 text-amber-700"}`}>{status==="passed"?"这一步已确认":status==="dismissed"?"已跳过":"待作答"}</span></div>
  <Markdown text={String(content.question??"")}/>
  <div className="space-y-2">{choices.map((choice,i)=><button key={i} disabled={readOnly||busy||status!=="pending"||!onCheck} onClick={()=>onCheck?.(material.id,{choice:i})} className={`block w-full rounded-xl border px-4 py-3 text-left text-xs leading-6 transition disabled:cursor-default ${status==="passed"&&i===picked?"border-emerald-200 bg-emerald-50/60 text-emerald-800":wrong.has(i)?"border-rose-100 bg-rose-50/40 text-slate-500":"border-slate-200 bg-white hover:border-indigo-200"}`}>{"ABCD"[i]} · <ChoiceText text={choice}/></button>)}</div>
  {!readOnly&&status==="pending"&&<Button variant="ghost" size="sm" disabled={busy||!onCheck} onClick={()=>onCheck?.(material.id,{dismiss:true})}>暂时跳过</Button>}
  {status==="pending"&&<p className="text-[10px] leading-5 text-slate-400">本轮检查点锚定刚讲清的这一步，不代表它是接下来要做的步骤。</p>}
  {misread&&<p className="rounded-xl border border-rose-100 bg-rose-50/50 px-4 py-3 text-xs leading-6 text-rose-700">这个选项的问题：{misread}<br/>换个选项再试一次。</p>}
  {status==="dismissed"&&<p className="text-[10px] leading-5 text-slate-400">跳过不计为答错，学习进度保持不变；会不会再检查这一步由后续讲解决定。</p>}
  {status==="passed"&&<p className="text-[10px] leading-5 text-emerald-600">判定在后端完成，本轮没有再调用模型。</p>}
 </div>;
}
export function MaterialView({material,busy,onReveal,onSave,onTry,onCheck,readOnly=false}:{material:Material;busy:boolean;readOnly?:boolean;onReveal:(id:string,action:string)=>void;onSave:(id:string,content:Record<string,unknown>)=>Promise<void>;onTry:()=>void;onCheck?:(id:string,body:Record<string,unknown>)=>void}) {
 const [editing,setEditing]=useState(false);const [draft,setDraft]=useState(material.content);const [saving,setSaving]=useState(false);const [error,setError]=useState("");const [copied,setCopied]=useState(false);
 const content=material.content;const hints=(content.revealed_hints??[]) as string[];
 async function save(){setSaving(true);setError("");try{await onSave(material.id,draft);setEditing(false);}catch(e){setError(e instanceof Error?e.message:"保存失败");}finally{setSaving(false);}}
 return <div className="space-y-5 p-5">
  <div className="flex items-start justify-between gap-3"><div><span className="eyebrow text-indigo-400">{({example:"学习例题",exercise:"轮到你了",check:"理解检查点",study_card:"分析思路",summary:"学习小结"})[material.kind]}</span><h3 className="mt-2 text-lg font-semibold text-slate-800">{material.title}</h3></div><button title="复制学习材料" aria-label="复制学习材料" className="rounded-lg p-2 text-slate-400 hover:bg-slate-100" onClick={async()=>{try{await navigator.clipboard.writeText(material.kind==="study_card"?Object.entries(fields).map(([k,v])=>`${v}\n${content[k]??""}`).join("\n\n"):String(content.question??content.text??""));setCopied(true);setTimeout(()=>setCopied(false),2000);}catch{setError("复制失败，请选择文字手动复制。");}}}>{copied?<Check size={16}/>:<Copy size={16}/>}</button></div>
  {material.kind==="check"?<CheckCard material={material} busy={busy} readOnly={readOnly} onCheck={onCheck}/>:material.kind==="exercise"?<>
   <div className="flex flex-wrap gap-2 text-[10px]"><span className="rounded-full bg-indigo-50 px-2 py-1 text-indigo-600">{String(content.knowledge??"")}</span><span className="rounded-full bg-amber-50 px-2 py-1 text-amber-700">AI 生成练习</span></div>
   <Markdown text={String(content.question??"")}/>
   <div className="rounded-xl border border-indigo-100 bg-indigo-50/40 p-4 text-xs leading-6 text-slate-500">先说说你的思路，或写下你的尝试。需要帮助时，一次查看一个提示。</div>
   {hints.map((h,i)=><section key={i} className="rounded-xl border bg-slate-50 p-4"><p className="mb-2 text-xs font-semibold text-indigo-600">提示 {i+1}</p><Markdown text={h}/></section>)}
   {!readOnly&&<div className="flex flex-wrap gap-2"><Button disabled={busy} onClick={onTry}>我来试试</Button><Button variant="outline" disabled={busy||hints.length>=Number(content.hint_count??3)} onClick={()=>onReveal(material.id,"hint")}><Lightbulb size={14}/>再提示一步</Button><Button variant="ghost" disabled={busy||!!content.answer_revealed} onClick={()=>onReveal(material.id,"answer")}>查看参考答案</Button></div>}
   {content.answer_revealed&&<section className="rounded-xl border border-emerald-100 bg-emerald-50/40 p-4"><h4 className="mb-3 text-sm font-semibold text-emerald-700">参考答案 · 根据你的请求展开</h4><Markdown text={String(content.answer??"")}/><p className="mt-3 text-[10px] text-slate-400">参考代码用于学习，未在网页中执行。</p></section>}
  </>:material.kind==="study_card"?<>
   <div className="flex items-center justify-between rounded-xl bg-indigo-50/50 px-4 py-3"><p className="text-xs text-indigo-600">分析方案可讨论、可修改</p>{!readOnly&&<Button size="sm" variant="ghost" disabled={busy} onClick={()=>{setDraft(content);setEditing(!editing);}}><Pencil size={13}/>{editing?"取消编辑":"编辑思路卡"}</Button>}</div>
   {Object.entries(fields).map(([key,label],i)=><section key={key} className="rounded-xl border border-slate-100 p-4"><h4 className="mb-2 text-xs font-semibold text-slate-700"><span className="mr-2 text-indigo-400">0{i+1}</span>{label}</h4>{editing?<Textarea aria-label={label} rows={3} value={String(draft[key]??"")} onChange={e=>setDraft({...draft,[key]:e.target.value})}/>:<Markdown text={String(content[key]??"待讨论")}/>}</section>)}
   {editing&&<Button disabled={saving} onClick={save}>{saving?"保存中…":"保存思路卡"}</Button>}
  </>:<Markdown text={String(content.text??"")}/>}
  {error&&<p role="alert" className="text-xs text-red-600">{error}</p>}
 </div>;
}
