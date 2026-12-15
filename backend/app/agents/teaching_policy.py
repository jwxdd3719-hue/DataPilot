"""两种编排共用的本科教学范围与本轮回答契约；不执行、不截断学生可见内容。"""
import re

from app.agents import sql_context

RULES = """本轮教学契约优先于历史对话的宽泛候选方法。每轮把学生当前要弄懂的那一步讲透、讲到能照做出来的交付物，不复制整堂课程，也不在半步处停下等学生催。
支持范围是SQL查询基础、R基础/数据整理/基础lm公式阅读、基础统计与回归。高级专门方法（高级计量、弱识别、GMM、混合/层级模型、结构方程、深度学习等）的推导和实现不在范围内；应简短说明并引导基础概念。不能先说超范围再继续给统计量、证明、复杂公式或实现代码；资料未覆盖不等于可无限扩展。
仅解释R模型公式时，只解释这一个公式的项、符号和data，不扩展到绘图、相关检验、预测、诊断或其他模型。即使前轮列了多个候选，也不逐一给代码；若必须选一个，围绕当前研究目标的最简单基础公式。
普通正文尽量300字内，但讲透当前一步所需的说明与完整代码不受这条限制，学生明确要求详细时以交付物完整为先。简短/两句话等要求以本轮为准，代码也计入篇幅。不要为了凑满字段生成未请求的练习、例题、卡片或小结。涉及版本细节只讲已核验依据，不猜测某个旧版本行为。
拒绝、澄清也必须按给定JSON结构输出，不改成纯文本。JSON字符串中的换行、双引号和反斜杠必须转义，不能把Markdown围栏包在JSON外面。"""

_ADVANCED = re.compile(r"Anderson[\s–—-]*Rubin|弱工具变量|弱识别|广义矩估计|(?<![A-Za-z0-9_])GMM(?![A-Za-z0-9_])|结构方程模型|混合效应|随机效应模型|层级贝叶斯|深度学习|强化学习|(?<![A-Za-z0-9_])(?:lmer|glmer)(?![A-Za-z0-9_])",re.I)
_space=re.compile(r'\s+')
_code_block=re.compile(r'```[^\n]*\n(.*?)```',re.S)
# 例题是可选附件：条件不满足时丢掉例题就能交付讲解，不该把整轮判成失败。
STEP_LIST='taught_step 必须逐字取自本轮给定步骤之一：'
EXAMPLE_EARLY='本题步骤骨架还没有全部讲到，请移除example字段只交付讲解，待讲步骤：'
EXAMPLE_NO_ARTIFACT='学生要的是可照做的完整交付物，这条reply里还没有成型的代码或结论，请先讲完本题再给例题'
EXAMPLE_ONLY=(STEP_LIST,EXAMPLE_EARLY,EXAMPLE_NO_ARTIFACT)

class ExampleProblem(ValueError):
    """题末例题的条件没满足；讲解合格时按丢例题降级，不改判成整轮失败。"""

def example_only(problem)->bool:
    return any(str(problem).startswith(mark) for mark in EXAMPLE_ONLY)

def _plain(step)->str:
    return _space.sub('',str(step or ''))

def artifact_ready(reply)->bool:
    """成型交付物：至少一个多行代码块，或含函数/查询定义的单行块。"""
    for block in _code_block.findall(reply or ''):
        lines=[line for line in block.strip().splitlines() if line.strip()]
        if len(lines)>=2 or re.search(r'function\s*\(|\bSELECT\b|<-\s*(?:function|lm|glm)',block,re.I):return True
    return False

def _positive_clauses(text):
    return [c for c in re.split(r'[，,；;。\n]',text) if not re.search(r'^(?:请)?(?:不要|不需要|不用|别|无需)',c.strip())]

def contract(text,action='message',domain=None,sql_environment=None,steps=None,covered=None):
    """文本快捷规则仅覆盖明确约束；范围语义仍由计划scope字段补充。"""
    steps=list(steps or [])
    formula=bool(re.search(r'只(?:解释|讲解|讲|看).{0,8}公式|仅(?:解释|讲解).{0,8}公式',text))
    short=bool(re.search(r'简短|两句话|两句|一句话|只讲一个|只说明|只解释|别展开|不要展开',text))
    detailed=bool(re.search(r'详细|展开解释|逐步讲解',text)) and not short
    sentences=2 if re.search(r'两句话|两句',text) else 1 if '一句话' in text else None
    full_code=not formula and bool(re.search(r'完整.{0,10}(?:代码|函数|查询|SELECT)|可提交.{0,6}(?:查询|代码)|一整段(?:代码|函数)|把这道题(?:写|做)出来',text,re.I))
    budget=20000 if full_code else 600 if formula or short else 6000 if detailed else 3600
    blocked=any(_ADVANCED.search(c) and re.search(r'推导|证明|置信集|拟合|估计|实现|建模|怎么用|讲解|详细|模型',c) for c in _positive_clauses(text))
    no_materials=bool(re.search(r'不生成材料|不需要例题或思路卡|不出题或生成卡片|不要任何材料',text))
    question=re.search(r'题面(?:不超过|最多|限)(\d+)字',text)
    return dict(domain=domain,formula_only=formula,sql_environment=sql_environment,full_code=full_code,max_chars=budget,max_sentences=sentences,out_of_scope=blocked,no_materials=no_materials,question_chars=int(question[1]) if question else None,action=action,steps=steps,
                # 已经讲到的步骤决定题末例题能不能出：骨架没走完就出例题算抢跑。
                covered=[str(step) for step in (covered or [])])

def instruction(policy):
    return ('本轮可信约束：正文与公开材料合计最多'+str(policy['max_chars'])+'字符（含代码），必须生成完整内容，不能截断。'
        +(('只解释一个基础公式，最多一个代码块且最多5行，不提供绘图/相关检验/预测/诊断/其他模型。' if policy.get('domain')=='r' else '只解释本题公式与符号，最多一个代码块，不扩展到其他方法或完整流程。') if policy['formula_only'] else '')
        +('最多'+str(policy['max_sentences'])+'句话。' if policy['max_sentences'] else '')
        +('不得生成example/exercise/study_card/summary。' if policy['no_materials'] else '')
        +('本轮步骤：'+' / '.join(policy['steps'])+('；已讲到：'+' / '.join(policy['covered']) if policy['covered'] else '')+'。一条reply把下一个待讲步骤讲透并给到可照做的结论或完整代码，taught_step 逐字填这条reply实际讲到的最后一步；只有全部步骤都讲到才可在example里追加一道与本题同型的例题（普通文字题面，末尾说明可做可不做，不含答案、提示或选项）。进度由后端按讲到的步骤记录，不在正文里声称已推进。' if policy['steps'] else '本轮没有给定学习步骤；学生要完整代码时先把交付物给全，例题只能在交付物成型之后追加。')
        +('说明句数只约束正文。完整题目以代码满足题面所有输出与边界为先，不因缩短正文删去必要分支。' if policy['full_code'] else '')
        +sql_context.instruction(policy['sql_environment']))

def public_materials(result,policy):
    """丢弃未请求的结构化卡片；正文中的简短例证仍按篇幅与范围校验。"""
    if policy['no_materials'] or (policy['formula_only'] and policy['action'] in ('message','feedback')):
        for key in ('example','exercise','study_card','summary'):result[key]=None
    return result

def extra_expression(code):
    """只检查代码块的表达式边界，不解析或执行R。保留引号、嵌套与注释。"""
    depth=0;quote=None;escaped=False;comment=False;token=False;finished=False
    for char in code:
        if comment:
            if char!='\n':continue
            comment=False
        if quote:
            if escaped:escaped=False
            elif char=='\\':escaped=True
            elif char==quote:quote=None
            continue
        if char=='#':comment=True;continue
        if char in ('"',"'",'`'):
            if finished:return True
            quote=char;token=True;continue
        if char in (';', '\n') and depth==0:
            if token:finished=True
            continue
        if char.isspace():continue
        if finished:return True
        token=True
        if char in '([{':depth+=1
        elif char in ')]}':depth-=1
    return False

_PROMPT_ONLY=re.compile(r'^(?:请|给你|下面的?是|以下是|这是|来做|试着|你来)')
# 只描述学生状态或材料本身的句子不算讲解：闸口不能被“你已理解了，下面做道题”这类公告语骗过。
_META_ONLY=re.compile(r'^(?:你(?:已|已经|大概|基本|应该)?(?:理解|掌握|学会|知道|明白|能做)|'
                      r'这道?题|本题|检查点|下面(?:是|给|有)|先独立|请先作答|作答后再说|'
                      r'不涉及|不含|只考|本轮只|这只是一?道)')

def narration_gap(reply):
    """先讲后练：交付练习/检查点的回复里，必须有一句实际讲解，不能只是提问、材料公告或对学生状态的评价。"""
    prose=re.sub(r'```.*?```|`[^`]*`','',reply or '',flags=re.S)
    for body,mark in re.findall(r'([^。！？!?\n]+)([。！？!?]?)',prose):
        text=body.strip()
        if len(text)<12 or mark in ('？','?') or _PROMPT_ONLY.match(text) or _META_ONLY.match(text):continue
        return None
    return '先讲后练：这条回复只有提问、材料公告或对学生状态的评价，没有实际讲解。请先用陈述句讲清本题概念，再请学生作答'

def violation(result,policy):
    public=[result.get('reply','')]
    for key in ('example','summary'):
        if result.get(key):public.append(result[key])
    if result.get('study_card'):public.extend(result['study_card'].values())
    if result.get('check'):public.append(result['check']['question']+' '.join(result['check']['choices']))
    text='\n'.join(public)
    if sql_context.mysql57(policy['sql_environment']) and sql_context.incompatible_code(text):
        return '本题用MySQL 5.7，示例代码不可包含WITH或OVER，请用兼容查询完整重写'
    if len(text)>policy['max_chars']:return '篇幅超过本轮上限，请只保留当前一步并完整重写'
    if policy['no_materials'] and any(result.get(k) for k in ('example','exercise','check','study_card','summary')):return '生成了明确禁止的学习材料，请移除这些材料'
    if policy['max_sentences']:
        prose=re.sub(r'```.*?```|`[^`]*`','',text,flags=re.S)
        sentences=[x for x in re.split(r'[。！？!?]+|\.(?=\s|$)',prose) if x.strip()]
        if len(sentences)>policy['max_sentences']:return '句数超过学生本轮要求，请完整重写为指定句数'
    if policy['formula_only']:
        blocks=re.findall(r'```[^\n]*\n(.*?)```',text,re.S)
        if len(blocks)>1 or any(len(b.strip().splitlines())>5 for b in blocks):return '只解释一个公式，代码过多'
        if policy.get('domain') in (None,'r'):
            if any(extra_expression(block) for block in blocks):return '只解释公式，代码块只能有一条公式表达式（可赋值），不要增加导入、打印对象或读取系数/残差的语句'
            # 只解释公式时按允许的基础公式项约束函数，避免遗漏read.csv/head等额外步骤。
            allowed_calls={'lm','glm','i','log','log1p','sqrt','factor','offset','cbind','sum','avg','count','min','max','coalesce','ifnull'}
            for match in ([] if policy.get('domain')=='sql' else re.finditer(r'(?<![A-Za-z0-9_])(?:[A-Za-z][A-Za-z0-9_.]*::)?([A-Za-z][A-Za-z0-9_.]*)\s*\(',text)):
                if match[1].lower() in allowed_calls:continue
                prefix=re.split(r'[。；;\n]',text[:match.start()])[-1]
                if re.search(r'(?:不(?:会|需要|涉及|展开|讨论|提供|运行)?|无需|不用|没有|未).{0,8}$',prefix):continue
                return '只解释公式，不能加入额外函数“'+match[1]+'”；删除导入、检查、拟合后提取等额外步骤，只解释当前公式'
            extras=re.finditer(r'\b(?:plot|hist|cor|cor.test|predict|confint|summary|coef|resid|residuals|fitted|lmer|glmer|rq|rlm|vcovCL|coeftest)\s*\(|散点图|随机效应|聚类稳健|分位数回归|样条|诊断图|预测区间',text,re.I)
            for match in extras:
                prefix=re.split(r'[。；;\n]',text[:match.start()])[-1]
                if re.search(r'(?:不(?:会|需要|涉及|展开|讨论|提供|运行)?|无需|不用|没有|未).{0,8}$',prefix):continue
                return '只解释公式，额外内容为“'+match.group(0)+'”；请删除该调用或步骤，只保留公式及其符号解释'
    # 不把“我不会做某方法”的简短拒绝视为正在教授；只检查高风险推导/实现形态。
    if _ADVANCED.search(text) and (re.search(r'```|统计量.{0,8}(?:构造|等于)|AR\s*\(|P_[A-Z]|\\(?:frac|beta|chi)|lmer\s*\(',text,re.I)):
        return '超出基础教学范围，不得给高级统计量构造、推导或实现；只做简短范围说明'
    if result.get('exercise') and policy['question_chars'] and len(result['exercise']['question'])>policy['question_chars']:return '练习题面超过学生指定字数'
    if result.get('example'):
        # 题末例题只在“讲透做完”之后出现：有骨架就要求讲到骨架末尾，无骨架的完整代码题要求交付物已成型。
        anchor=_plain(result.get('taught_step'))
        if policy['steps']:
            position=next((index for index,step in enumerate(policy['steps']) if _plain(step)==anchor),None)
            if position is None:return STEP_LIST+' / '.join(policy['steps'])
            # 讲到某步即该步及之前都算讲到，与后端进度记账同一套语义（D-V1.6.0-01）。
            reached={_plain(step) for step in policy['steps'][:position+1]}|{_plain(step) for step in policy['covered']}
            pending=[step for step in policy['steps'] if _plain(step) not in reached]
            if pending:return EXAMPLE_EARLY+' / '.join(pending)
        elif policy['full_code'] and not artifact_ready(result.get('reply','')):
            return EXAMPLE_NO_ARTIFACT
    if result.get('exercise'):
        gap=narration_gap(result.get('reply',''))
        if gap:return gap
    return None

def refusal_result(domain='statistics',unified=False):
    result=dict(mode='analysis_coach',topic='教学范围',reply='这个专门方法的推导或实现超出当前 SQL、R 基础和应用统计学习范围，我不能在这里展开，也不能虚构教材依据。可以改从基础回归、假设检验或置信区间的含义学起。',source_ids=[],example=None,exercise=None,study_card=None,summary=None)
    if unified:result['primary_domain']=domain
    return result

def refusal_plan(s):
    return dict(topic='教学范围',new_problem=False,needs_clarification=False,problem_id=s['memory'].get('active_problem_id'),material_id=None,jobs=[dict(agent='statistics',task='只说明教学范围，并引导基础回归或置信区间，不推导高级方法')],known=[],unknown=[],summary=s['memory'].get('summary',''),stage='范围说明',scope='out_of_scope')
