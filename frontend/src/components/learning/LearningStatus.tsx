"use client";
import type {LlmSettings,Usage} from "./types";

const effortLabels:Record<string,string>={off:"思考关闭",low:"思考 · 低",medium:"思考 · 中",high:"思考 · 高"};
const tokens=(n:number|null)=>n===null?"未上报":n.toLocaleString("en-US");
const dollars=(n:number)=>`$${n.toFixed(4)}`;

/**
 * 输入框下方的状态行。数值全部来自后端：模型与契约指纹来自设置接口，
 * 上下文占用与费用来自会话用量接口；provider 没上报的项显式写"未上报"，不做本地估算。
 */
export function StatusLine({settings,usage,readOnly=false}:{settings?:LlmSettings;usage?:Usage;readOnly?:boolean}){
 const hint="Enter 发送 · Shift + Enter 换行 · 最多3张图片，每张10MB";
 if(readOnly)return <p className="mt-2 text-center text-[9px] text-slate-400">归档会话不再调用模型，因此不产生用量。</p>;
 if(!settings||!usage)return <p className="mt-2 text-center text-[9px] text-slate-400">{hint}</p>;
 const label=settings.models.find(m=>m.id===settings.model)?.label??settings.model;
 const ratio=usage.context.ratio;
 const context=`上下文 ${tokens(usage.context.used_tokens)} / ${usage.context.limit_tokens.toLocaleString("en-US")}${ratio===null?"":`（${ratio<0.001?"<0.1":(ratio*100).toFixed(1)}%）`}`;
 const cost=usage.turn.cost_usd?`本轮 ${dollars(usage.turn.cost_usd.off_peak)}–${dollars(usage.turn.cost_usd.peak)}`:"本轮费用 未上报";
 const total=usage.conversation.cost_usd?`会话累计 ${dollars(usage.conversation.cost_usd.off_peak)}–${dollars(usage.conversation.cost_usd.peak)}`:"累计 未上报";
 const unreported=usage.turn.calls_unreported;
 return <p className="mt-2 flex flex-wrap items-center justify-center gap-x-2 gap-y-1 text-[9px] text-slate-400">
  <span className="sm:hidden">{hint}</span>
  <span title="provider 与思考档位；在“模型”设置里切换">{settings.provider} · {label} · {effortLabels[settings.reasoning_effort]}</span>
  <span className="hidden text-slate-200 sm:inline">│</span>
  <span title={usage.note}>{context}</span>
  <span className="hidden text-slate-200 sm:inline">│</span>
  <span title={`本轮 ${usage.turn.llm_round_trips} 次 provider 往返`}>{usage.conversation.calls_unpriced
    ? `本轮输出 ${tokens(usage.turn.tokens?.output_tokens??null)} · 累计输出 ${tokens(usage.conversation.tokens?.output_tokens??null)} tokens`
    : `${cost} · ${total}`}{unreported?` · ${unreported} 次未上报`:""}</span>
  <span className="hidden text-slate-200 sm:inline">│</span>
  <span title={`契约指纹 ${settings.contract.fp}（v${settings.contract.v}）· 输出预算 ${usage.output_budget_tokens.toLocaleString("en-US")} tokens`}>契约 {settings.contract.fp.slice(0,8)}</span>
  {settings.llm_mode!=="real"&&<span className="rounded-full bg-slate-100 px-1.5 py-0.5 text-slate-500">桩模式 · 无真实用量</span>}
 </p>;
}
