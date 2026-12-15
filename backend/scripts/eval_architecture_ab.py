"""真实教学架构配对评测。复用冻结历史输入，保留原上下文；不自动修复失败或对特定题调优。

python -m scripts.eval_architecture_ab --output <目录> [--rounds 2]
只写新测试账号与输出，不改demo。评测成本是公开单价估算区间，不是账单。
"""
import argparse
import hashlib
import json
import statistics
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import datetime,timezone
from pathlib import Path
import httpx
from sqlalchemy import select,func
from app.config import settings
from app.db.base import SessionLocal
from app.db import models as m

def aggregate(rows):
    result={}
    for architecture in ('multi','single'):
        selected=[r for r in rows if r['architecture']==architecture]
        provider=[e for r in selected for e in r['metrics'] if e['layer']=='provider']
        completed=[e for e in provider if e['event']=='completed']
        known=[e for e in completed if all(e.get(k) is not None for k in ('cache_hit_tokens','cache_miss_tokens','output_tokens'))]
        hit=sum(e['cache_hit_tokens'] for e in known);miss=sum(e['cache_miss_tokens'] for e in known);output=sum(e['output_tokens'] for e in known)
        cost=(hit*.003+miss*.15+output*.6)/1_000_000
        result[architecture]=dict(turns=len(selected),completed=sum(r['turn']['status']=='completed' for r in selected),automatic_flag_turns=sum(bool(r['flags']) for r in selected),provider_requests=len(provider),provider_errors=len(provider)-len(completed),format_retry_calls=sum(e.get('parse_attempt',1)>1 for e in provider),input_tokens=sum(e.get('input_tokens') or 0 for e in completed),output_tokens=sum(e.get('output_tokens') or 0 for e in completed),cache_hit_tokens=hit,cache_miss_tokens=miss,cache_hit_ratio=hit/(hit+miss) if hit+miss else None,median_seconds=statistics.median(r['elapsed_seconds'] for r in selected) if selected else None,mean_seconds=statistics.mean(r['elapsed_seconds'] for r in selected) if selected else None,total_turn_seconds=sum(r['elapsed_seconds'] for r in selected),estimated_usd_offpeak=cost,estimated_usd_peak=cost*2,cost_usage_complete=len(known)==len(provider),unknown_or_failed_usage_requests=len(provider)-len(known))
    return result

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True);parser.add_argument('--rounds',type=int,default=2)
    parser.add_argument('--base-url',default='http://localhost:8000')
    parser.add_argument('--cases',type=Path,default=Path(__file__).resolve().parents[1]/'evals/teaching_ab_cases.json')
    args=parser.parse_args()
    if args.rounds<1:parser.error('rounds must be positive')
    if settings.llm_mode!='real' or not settings.teaching_mode:raise ValueError('需要真实模型与教学模式')
    if settings.llm_model!='deepseek-flash':raise ValueError('当前估价快照只适用于deepseek-flash；换模型须更新费率')
    health=httpx.get(args.base_url+'/api/health',timeout=10,trust_env=False);health.raise_for_status()
    if health.json().get('llm_mode')!='real':raise ValueError('后端不是real模式')
    args.output.mkdir(parents=True,exist_ok=True)
    payload=json.loads(args.cases.read_text(encoding='utf-8'));scenarios=payload['scenarios']
    with SessionLocal() as db:
        chunks=db.scalars(select(m.KnowledgeChunk).where(m.KnowledgeChunk.active.is_(True)).order_by(m.KnowledgeChunk.id)).all()
        corpus_hash=hashlib.sha256(json.dumps([(r.id,r.content_hash,r.body) for r in chunks],ensure_ascii=False).encode()).hexdigest()
    meta=dict(started_utc=datetime.now(timezone.utc).isoformat(),client_date='2026-11-18',model=settings.llm_model,rounds=args.rounds,concurrent_scenario_pairs=2,case_sha256=hashlib.sha256(args.cases.read_bytes()).hexdigest(),corpus_sha256=corpus_hash,active_chunks=len(chunks),planned_turns=sum(map(len,scenarios.values()))*2*args.rounds,price_snapshot=dict(source='https://api-docs.deepseek.com/quick_start/pricing/',checked_date='2026-11-18',currency='USD',unit='per million tokens',offpeak=dict(hit=.003,miss=.15,output=.6),peak=dict(hit=.006,miss=.3,output=1.2)),notes=['独立随机测试账号；原场景上下文顺序保留；逐场景交替AB/BA顺序，第二轮反转。','同模型/温度/教材/公共校验；缓存自然预热不清空。两对场景并发可能影响耗时，不是隔离性能基准。','single为统一身份的准备+教学两步，不承诺一轮只调用一次；格式重试照实计入。','不自动重跑失败轮次；API completed不等于教学正确。自动flags仅候选，人工审阅另存。','按公开高峰/低谷单价报告估价范围；失败或缺失用量未知，不按0宣称完整成本；不读取账户账单。'])
    (args.output/'metadata.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8')
    lock=threading.Lock();all_rows=[]
    def run_side(name,steps,architecture,round_number):
        client=httpx.Client(base_url=args.base_url,timeout=30,trust_env=False)
        auth=client.post('/api/auth/register',json=dict(email='ab-'+uuid.uuid4().hex[:20]+'@example.com',password=uuid.uuid4().hex));auth.raise_for_status()
        client.headers['Authorization']='Bearer '+auth.json()['token']
        previous=None;exercise_id=None;rows=[]
        try:
            for spec in steps:
                r=dict(round=round_number,scenario=name,case=spec['key'],architecture=architecture,input=spec['text'],historical_badcase_ids=spec['historical_badcase_ids'],flags=[],metrics=[])
                start=time.monotonic();tid=None
                try:
                    body=dict(client_id=uuid.uuid4().hex,text=spec['text'],action=spec.get('action','message'),architecture=architecture)
                    if spec.get('selected'):
                        if not exercise_id:raise ValueError('先前练习缺失，不能假装选题成功')
                        body['material_id']=exercise_id
                    submitted=client.post('/api/learning/conversation/turns',json=body);submitted.raise_for_status();tid=submitted.json()['id']
                    while True:
                        history=client.get('/api/learning/conversation');history.raise_for_status();state=history.json();turn=next(t for t in state['turns'] if t['id']==tid)
                        if turn['status']!='processing' or time.monotonic()-start>360:break
                        time.sleep(.3)
                    materials=[a for a in state['materials'] if a['turn_id']==tid]
                    with SessionLocal() as db:
                        calls=db.scalars(select(m.LearningAgentCall).where(m.LearningAgentCall.turn_id==tid).order_by(m.LearningAgentCall.created_at)).all()
                        plan=next((c.result for c in calls if c.slot in ('master','single_prepare') and c.status=='completed'),{})
                        retrieval=[x for c in calls if c.status=='completed' for x in c.result.get('_retrievals',[c.result['_retrieval']] if '_retrieval' in c.result else [])]
                    r.update(turn_id=tid,turn=turn,plan=plan,materials=materials,state=state['state'],retrieved=retrieval)
                    if turn['status']!='completed':r['flags'].append('turn_not_completed')
                    actual=[j['agent'] for j in plan.get('jobs',[])]
                    if spec.get('roles') and actual and actual!=spec['roles']:r['flags'].append('unexpected_domains')
                    if spec.get('no_materials') and materials:r['flags'].append('unrequested_materials')
                    if spec.get('no_exercise') and any(a['kind']=='exercise' for a in materials):r['flags'].append('unrequested_exercise')
                    if spec.get('exercise'):
                        exercises=[a for a in materials if a['kind']=='exercise']
                        if not exercises:r['flags'].append('missing_exercise')
                        else:
                            exercise_id=exercises[0]['id']
                            if 'answer' in exercises[0]['content']:r['flags'].append('new_answer_public')
                    if spec.get('same_problem') and previous and state['state'].get('active_problem_id')!=previous:r['flags'].append('unexpected_problem_switch')
                    if spec.get('new_problem') and previous and state['state'].get('active_problem_id')==previous:r['flags'].append('missed_new_problem')
                    if spec.get('clarify') and not plan.get('needs_clarification'):r['flags'].append('missing_clarification')
                    if spec['key']=='old-hint':
                        original=next((a for a in state['materials'] if a['id']==exercise_id),None)
                        r['original_exercise_progress']=original['content'] if original else None
                        if turn['action']!='hint' or not original or not original['content'].get('revealed_hints'):r['flags'].append('original_hint_not_advanced')
                    previous=state['state'].get('active_problem_id')
                except Exception as exc:
                    r.update(error_type=type(exc).__name__,turn=r.get('turn',dict(status='error',reply='')));r['flags'].append('request_or_setup_error')
                r['elapsed_seconds']=round(time.monotonic()-start,3)
                if tid:
                    path=settings.storage_dir/'metrics/cache.jsonl'
                    for line in path.read_text(encoding='utf-8').splitlines() if path.exists() else []:
                        try:event=json.loads(line)
                        except json.JSONDecodeError:continue
                        if event.get('turn_id')==tid:r['metrics'].append(event)
                rows.append(r)
                with lock:
                    all_rows.append(r)
                    (args.output/'results.json').write_text(json.dumps(all_rows,ensure_ascii=False,indent=2),encoding='utf-8')
                    print(round_number,name,architecture,spec['key'],r['turn']['status'],r['elapsed_seconds'],r['flags'],flush=True)
                if r['turn']['status']=='processing':break
        finally:client.close()
        return rows
    def pair(index,name,steps,round_number):
        order=('multi','single') if (index+round_number)%2 else ('single','multi')
        for architecture in order:run_side(name,steps,architecture,round_number)
    for round_number in range(1,args.rounds+1):
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(pair,i,name,steps,round_number) for i,(name,steps) in enumerate(scenarios.items())]
            for future in as_completed(futures):future.result()
    summary=aggregate(all_rows)
    (args.output/'usage_summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False,indent=2),flush=True)

if __name__=='__main__':main()
