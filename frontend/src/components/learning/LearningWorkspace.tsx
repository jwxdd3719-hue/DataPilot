"use client";
import {useCallback,useEffect,useRef,useState,type ClipboardEvent,type DragEvent} from "react";
import {useRouter} from "next/navigation";
import {useInfiniteQuery,useMutation,useQuery,useQueryClient,type InfiniteData} from "@tanstack/react-query";
import {Archive,ArrowUpRight,BookOpen,ChevronDown,ImagePlus,Loader2,LogOut,Menu,RefreshCw,Send,Settings,Sparkles,X} from "lucide-react";
import {Button} from "@/components/ui/button";
import {Textarea} from "@/components/ui/textarea";
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription} from "@/components/ui/dialog";
import {Brand} from "@/components/workspace/Brand";
import {useAuth} from "@/lib/store";
import {api,getToken} from "@/lib/api";
import {Markdown,AttachedImage,MaterialView} from "./LearningParts";
import {ArchiveView} from "./ArchiveView";
import {LearningSidebar} from "./LearningSidebar";
import {useModelSettings} from "./useModelSettings";
import {LearnerProfile} from "./LearnerProfile";
import {ModelSettings} from "./ModelSettings";
import {StatusLine} from "./LearningStatus";
import {useTurnPreview} from "./useTurnPreview";
import {useReplyPlayback} from "./useReplyPlayback";
import {agentNames,type LearningState,type LearningTurn,type Material,type Session,type Usage} from "./types";

const API_BASE=process.env.NEXT_PUBLIC_API_URL??"http://localhost:8000";
const actions=[["example","举个例子"],["practice","来道练习"],["card","整理分析思路"],["summary","学习小结"]];
const actionText:Record<string,string>={example:"请用一个相关的小例子讲解。",practice:"请根据当前知识点出一道类似的练习题，先不要给答案。",card:"请把我们讨论的问题整理成一张分析思路卡。",summary:"请总结我们讨论过的知识点和需要注意的误区。"};
interface Pending {key:string;file:File;url:string;id?:string}

function PendingReply({turn, text}:{turn:LearningTurn;text:string}){
 const caption=text?"正在回复…":turn.calls?.some(c=>c.status==="completed")
  ?"正在生成讲解…":"正在理解问题、安排教学…";
 return <>
  {text&&<div className="whitespace-pre-wrap break-words text-sm leading-7 text-slate-700" aria-label="正在逐字显示的回复">{text}</div>}
  <p role="status" className="flex items-center gap-2 py-3 text-xs text-slate-400">
   <Loader2 aria-hidden="true" size={14} className="animate-spin motion-reduce:animate-none"/>{caption}
  </p>
 </>;
}

function TurnReply({turn, draft, follow}:{turn:LearningTurn;draft:string;follow:()=>void}){
 const [animate]=useState(turn.status==="processing");
 const pending=turn.status==="processing";
 const target=pending?draft:turn.reply;
 const visible=useReplyPlayback(target,animate);
 const playing=pending||visible!==target;
 useEffect(()=>{if(animate&&visible)follow();},[animate,visible,follow]);
 const content=playing?<PendingReply turn={turn} text={visible}/>:<Markdown text={target}/>;
 if(!pending&&(turn.action==="hint"||turn.action==="answer")){
  return <details open={animate||undefined} className="rounded-xl border bg-white p-4">
   <summary className="cursor-pointer text-xs font-medium text-indigo-600">{turn.action==="hint"?"练习提示":"参考答案"} · 已在原题展开，也可点此查看</summary>
   {content}
  </details>;
 }
 return content;
}

export function LearningWorkspace(){
 const router=useRouter();const qc=useQueryClient();const {user,hydrated,logout}=useAuth();
 const [input,setInput]=useState("");const [pending,setPending]=useState<Pending[]>([]);const pendingRef=useRef<Pending[]>([]);
 const [error,setError]=useState("");const [selected,setSelected]=useState<Material|null>(null);const [archive,setArchive]=useState(false);const [archiveId,setArchiveId]=useState("");const [dragging,setDragging]=useState(false);
 const [activeId,setActiveId]=useState("");const [navOpen,setNavOpen]=useState(false);const [settingsOpen,setSettingsOpen]=useState(false);
 const requestKey=useRef("");const fileRef=useRef<HTMLInputElement>(null);const textRef=useRef<HTMLTextAreaElement>(null);const scrollRef=useRef<HTMLDivElement>(null);const nearBottom=useRef(true);const bottom=useRef<HTMLDivElement>(null);
 useEffect(()=>{if(hydrated&&!user)router.replace("/login");},[hydrated,user,router]);
 // 兼容入口：首次进入沿用后端给出的会话（老数据在这里变成"默认会话"），之后的切换都按 id 走。
 // 不缓存这个应答：组件重新挂载时如果吃到旧缓存，用户会被无声地带回上一个会话，看不见自己刚新建的那个。
 const bootstrap=useQuery({queryKey:["conversation-bootstrap",user?.id],queryFn:()=>api<{id:string}>("/api/learning/conversation",{method:"POST"}),enabled:!!user&&!activeId,refetchOnMount:"always",retry:1});
 useEffect(()=>{if(bootstrap.data&&!activeId)setActiveId(bootstrap.data.id);},[bootstrap.data,activeId]);
 const sessions=useQuery({queryKey:["conversations",user?.id],queryFn:()=>api<{items:Session[]}>("/api/learning/conversations"),enabled:!!user&&!!activeId});
 const archived=useQuery({queryKey:["conversations-archived",user?.id],queryFn:()=>api<{items:Session[]}>("/api/learning/conversations?archived=true"),enabled:!!user&&!!activeId});
 const llm=useModelSettings(!!user);
 const state=useInfiniteQuery({queryKey:["conversation",user?.id,activeId],initialPageParam:null as string|null,
  queryFn:({pageParam})=>api<LearningState>(`/api/learning/conversations/${activeId}${pageParam?`?before=${pageParam}`:""}`),
  getNextPageParam:last=>last.next_cursor??undefined,enabled:!!user&&!!activeId,
  refetchInterval:q=>q.state.data?.pages[0]?.turns.some(t=>t.status==="processing")?3500:false});
 const archives=useQuery({queryKey:["archives",user?.id],queryFn:()=>api<{items:{id:string;name:string}[]}>(`/api/learning/archives`),enabled:archive&&!!user});
 const pages=state.data?.pages??[];
 const turns=Array.from(new Map([...pages].reverse().flatMap(p=>p.turns).map(t=>[t.id,t])).values()).sort((a,b)=>a.created_at.localeCompare(b.created_at)||a.id.localeCompare(b.id));
 const materials=Array.from(new Map([...pages].reverse().flatMap(p=>p.materials).map(m=>[m.id,m])).values());
 const pendingTurn=turns.find(t=>t.status==="processing");const busy=!!pendingTurn;const last=turns[turns.length-1];
 const items=sessions.data?.items??[];const archivedItems=archived.data?.items??[];
 const activeSession=items.concat(archivedItems).find(s=>s.id===activeId);const readOnly=!!activeSession?.archived_at;
 const otherBusy=items.some(s=>s.pending>0&&s.id!==activeId);
 const usage=useQuery({queryKey:["conversation-usage",user?.id,activeId],queryFn:()=>api<Usage>(`/api/learning/conversations/${activeId}/usage`),enabled:!!user&&!!activeId});
 const refresh=useCallback(()=>{qc.invalidateQueries({queryKey:["conversation",user?.id,activeId]});qc.invalidateQueries({queryKey:["conversations",user?.id]});qc.invalidateQueries({queryKey:["conversation-usage",user?.id,activeId]});},[qc,user?.id,activeId]);
 const streamUrl=user&&activeId&&pendingTurn?`${API_BASE}/api/learning/conversations/${activeId}/turns/${pendingTurn.id}/events`:null;
 const preview=useTurnPreview(streamUrl,refresh);
 const followReply=useCallback(()=>{if(nearBottom.current)bottom.current?.scrollIntoView({behavior:"auto",block:"nearest"});},[]);
 function showAcceptedTurn(sessionId:string, turn:LearningTurn, retry=false){
  qc.setQueryData<InfiniteData<LearningState,string|null>>(["conversation",user?.id,sessionId],previous=>{
   const first=previous?.pages[0]??{id:sessionId,turns:[],materials:[],state:{},next_cursor:null};
   const match=first.turns.find(item=>item.id===turn.id);
   if(match&&(!retry||match.status!=="error"))return previous;
   const updated={...first,turns:[...first.turns.filter(item=>item.id!==turn.id),turn]};
   return {pageParams:previous?.pageParams??[null],pages:[updated,...(previous?.pages.slice(1)??[])]};
  });
 }
 // 两份列表分开缓存，归档/恢复后都要失效，否则只读状态要等页面重新挂载才生效。
 const reloadLists=useCallback(()=>{qc.invalidateQueries({queryKey:["learner-profile",user?.id]});qc.invalidateQueries({queryKey:["conversations",user?.id]});qc.invalidateQueries({queryKey:["conversations-archived",user?.id]});qc.invalidateQueries({queryKey:["conversation-usage",user?.id,activeId]});},[qc,user?.id,activeId]);
 // 本轮从"进行中"转为结束时刷新列表：侧栏的 pending 与"另一个会话正在回复"只能来自后端计数，不能停在上一帧。
 const wasBusy=useRef(false);
 useEffect(()=>{if(wasBusy.current&&!busy)reloadLists();wasBusy.current=busy;},[busy,reloadLists]);
 useEffect(()=>{if(nearBottom.current)bottom.current?.scrollIntoView({behavior:"smooth",block:"nearest"});},[turns.length,last?.status,last?.calls?.length]);
 useEffect(()=>{pendingRef.current=pending;},[pending]);
 useEffect(()=>()=>{pendingRef.current.forEach(p=>URL.revokeObjectURL(p.url));},[]);
 function clearDraft(){pendingRef.current.forEach(p=>URL.revokeObjectURL(p.url));setPending([]);setInput("");setSelected(null);requestKey.current="";}
 function openSession(id:string){if(id===activeId){setNavOpen(false);return;}clearDraft();setError("");setActiveId(id);setNavOpen(false);nearBottom.current=true;}
 const createSession=useMutation({mutationFn:()=>api<{id:string}>("/api/learning/conversations",{method:"POST",body:"{}"}),
  onSuccess:s=>{clearDraft();setError("");setActiveId(s.id);reloadLists();},onError:e=>setError(e instanceof Error?e.message:"新建会话失败")});
 const restore=useMutation({mutationFn:()=>api(`/api/learning/conversations/${activeId}/restore`,{method:"POST"}),onSuccess:reloadLists,onError:e=>setError(e instanceof Error?e.message:"恢复失败")});
 function addFiles(files:File[]){
  if(busy||send.isPending||readOnly)return;setError("");
  if(pending.length+files.length>3){setError("每条消息最多3张图片。");return;}
  if(files.some(f=>!["image/jpeg","image/png","image/webp"].includes(f.type)||f.size>10*1024*1024)){setError("请选择不超过10MB的 JPEG、PNG 或 WebP 图片。");return;}
  setPending(p=>[...p,...files.map(file=>({key:crypto.randomUUID(),file,url:URL.createObjectURL(file)}))]);requestKey.current="";
 }
 async function removePending(key:string){
  const item=pending.find(p=>p.key===key);
  if(item?.id){try{await api(`/api/learning/images/${item.id}`,{method:"DELETE"});}catch(e){setError(e instanceof Error?e.message:"移除失败");return;}}
  if(item)URL.revokeObjectURL(item.url);setPending(p=>p.filter(x=>x.key!==key));requestKey.current="";
 }
 const send=useMutation({mutationFn:async({text,action="message"}:{text:string;action?:string})=>{
  setError("");const ids:string[]=[];
  for(const item of pending){
   let id=item.id;
   if(!id){const form=new FormData();form.append("file",item.file);const r=await fetch(`${API_BASE}/api/learning/conversations/${activeId}/images`,{method:"POST",headers:{Authorization:`Bearer ${getToken()}`},body:form});const b=await r.json();if(!r.ok)throw Error(b?.error?.message??"图片上传失败");id=b.id as string;setPending(p=>p.map(x=>x.key===item.key?{...x,id}:x));}
   ids.push(id);
  }
  if(!requestKey.current)requestKey.current=crypto.randomUUID();
  const turn=await api<LearningTurn>(`/api/learning/conversations/${activeId}/turns`,{method:"POST",body:JSON.stringify({client_id:requestKey.current,text,action,image_ids:ids,material_id:selected?.id??null})});
  return {sessionId:activeId,turn};
 },onSuccess:({sessionId,turn})=>{
  showAcceptedTurn(sessionId,turn);
  if(sessionId===activeId){pending.forEach(x=>URL.revokeObjectURL(x.url));setPending([]);setInput("");setSelected(null);requestKey.current="";nearBottom.current=true;}
  refresh();
 },onError:e=>setError(e instanceof Error?e.message:"发送失败，请重试")});
 const mutation=useMutation({mutationFn:(path:string)=>api<LearningTurn>(path,{method:"POST"}),onMutate:()=>activeId,
  onSuccess:(turn,path,sessionId)=>{if(sessionId&&path.endsWith("/retry"))showAcceptedTurn(sessionId,turn,true);refresh();},onError:e=>setError(e instanceof Error?e.message:"操作失败")});
 const grade=useMutation({mutationFn:({id,body}:{id:string;body:Record<string,unknown>})=>api(`/api/learning/materials/${id}/check`,{method:"POST",body:JSON.stringify(body)}),onSuccess:refresh,onError:e=>setError(e instanceof Error?e.message:"检查点判定失败")});
 const memory=pages[0]?.state??{};const active=(memory.problems??[]).find(p=>p.id===memory.active_problem_id);
 const steps=active?.steps??[];const done=Math.min(active?.step_index??0,steps.length);
 // 指针停在第一个还没讲到的步骤；讲到集合与后端 progress.covered 同口径（covered ∪ 检查点时代的 mastered，旧进度不倒退）。
 const flat=(step:string)=>step.replace(/\s+/g,"");const known=[...(active?.covered??[]),...(active?.mastered??[])];const reached=steps.filter(step=>known.some(asked=>flat(asked)===flat(step))).length;
 const noVision=llm.data?.models.find(m=>m.id===llm.data.model)?.vision===false;
 function submit(){if((input.trim()||pending.length)&&!busy&&!send.isPending)send.mutate({text:input.trim(),action:selected?.kind==="exercise"?"feedback":"message"});}
 function paste(e:ClipboardEvent<HTMLTextAreaElement>){const files=Array.from(e.clipboardData.files);if(files.length){e.preventDefault();addFiles(files);}}
 function drop(e:DragEvent){e.preventDefault();setDragging(false);if(e.dataTransfer.files.length)addFiles(Array.from(e.dataTransfer.files));}
 function tryExercise(m:Material){setSelected(m);setInput("我的尝试：\n");requestKey.current="";textRef.current?.focus();}
 function quickAction(action:string){if(busy||send.isPending||readOnly)return;requestKey.current="";send.mutate({text:actionText[action],action});}
 if(!hydrated||!user)return <main className="flex h-screen items-center justify-center text-sm text-slate-400">正在打开学习助手…</main>;
 const sidebar=<LearningSidebar items={items} archived={archivedItems} activeId={activeId} onOpen={openSession} onChanged={()=>{setError("");reloadLists();}}
  onError={setError} onCreate={()=>{if(!createSession.isPending)createSession.mutate();}} onClose={()=>setNavOpen(false)}/>;
 return <main className="app-root bg-[#f8f9fc]">
  <div className="hidden md:flex">{sidebar}</div>
  {navOpen&&<div className="fixed inset-0 z-40 flex md:hidden"><div className="absolute inset-0 bg-slate-900/30" onClick={()=>setNavOpen(false)}/><div className="relative">{sidebar}</div></div>}
  <div className="flex min-w-0 flex-1 flex-col">
   <header className="flex h-[72px] shrink-0 items-center justify-between gap-3 border-b bg-white px-4 sm:px-8"><div className="flex items-center gap-3 sm:gap-4"><button aria-label="打开会话列表" className="rounded-lg p-2 text-slate-500 hover:bg-slate-50 md:hidden" onClick={()=>setNavOpen(true)}><Menu size={17}/></button><Brand/><span className="hidden border-l pl-4 text-xs text-slate-400 md:inline">数据分析学习助手</span></div><div className="flex items-center gap-2 sm:gap-4"><LearnerProfile userId={user.id}
     blocked={!activeId||readOnly?"请先打开可用会话。":busy||otherBusy||send.isPending?"请等待当前回复完成。":input||pending.length||selected?"请先处理输入框里的草稿、图片或关联练习。":""}
     review={text=>{requestKey.current="";send.mutate({action:"practice",text});}}/>
     <button aria-label="模型与思考档位" title="模型与思考档位" onClick={()=>{qc.invalidateQueries({queryKey:["settings-llm"]});setSettingsOpen(true)}} className="flex items-center gap-1.5 rounded-lg px-2 py-2 text-xs text-slate-400 hover:bg-slate-50 hover:text-indigo-600"><Settings size={15}/><span className="hidden sm:inline">模型</span></button><button aria-label="历史存档" onClick={()=>setArchive(true)} className="flex items-center gap-1.5 rounded-lg px-2 py-2 text-xs text-slate-400 hover:bg-slate-50 hover:text-indigo-600"><Archive size={15}/><span className="hidden sm:inline">历史存档</span></button><span title={user.email} className="hidden h-8 w-8 items-center justify-center rounded-full bg-indigo-50 text-xs text-indigo-500 sm:flex">{user.email[0].toUpperCase()}</span><button onClick={logout} aria-label="退出登录" title="退出登录" className="p-2 text-slate-400 hover:text-indigo-600"><LogOut size={16}/></button></div></header>
   <div className="flex shrink-0 items-center justify-center gap-2 border-b border-slate-100 bg-white/60 px-3 py-2.5 text-[10px] text-slate-400"><span className="font-medium text-indigo-500">主 Agent</span><span>协调教学</span><span className="mx-1 text-slate-200">│</span>{["SQL","R","应用统计"].map(a=><span key={a} className="rounded-full bg-slate-100 px-2.5 py-1 text-slate-500">{a}</span>)}</div>
   <section className={`relative flex min-h-0 flex-1 flex-col ${dragging?"ring-2 ring-inset ring-indigo-400":""}`} onDragOver={e=>{e.preventDefault();setDragging(true);}} onDragLeave={e=>{if(!e.currentTarget.contains(e.relatedTarget as Node))setDragging(false);}} onDrop={drop}>
    <div ref={scrollRef} onScroll={e=>{const el=e.currentTarget;nearBottom.current=el.scrollHeight-el.scrollTop-el.clientHeight<120;}} className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
     <div className="mx-auto w-full max-w-[880px] px-4 pb-8 pt-8 sm:px-8 sm:pt-12">
      {(bootstrap.isError||state.isError)&&<div role="alert" className="mb-6 rounded-xl border bg-white p-4 text-sm text-slate-500">会话暂时未能加载。<button className="ml-2 text-indigo-600" onClick={()=>{bootstrap.refetch();state.refetch();}}>重新加载</button></div>}
      {(bootstrap.isLoading||state.isLoading)&&<p className="py-8 text-sm text-slate-400">正在恢复你的会话…</p>}
      {state.hasNextPage&&<button className="mb-8 block w-full text-center text-xs text-indigo-500" disabled={state.isFetchingNextPage} onClick={()=>{nearBottom.current=false;state.fetchNextPage();}}>{state.isFetchingNextPage?"读取中…":"查看更早的对话"}</button>}
      {!state.isLoading&&activeId&&!turns.length&&!readOnly&&<div className="pb-6 pt-1 sm:pt-3"><span className="mb-6 flex h-14 w-14 items-center justify-center rounded-2xl bg-indigo-100/60 text-indigo-500"><BookOpen size={27}/></span><p className="eyebrow text-indigo-400">带着好奇心，把思路理清楚</p><h1 className="mt-4 text-3xl font-semibold tracking-tight text-slate-800 sm:text-4xl">从一个问题，慢慢学会分析。</h1><p className="mt-5 max-w-lg text-sm leading-7 text-slate-500">把代码、题目或分析困惑交给我。<br/>我会协调 SQL、R 和应用统计老师，陪你理清思路，穿插练习。</p><div className="mt-6 grid gap-3 sm:grid-cols-3">{[["SQL","GROUP BY 和窗口函数有什么区别？"],["R","R 里缺失值应该怎么处理？"],["应用统计","研究学习时间与成绩，怎样选变量和模型？"]].map(([label,text])=><button key={label} onClick={()=>{setInput(text);requestKey.current="";textRef.current?.focus();}} className="group rounded-2xl border border-slate-200/80 bg-white p-5 text-left transition hover:border-indigo-200 hover:shadow-sm"><span className="flex items-center justify-between text-xs font-medium text-indigo-500">{label}<ArrowUpRight size={14} className="text-slate-300 group-hover:text-indigo-400"/></span><span className="mt-3 block text-xs leading-6 text-slate-500">{text}</span></button>)}</div></div>}
      <div className="space-y-10">{turns.map(t=><article key={t.id} className="space-y-6">
       <div className="ml-auto max-w-[92%] rounded-2xl rounded-br-md bg-indigo-600 px-5 py-3.5 text-[13px] leading-7 text-white shadow-sm">{!!t.images.length&&<div className="mb-2 flex flex-wrap gap-2">{t.images.map(i=><AttachedImage key={i.id} image={i}/>)}</div>}{t.text&&<p className="whitespace-pre-wrap break-words">{t.text}</p>}</div>
       <div className="flex gap-3 sm:gap-4"><span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-indigo-100 bg-white text-indigo-500"><Sparkles size={16}/></span><div className="min-w-0 flex-1"><p className="mb-3 text-[10px] font-medium tracking-widest text-slate-400">DATAPILOT</p>
        {t.status==="error"?<div className="rounded-xl border border-amber-200 bg-amber-50/60 p-4 text-xs leading-6 text-amber-800">{t.error}<p className="text-amber-700">已完成的教学步骤会保留，重试会继续未完成的部分。</p><Button size="sm" variant="outline" className="mt-3" disabled={busy||mutation.isPending} onClick={()=>mutation.mutate(`/api/learning/turns/${t.id}/retry`)}><RefreshCw size={13}/>继续讲解</Button></div>:<TurnReply turn={t} draft={t.id===pendingTurn?.id?preview:""} follow={followReply}/>}
        {t.status==="completed"&&!!t.sources?.length&&<details className="mt-4 rounded-xl border border-indigo-100 bg-white px-4 py-3"><summary className="cursor-pointer text-xs font-medium text-indigo-600">参考资料 · {t.sources.length} 条</summary><p className="mt-2 text-[10px] leading-5 text-slate-400">以下为本轮实际引用的资料与版本；教材导读标明原文链接，自编笔记另行注明。</p><div className="mt-3 space-y-4">{t.sources.map(source=><section key={source.id}><p className="text-xs font-medium text-slate-600">{source.title} · {source.section}</p><p className="mt-1 text-[10px] text-slate-400">版本 {source.version}</p><div className="mt-2 rounded-lg bg-slate-50 p-3"><Markdown text={source.excerpt}/></div></section>)}</div></details>}
        {t.status==="completed"&&!t.sources?.length&&t.retrieval?.some(r=>r.hits>0)&&<p className="mt-3 text-[10px] text-slate-400">本轮讲解未标注知识库依据，请按一般知识讲解理解。</p>}
        {!!t.calls?.length&&<details className="mt-4 text-[10px] text-slate-400"><summary className="cursor-pointer select-none">{t.calls.every(c=>c.agent==="single")?"教学过程":"教学协作"} · {Array.from(new Set(t.calls.map(c=>agentNames[c.agent]??c.agent))).join(" → ")}</summary><div className="mt-2 space-y-2 rounded-xl bg-slate-100/70 p-3">{t.calls.map((c,i)=><div key={i} className="flex flex-wrap justify-between gap-2"><span>{agentNames[c.agent]??c.agent} · {c.task}</span><span>{c.status==="completed"?"已完成":c.status==="error"?"待重试":"进行中"} · {(c.duration_ms/1000).toFixed(1)}s{c.attempts>1?` · 第${c.attempts}次`:""}</span></div>)}</div></details>}
        {materials.filter(m=>m.turn_id===t.id).map(m=><details key={m.id} open className="mt-5 overflow-hidden rounded-2xl border border-indigo-100/70 bg-white"><summary className="flex cursor-pointer items-center justify-between gap-3 bg-indigo-50/30 px-5 py-3 text-xs font-medium text-slate-600"><span>{m.title}<span className="ml-2 font-normal text-slate-400">{agentNames[m.creator_agent??""]??""}</span></span><ChevronDown size={14}/></summary><MaterialView material={m} busy={readOnly||busy||mutation.isPending||grade.isPending} readOnly={readOnly} onReveal={(id,a)=>mutation.mutate(`/api/learning/materials/${id}/${a}`)} onCheck={(id,body)=>grade.mutate({id,body})} onSave={async(id,content)=>{await api(`/api/learning/materials/${id}`,{method:"PATCH",body:JSON.stringify(content)});refresh();}} onTry={()=>tryExercise(m)}/></details>)}
       </div></div>
      </article>)}</div><div ref={bottom}/>
     </div>
    </div>
    <div className="shrink-0 bg-gradient-to-t from-[#f8f9fc] via-[#f8f9fc] to-transparent px-3 pb-3 pt-3 sm:px-8 sm:pb-5"><div className="mx-auto max-w-[816px]">
     {steps.length>1&&<div className="mb-3 flex items-center gap-2 text-[10px] text-slate-500"><span className="shrink-0 font-medium text-indigo-500">讲到 {Math.min(done+1,steps.length)}/{steps.length}</span><span className="truncate">{steps[done]??"本题步骤已全部讲到"}</span>{reached>0&&<span className="shrink-0 text-slate-300">· 已讲到 {reached} 步</span>}{reached>done&&<span className="shrink-0 text-amber-600">· 后面还有 {reached-done} 步已讲到，先补当前这一步</span>}</div>}
     {!!turns.length&&!readOnly&&<div className="mb-3 flex gap-2 overflow-x-auto">{actions.map(([key,label])=><button key={key} disabled={busy||send.isPending} onClick={()=>quickAction(key)} className="shrink-0 rounded-full border bg-white px-3 py-1.5 text-[10px] text-slate-500 transition hover:border-indigo-200 hover:text-indigo-600 disabled:opacity-40">{label}</button>)}</div>}
     {readOnly&&<div className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs text-slate-500"><span>这个会话已归档，只读查看。</span><Button size="xs" variant="outline" disabled={restore.isPending} onClick={()=>restore.mutate()}>{restore.isPending?<Loader2 size={12} className="animate-spin"/>:null}恢复会话</Button></div>}
     {selected&&!readOnly&&<div className="mb-2 flex items-center justify-between rounded-xl bg-indigo-50 px-3 py-2 text-xs text-indigo-600"><span className="truncate">正在回答：{selected.title} · {agentNames[selected.creator_agent??""]??"练习"}</span><button aria-label="取消关联练习" onClick={()=>{setSelected(null);requestKey.current="";}}><X size={14}/></button></div>}
     {error&&<p role="alert" className="mb-2 text-xs text-red-600">{error}</p>}
     {otherBusy&&<p className="mb-2 text-[10px] text-slate-400">另一个会话正在回复中。同一账号一次只跑一轮，等它结束再发。</p>}
     {!readOnly&&<div className="rounded-2xl border bg-white p-2 shadow-[0_4px_30px_-16px_#64748b40] focus-within:border-indigo-300">
      {!!pending.length&&<div className="flex gap-3 px-3 py-2">{pending.map(item=><div key={item.key} className="relative"><img src={item.url} alt={`待发送${item.file.name}`} className="h-16 w-16 rounded-lg border object-cover"/><button aria-label={`移除图片${item.file.name}`} disabled={send.isPending} onClick={()=>removePending(item.key)} className="absolute -right-1 -top-1 rounded-full bg-slate-600 p-0.5 text-white"><X size={12}/></button></div>)}</div>}
      {!!pending.length&&noVision&&<p className="px-3 pb-1 text-[10px] leading-5 text-amber-700">当前模型标记为不支持题图，图片可能读不到。可在“模型”设置里切回 DeepSeek V4.1 Flash。</p>}
      <Textarea ref={textRef} aria-label="你的问题或尝试" disabled={send.isPending||!activeId} value={input} onChange={e=>{setInput(e.target.value);requestKey.current="";}} onPaste={paste} rows={2} placeholder="有什么想弄懂的？输入问题，或粘贴一张截图…" className="max-h-44 min-h-[66px] resize-none border-0 bg-transparent text-[13px] focus-visible:ring-0" onKeyDown={e=>{if(e.key==="Enter"&&!e.shiftKey&&!e.nativeEvent.isComposing){e.preventDefault();submit();}}}/>
      <div className="flex items-center justify-between px-1 pb-1"><input ref={fileRef} type="file" accept="image/jpeg,image/png,image/webp" multiple className="hidden" aria-label="选择教学图片" onChange={e=>{addFiles(Array.from(e.target.files??[]));e.target.value="";}}/><button onClick={()=>fileRef.current?.click()} disabled={busy||send.isPending||!activeId} className="flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-[10px] text-slate-400 hover:bg-slate-50 hover:text-indigo-500"><ImagePlus size={17}/>添加图片{pending.length?` · ${pending.length}/3`:""}</button><Button size="icon-sm" aria-label="发送问题" disabled={(!input.trim()&&!pending.length)||busy||send.isPending||!activeId} onClick={submit}>{send.isPending?<Loader2 size={15} className="animate-spin"/>:<Send size={15}/>}</Button></div>
     </div>}
     <StatusLine settings={llm.data} usage={usage.data} readOnly={readOnly}/>
    </div></div>
   </section>
  </div>
  <ModelSettings open={settingsOpen} onOpenChange={setSettingsOpen} settings={llm.data} failed={llm.isError} retry={()=>void llm.refetch()}/>
  <Dialog open={archive} onOpenChange={setArchive}><DialogContent className="max-h-[85dvh] !max-w-3xl overflow-auto"><DialogHeader><DialogTitle>历史存档</DialogTitle><DialogDescription>保留原有学习主题与分析记录，只读查看。</DialogDescription></DialogHeader>{archiveId?<><button className="mb-4 text-xs text-indigo-500" onClick={()=>setArchiveId("")}>← 返回存档列表</button><ArchiveView id={archiveId}/></>:<div className="space-y-2">{archives.isLoading?<p className="text-sm text-slate-400">读取存档中…</p>:archives.isError?<button onClick={()=>archives.refetch()} className="text-sm text-indigo-500">加载失败，点击重试</button>:archives.data?.items.length?archives.data.items.map(p=><button key={p.id} className="block w-full rounded-xl border p-4 text-left text-sm text-slate-600 hover:bg-slate-50" onClick={()=>setArchiveId(p.id)}>{p.name}</button>):<p className="text-sm text-slate-400">暂时没有历史存档。</p>}</div>}</DialogContent></Dialog>
 </main>;
}
