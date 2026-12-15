"""后台缓存指标汇总，不需要联网。python -m scripts.cache_metrics_report [JSONL路径]"""
import argparse,json
from collections import Counter,defaultdict
from pathlib import Path
from app.config import settings

def summarize(rows):
    groups=defaultdict(list);events=Counter()
    for row in rows:
        events[(row['layer'],row['event'])]+=1
        if row['layer']=='provider':groups[(row.get('agent','legacy'),row.get('slot','unknown'),row.get('model','unknown'))].append(row)
    provider=[]
    for (agent,slot,model),items in sorted(groups.items()):
        completed=[r for r in items if r['event']=='completed']
        measured=[r for r in completed if r.get('cache_hit_tokens') is not None and r.get('cache_miss_tokens') is not None]
        hit=sum(r['cache_hit_tokens'] for r in measured);miss=sum(r['cache_miss_tokens'] for r in measured)
        provider.append(dict(agent=agent,slot=slot,model=model,requests=len(items),format_retry_calls=sum(r.get('parse_attempt',1)>1 for r in items),errors=len(items)-len(completed),cache_measured_requests=len(measured),cache_unknown_requests=len(completed)-len(measured),cache_hit_tokens=hit,cache_miss_tokens=miss,cache_hit_ratio=hit/(hit+miss) if hit+miss else None,input_tokens_reported=sum(r.get('input_tokens') or 0 for r in completed),output_tokens_reported=sum(r.get('output_tokens') or 0 for r in completed),mean_duration_ms=sum(r.get('duration_ms',0) for r in items)/len(items)))
    node=[r for r in rows if r['layer']=='node' and r['event']=='public_corpus']
    return dict(provider=provider,node_cache=dict(hits=sum(bool(r['hit']) for r in node),misses=sum(not r['hit'] for r in node)),application_reuse=dict(material=events[('application','material_reuse')],successful_node_resume=events[('application','node_resume')]))

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('file',type=Path,nargs='?',default=settings.storage_dir/'metrics/cache.jsonl');args=parser.parse_args()
    rows=[];invalid=0
    if args.file.exists():
        for line in args.file.read_text(encoding='utf-8').splitlines():
            try:rows.append(json.loads(line))
            except json.JSONDecodeError:invalid+=1
    report=summarize(rows);report['incomplete_lines']=invalid
    print(json.dumps(report,ensure_ascii=False,indent=2))
