"use client";
import {useState} from "react";
import {ArchiveRestore,Check,Loader2,MoreHorizontal,Pin,Plus,Search,Trash2,X} from "lucide-react";
import {Button} from "@/components/ui/button";
import {Input} from "@/components/ui/input";
import {Dialog,DialogContent,DialogDescription,DialogFooter,DialogHeader,DialogTitle} from "@/components/ui/dialog";
import {api} from "@/lib/api";
import type {Session} from "./types";

const filters=[["all","全部"],["busy","进行中"],["practice","有练习"]] as const;
type Filter=(typeof filters)[number][0];
const rowClass="block w-full px-3 py-2 text-left hover:bg-slate-50";

function ago(iso:string){
 const minutes=Math.max(0,Math.round((Date.now()-new Date(iso).getTime())/60000));
 if(minutes<1)return "刚刚";
 if(minutes<60)return `${minutes} 分钟前`;
 const hours=Math.round(minutes/60);
 if(hours<24)return `${hours} 小时前`;
 const d=new Date(iso);
 return `${d.getMonth()+1} 月 ${d.getDate()} 日`;
}

export function LearningSidebar({items,archived,activeId,onOpen,onChanged,onError,onCreate,onClose}:{
 items:Session[];archived:Session[];activeId:string;onOpen:(id:string)=>void;onChanged:()=>void;onError:(message:string)=>void;onCreate:()=>void;onClose?:()=>void;
}){
 const [query,setQuery]=useState("");const [filter,setFilter]=useState<Filter>("all");
 const [menuId,setMenuId]=useState("");const [renameId,setRenameId]=useState("");const [draft,setDraft]=useState("");
 const [confirmId,setConfirmId]=useState("");const [showArchived,setShowArchived]=useState(false);const [working,setWorking]=useState(false);
 // 会话数量是个位数，搜索与过滤在前端做，不再加一层查询参数。
 const visible=items.filter(s=>{
  const text=query.trim().toLowerCase();
  if(text&&!s.title.toLowerCase().includes(text))return false;
  return filter==="busy"?s.pending>0:filter==="practice"?s.practice>0:true;
 });
 async function run(label:string,fn:()=>Promise<unknown>){
  setWorking(true);
  try{await fn();onChanged();}catch(e){onError(e instanceof Error?e.message:`${label}失败`);}finally{setWorking(false);setMenuId("");}
 }
 const patch=(id:string,body:Record<string,unknown>)=>api(`/api/learning/conversations/${id}`,{method:"PATCH",body:JSON.stringify(body)});
 const confirmItem=items.concat(archived).find(s=>s.id===confirmId);
 return <aside className="flex h-full w-[268px] shrink-0 flex-col border-r bg-white">
  <div className="flex items-center justify-between gap-2 px-4 pb-2 pt-4">
   <span className="eyebrow text-slate-400">会话</span>
   <div className="flex items-center gap-1">
    <Button size="xs" variant="ghost" className="gap-1 text-[11px] text-indigo-600" disabled={working} onClick={onCreate}><Plus size={13}/>新会话</Button>
    {onClose&&<button aria-label="关闭会话列表" className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 md:hidden" onClick={onClose}><X size={15}/></button>}
   </div>
  </div>
  <div className="px-3 pb-2">
   <div className="relative"><Search size={13} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-300"/>
    <Input aria-label="搜索会话" value={query} onChange={e=>setQuery(e.target.value)} placeholder="搜索标题" className="h-8 rounded-lg bg-slate-50 pl-8 text-[11px] focus-visible:bg-white"/>
    {!!query&&<button aria-label="清空搜索" className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-300 hover:text-slate-500" onClick={()=>setQuery("")}><X size={12}/></button>}
   </div>
   <div className="mt-2 flex gap-1">{filters.map(([key,label])=><button key={key} aria-pressed={filter===key} onClick={()=>setFilter(key)} className={`rounded-full px-2.5 py-1 text-[10px] transition ${filter===key?"bg-indigo-50 text-indigo-600":"text-slate-400 hover:bg-slate-50"}`}>{label}</button>)}</div>
  </div>
  <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
   {!visible.length&&<p className="px-3 py-6 text-[11px] leading-6 text-slate-400">{items.length?"没有符合的会话，换个关键词或筛选。":"还没有会话，点上方“新会话”开始。"}</p>}
   <div className="space-y-0.5">{visible.map(s=>{const open=s.id===activeId;return <div key={s.id} className={`group relative rounded-xl px-1 ${open?"bg-indigo-50/70":""}`}>
    {renameId===s.id?<form className="flex items-center gap-1 px-2 py-1.5" onSubmit={e=>{e.preventDefault();const title=draft.trim();if(!title){onError("会话标题不能为空");return;}setRenameId("");run("重命名",()=>patch(s.id,{title}));}}>
     <Input autoFocus aria-label="新的会话标题" value={draft} onChange={e=>setDraft(e.target.value)} maxLength={60} className="h-7 bg-white text-[11px]"/>
     <Button type="submit" size="icon-xs" variant="ghost" aria-label="保存标题"><Check size={13}/></Button>
     <Button type="button" size="icon-xs" variant="ghost" aria-label="取消重命名" onClick={()=>setRenameId("")}><X size={13}/></Button>
    </form>:<button onClick={()=>{setMenuId("");onOpen(s.id);}} className={`w-full rounded-xl py-2.5 pl-3 pr-9 text-left transition ${open?"":"hover:bg-slate-50"}`}>
     <span className="flex items-center gap-1.5">
      {s.pinned&&<Pin size={11} className="shrink-0 text-indigo-400"/>}
      <span className={`min-w-0 flex-1 truncate text-xs ${open?"font-medium text-indigo-700":"text-slate-600"}`}>{s.title}</span>
      {!!s.pending&&<Loader2 size={11} className="shrink-0 animate-spin text-indigo-400"/>}
     </span>
     <span className="mt-1 flex items-center gap-1.5 text-[10px] text-slate-400">
      <span>{s.pending?"正在回复…":ago(s.last_turn_at)}</span>
      {!!s.turn_count&&<span className="text-slate-300">· {s.turn_count} 轮</span>}
      {!!s.practice&&<span className="text-slate-300">· 有练习</span>}
     </span>
    </button>}
    {renameId!==s.id&&<button aria-label={`会话操作：${s.title}`} aria-expanded={menuId===s.id} onClick={()=>setMenuId(menuId===s.id?"":s.id)} className="absolute right-1.5 top-2 rounded-lg p-1.5 text-slate-400 hover:bg-white hover:text-indigo-600">{menuId===s.id?<X size={13}/>:<MoreHorizontal size={13}/>}</button>}
    {menuId===s.id&&<div className="mx-2 mb-1 mt-0.5 overflow-hidden rounded-xl border bg-white text-[11px] text-slate-600 shadow-sm">
     <button className={rowClass} onClick={()=>{setRenameId(s.id);setDraft(s.title);setMenuId("");}}>重命名</button>
     <button className={rowClass} onClick={()=>run(s.pinned?"取消置顶":"置顶",()=>patch(s.id,{pinned:!s.pinned}))}>{s.pinned?"取消置顶":"置顶"}</button>
     <button className={rowClass} onClick={()=>run("归档",()=>api(`/api/learning/conversations/${s.id}/archive`,{method:"POST"}))}>归档</button>
     <button className={`${rowClass} text-rose-600`} onClick={()=>{setMenuId("");setConfirmId(s.id);}}>删除…</button>
    </div>}
   </div>;})}</div>
   {!!archived.length&&<div className="mt-3 border-t pt-3">
    <button className="flex w-full items-center justify-between px-3 text-[10px] text-slate-400 hover:text-slate-600" onClick={()=>setShowArchived(!showArchived)} aria-expanded={showArchived}>
     <span className="eyebrow">已归档 · {archived.length}</span><span>{showArchived?"收起":"展开"}</span>
    </button>
    {showArchived&&<div className="mt-1 space-y-0.5">{archived.map(s=><div key={s.id} className="group flex items-center gap-1 rounded-xl px-3 py-2 hover:bg-slate-50">
     <button className="min-w-0 flex-1 text-left" onClick={()=>{setShowArchived(false);onOpen(s.id);}}>
      <span className="block truncate text-[11px] text-slate-500">{s.title}</span>
      <span className="text-[10px] text-slate-400">{ago(s.last_turn_at)} · 只读</span>
     </button>
     <button aria-label={`恢复会话${s.title}`} title="恢复" className="rounded-lg p-1.5 text-slate-400 hover:bg-white hover:text-indigo-600" onClick={()=>run("恢复",()=>api(`/api/learning/conversations/${s.id}/restore`,{method:"POST"}))}><ArchiveRestore size={13}/></button>
     <button aria-label={`删除会话${s.title}`} title="删除" className="rounded-lg p-1.5 text-slate-400 hover:bg-white hover:text-rose-600" onClick={()=>setConfirmId(s.id)}><Trash2 size={13}/></button>
    </div>)}</div>}
   </div>}
  </div>
  <Dialog open={!!confirmId} onOpenChange={open=>{if(!open)setConfirmId("");}}>
   <DialogContent className="!max-w-md">
    <DialogHeader><DialogTitle>删除这个会话？</DialogTitle><DialogDescription>
     {confirmItem?`“${confirmItem.title}”的 ${confirmItem.turn_count} 轮对话、练习与图片会一并清除，只留下不含内容的记录。这一步不可撤销。`:"这一步不可撤销。"}
    </DialogDescription></DialogHeader>
    <p className="rounded-xl bg-slate-50 px-4 py-3 text-[11px] leading-6 text-slate-500">如果还想留着，可以先切换到该会话，把需要保存的内容复制出去。</p>
    <DialogFooter>
     <Button variant="ghost" size="sm" onClick={()=>setConfirmId("")}>取消</Button>
     <Button size="sm" variant="destructive" disabled={working} onClick={()=>{const id=confirmId;setConfirmId("");run("删除",async()=>{await api(`/api/learning/conversations/${id}`,{method:"DELETE"});if(id===activeId)onCreate();});}}>
      {working?<Loader2 size={13} className="animate-spin"/>:<Trash2 size={13}/>}删除
     </Button>
    </DialogFooter>
   </DialogContent>
  </Dialog>
 </aside>;
}
