"""基础RAG：专业隔离的本地文本检索；没有embedding配置时不伪装向量搜索。"""
import argparse
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Literal
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import select,update
from app.config import settings
from app.db.base import SessionLocal
from app.db.models import KnowledgeChunk

class ChunkIn(BaseModel):
    model_config=ConfigDict(extra="forbid")
    id:str=Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,100}$")
    source_id:str=Field(min_length=1,max_length=100)
    title:str=Field(min_length=1,max_length=180)
    section:str=Field(min_length=1,max_length=180)
    version:str=Field(min_length=1,max_length=80)
    domains:list[Literal["sql","r","statistics"]]=Field(min_length=1,max_length=3)
    kind:Literal["concept","example","pitfall","method"]
    body:str=Field(min_length=10,max_length=6000)
    keywords:list[str]=Field(min_length=1,max_length=30)

def publish(db,payload,*,builtin=False):
    """一个文件是其中每个source_id的完整版本，缺少的旧片段仅失效，历史引用快照仍可查。"""
    if not payload or len(payload)>3000:raise ValueError("一次发布1至3000个知识片段")
    rows=[ChunkIn.model_validate(x) for x in payload]
    if len({x.id for x in rows})!=len(rows):raise ValueError("知识片段ID重复")
    if not builtin and any(x.source_id=="builtin-teaching" for x in rows):raise ValueError("内置资料使用保留source_id")
    for row in rows:
        old=db.get(KnowledgeChunk,row.id)
        if old and old.source_id!=row.source_id:raise ValueError("片段ID属于其他资料来源")
    sources={x.source_id for x in rows}
    db.execute(update(KnowledgeChunk).where(KnowledgeChunk.source_id.in_(sources),KnowledgeChunk.id.not_in([x.id for x in rows])).values(active=False))
    for row in rows:
        values=row.model_dump();digest=hashlib.sha256(json.dumps(values,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        old=db.get(KnowledgeChunk,row.id)
        if old is None:db.add(KnowledgeChunk(**values,content_hash=digest,active=True))
        elif old.content_hash!=digest or not old.active:
            for key,value in values.items():setattr(old,key,value)
            old.content_hash=digest;old.active=True
    db.flush()
    return len(rows)

def builtin_chunks():
    from app.agents.teaching_examples import EXAMPLES,EXAMPLE_DOMAINS
    rows=[]
    for example in EXAMPLES:
        rows.append(dict(id="builtin-"+example["id"],source_id="builtin-teaching",title="DataPilot 内置教学笔记",section=example["topic"],version="1.3",domains=sorted(EXAMPLE_DOMAINS[example["id"]]),kind="example",body=example["question"]+"\n"+example["explanation"]+"\n"+example["code"],keywords=example["tags"]))
    extras=[
      ("sql-null",["sql"],"NULL 与计数",["null","count","空值","计数"],"NULL表示未知，不等于0或空字符串。筛选空值用IS NULL而非= NULL。COUNT(*)统计行数；COUNT(column)只统计该列非NULL值。聚合后仍需明确每行代表什么。"),
      ("r-na",["r"],"NA 与逐元素判断",["is.na","na.rm","mean","缺失值","na"],"R中NA表示缺失；is.na(x)逐元素返回与x等长的逻辑向量。x == NA不是判断缺失的正确方式。mean(x)默认不移除NA；mean(x, na.rm=TRUE)在这次计算中移除缺失值，不修改原向量。全为NA时移除后没有有效观测，不能把所得NaN当成平均值0。"),
      ("r-formula",["r"],"lm 模型公式",["lm(","公式","formula","加号","回归"],"lm(y ~ x1 + x2, data=df)中，~左侧是响应变量，右侧是模型项；+表示将两项纳入并相互调整，不把两列数值相加。截距默认存在。x1*x2展开为x1+x2+x1:x2，包含交互项；I(x1+x2)才把数值和当作一个项。这些是写法解释，不代表模型已执行。"),
      ("r-group",["r"],"dplyr 分组与汇总",["group_by","summarise","summarize","mutate","分组"],"dplyr中group_by设置后续操作的分组语义，本身不压缩明细行。summarise适合生成组级汇总；mutate通常保留原有行数并追加或修改列。比较每组一行和每条记录一行后再选择方法，注意结果是否仍保留分组。"),
      ("stats-unit",["statistics"],"统计单位与变量角色",["统计单位","分析单位","重复测量","混杂","变量"],"先明确每行代表学生、订单还是一次测量，再区分结果变量、主要解释变量与协变量。同一人多次测量或学生嵌套班级可能带来相关性，不能直接默认观测独立。是否调整变量应结合研究目标与设计，不能按显著性机械筛选。"),
      ("stats-binary",["statistics"],"连续与二分类结局",["逻辑回归","logistic","线性回归","二分类","连续"],"研究连续结局与自变量的条件均值关联可考虑线性回归；研究二分类结局发生概率可考虑逻辑回归。结果变量的类型及研究目标共同决定候选方法。把连续成绩切成及格/不及格会改变研究问题并丢失信息。观察数据中的调整后关联不能自动解释为因果。"),
    ]
    for key,domains,section,keywords,body in extras:
        rows.append(dict(id="builtin-"+key,source_id="builtin-teaching",title="DataPilot 内置教学笔记",section=section,version="1.3",domains=domains,kind="concept",body=body,keywords=keywords))
    return rows

def seed_knowledge(db):
    path = Path(__file__).resolve().parents[2] / "knowledge" / "textbooks" / "chunks.json"
    notes = json.loads(path.read_text(encoding="utf-8"))
    return publish(db, builtin_chunks(), builtin=True) + publish(db, notes)

def tokens(text):
    lowered=text.lower()
    words={w for w in re.findall(r"[a-z_][a-z0-9_.]*",lowered) if len(w)>1 and w not in {"sql","statistics","datapilot","agent"}}
    for segment in re.findall(r"[\u4e00-\u9fff]+",lowered):words.update(segment[i:i+2] for i in range(len(segment)-1))
    return words

def retrieve(domain,question,*,context="",task="message",limit=3):
    if domain not in {"sql","r","statistics"}:raise ValueError("不支持的教学领域")
    if not settings.rag_enabled:return {"status":"disabled","method":"lexical","documents":[]}
    # 主Agent的任务可能比学生原话长得多；补充上下文只辅助召回，不能盖过当前问题。
    query=question[:12000].lower();support=context[:12000].lower()
    terms=tokens(query);support_terms=tokens(support)
    with SessionLocal() as db:
        rows=db.scalars(select(KnowledgeChunk).where(KnowledgeChunk.active.is_(True),KnowledgeChunk.domains.contains([domain])).order_by(KnowledgeChunk.id)).all()
        fields=("id","source_id","title","section","version","kind","body","domains","content_hash","keywords")
        public_rows=[{key:getattr(row,key) for key in fields} for row in rows]
    from app.services.knowledge_cache import prepare_corpus
    ranked=[]
    for row in prepare_corpus(public_rows):
        keywords=[word.lower() for word in row["keywords"] if word.strip().lower() not in {"r","sql","统计"}]
        exact=sum(1 for word in keywords if word in query)
        support_exact=sum(1 for word in keywords if word in support)
        content_terms=set(row["terms"])
        primary_score=exact*3+len(terms & content_terms)/max(4,math.sqrt(len(terms)))
        context_score=support_exact*3+len(support_terms & content_terms)/max(4,math.sqrt(len(support_terms)))
        score=primary_score+0.25*context_score
        if exact==0 and support_exact==0 and score<1.8:continue
        if task=="example" and row["kind"]=="example":score+=1
        ranked.append((score,row))
    ranked.sort(key=lambda pair:(-pair[0],pair[1]["id"]))
    documents=[{key:row[key] for key in fields if key!="keywords"} for _,row in ranked[:max(1,min(limit,3))]]
    return {"status":"hit" if documents else "no_match","method":"lexical","documents":documents}

def source_metadata(doc):
    return {k:doc[k] for k in ("id","source_id","title","section","version","kind","content_hash")}|{"excerpt":doc["body"][:1000]}

if __name__=="__main__":
    parser=argparse.ArgumentParser(description="后台发布审核过的教学片段JSON数组，非学生上传入口")
    parser.add_argument("file",type=Path);args=parser.parse_args()
    payload=json.loads(args.file.read_text(encoding="utf-8"))
    with SessionLocal() as db:
        count=publish(db,payload);db.commit()
    print(f"已发布{count}个知识片段")
