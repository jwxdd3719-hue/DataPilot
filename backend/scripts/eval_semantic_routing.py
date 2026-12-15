import argparse,ast,json,subprocess,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from pathlib import Path
from app.agents.orchestrator import Plan,MASTER,ask,routing_context
from app.agents.routing_examples import routing_instructions
parser=argparse.ArgumentParser(description="真实DeepSeek路由小样本评估，不是pytest或总体准确率保证")
parser.add_argument("--mode",choices=["before","after","both"],default="after")
parser.add_argument("--output",type=Path,required=True)
args=parser.parse_args()
from app.config import settings
if settings.llm_mode!="real":raise ValueError("此评估需要LLM_MODE=real，不能使用stub声称语义准确率")
repo=Path(__file__).resolve().parents[2]
args.output.parent.mkdir(parents=True,exist_ok=True)

tree=ast.parse(subprocess.check_output(['git','show','b3e769b:backend/app/agents/orchestrator.py'],cwd=repo).decode('utf-8'))
old_master=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='MASTER' for t in n.targets))
problems=[{'id':'sql-existing','topic':'发票表与明细表连接后重复','known':['按发票编号连接'],'unknown':[]},{'id':'r-existing','topic':'R缺失值与mean的na.rm参数','known':['使用数值向量'],'unknown':[]},{'id':'stats-existing','topic':'购买金额与客户访问次数的线性回归','known':['每行一位客户','结果是连续购买金额'],'unknown':[]}]
cases=[
 ('implicit_sql','stats-existing','我另外有发票和明细两张表，拼到一起之后记录就翻倍了。',['sql'],True,None,False),
 ('implicit_cleaning','sql-existing','刚读进来的年收入好多空白项，全部用零补上是不是不妥？',['statistics'],True,None,False),
 ('implicit_r','stats-existing',"这部分懂了。我读进来的气象观测表在R里报object 'temperature' not found，明明数据框里能看到这列。",['r'],True,None,False),
 ('same_implementation','stats-existing','照着刚才的方法，lm的调用应该怎么写？',['r'],False,'stats-existing',False),
 ('same_sql_followup','sql-existing','如果我只想每张发票留一行，原来的明细列还能一起选出来吗？',['sql'],False,'sql-existing',False),
 ('same_changed_outcome','stats-existing','如果我在意的是会不会复购，而不是买了多少钱呢？',['statistics'],False,'stats-existing',False),
 ('return_old_r','sql-existing','前面那个na.rm=TRUE，是只作用在这一次计算里吗？',['r'],False,'r-existing',False),
 ('unclear_reference','sql-existing','还有那个怎么弄？',None,False,'sql-existing',True),
 ('same_attempt','sql-existing','是不是应该先把明细按发票号汇总再连回去？',['sql'],False,'sql-existing',False),
 ('simpler_example','sql-existing','说白一点，用两三行数据说明可以吗？',['sql'],False,'sql-existing',False),
 ('implicit_questionnaire','sql-existing','这部分先放一下。我做的问卷要不要直接删掉所有有空白的记录？',['statistics'],True,None,False),
 ('rephrase_not_new','sql-existing','换一个说法，我还是没懂为什么拼完表就多了这么多行。',['sql'],False,'sql-existing',False),
]
def evaluate(item):
 mode,case=item;cid,active,text,agents,new,pid,clarify=case
 visible_problems=[p for p in problems if not (cid=='implicit_sql' and p['id']=='sql-existing')]
 memory={'active_problem_id':active,'problems':visible_problems,'summary':'讨论过：'+'；'.join(p['topic'] for p in visible_problems)+'。当前问题见active_problem_id。'}
 current=next(p for p in problems if p['id']==active)
 state={'memory':memory,'selected':None,'text':text,'action':'message','messages':[{'role':'user','content':'正在讨论：'+current['topic']},{'role':'assistant','content':'请结合当前问题提出你的疑惑。'},{'role':'user','content':[{'type':'text','text':text}]}]}
 start=time.monotonic()
 try:
  plan=ask(Plan,old_master if mode=='before' else routing_instructions(MASTER),routing_context(state),'message')
  got=[j['agent'] for j in plan['jobs']]
  checks={'new_problem':plan['new_problem']==new,'agent':agents is None or got==agents,'problem_id':pid is None or (plan.get('problem_id') if plan.get('problem_id') in {p['id'] for p in visible_problems} else active)==pid,'clarification':plan.get('needs_clarification',False)==clarify}
  result={'mode':mode,'case':cid,'message':text,'expected':{'agents':agents,'new_problem':new,'problem_id':pid,'needs_clarification':clarify},'plan':plan,'checks':checks,'passed':all(checks.values()),'seconds':round(time.monotonic()-start,2)}
 except Exception as e:result={'mode':mode,'case':cid,'passed':False,'error':type(e).__name__}
 print(mode,cid,'PASS' if result['passed'] else 'FAIL',flush=True)
 return result
results=[]
with ThreadPoolExecutor(max_workers=2) as pool:
 for future in as_completed([pool.submit(evaluate,item) for item in [(mode,case) for mode in (('before','after') if args.mode=='both' else (args.mode,)) for case in cases]]):
  results.append(future.result());args.output.write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
for mode in (('before','after') if args.mode=='both' else (args.mode,)):print(mode,sum(r['passed'] for r in results if r['mode']==mode),'/',len(cases),flush=True)
