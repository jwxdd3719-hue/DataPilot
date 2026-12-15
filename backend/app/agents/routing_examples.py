"""主Agent的少样本语义路由示范，与教学知识RAG分开维护。"""
ROUTING_GUIDANCE="""
先判断新消息和当前问题的语义关系，再选择专业Agent。不能用是否出现“换题/继续”作为唯一依据。
- 学习对象、数据情境或目标独立改变，且新问题已可辨认，即使没有换题指令，也设new_problem=true，并清除旧material_id；新问题的known/unknown必须重新按本题提取，不沿用旧题变量。
- 同一研究问题从方法选择转到R代码、从SQL转到结果解释，不等于换题；通常new_problem=false，专业Agent可以改变。
- 补充变量、提出反例、换一种说法、表示没听懂，通常仍是同题。明确回到历史问题时，只从提供的记忆选实际problem_id。
- 作答时结合当前题目、题目创建者和上下文定位；不能仅看到SQL/R单词就认定换题。
- 只有无法确定指代的是哪一道问题、或无法判断新旧问题关系时，设needs_clarification=true，先问一个最小澄清问题，不凭空切题。研究问题清楚但单位/样本量缺失属于正常待确认信息，不应误判为主题不清。
当记忆里有多个候选问题，而学生请求解释一个未命名的另一个对象，且没有变量、代码、步骤或题意可以定位时，不得仅凭最近出现的问题猜测，应澄清。请求把当前讲解说简单些或给小例子属于明确的教学操作，不因此追问指代。
以下是少量示范，展示关系判定而非关键词规则。例子中的“当前/历史问题ID”指本次会话实际提供的ID，不得复制示例或自造ID。
"""
ROUTING_EXAMPLES=[
 {"context":"正在解释订单表GROUP BY与窗口函数。","message":"这样一来原来的订单明细是不是就没了？","decision":"同题追问；new_problem=false；sql。"},
 {"context":"已经为学生成绩与学习时间选择了线性回归。","message":"那要在R里面写出来是怎样的？","decision":"同题从方法转实现；new_problem=false；r。"},
 {"context":"当前讨论连续成绩的回归分析。","message":"如果我只关心能不能及格呢？","decision":"在原情境内改变结局和目标；new_problem=false；statistics，明确解释目标变化。"},
 {"context":"刚刚讨论过成绩的回归模型。","message":"我还有两张客户和订单的表，连完之后每个客户出现好多次。","decision":"出现独立的数据对象和问题；new_problem=true；sql；不继承旧成绩变量。"},
 {"context":"当前为客户表LEFT JOIN重复行问题。","message":"家里做的问卷有很多空白项，我拿不准该删还是补。","decision":"独立的问卷清理决策；new_problem=true；statistics。"},
 {"context":"当前为客户订单表连接问题。","message":"我的学生成绩R练习里，控制台显示object not found，明明表里能看到score那一列。","decision":"独立的学生成绩R练习；new_problem=true；r；具体代码可交给R老师询问。"},
 {"context":"当前SQL聚合练习明确要求每个客户一行，练习由SQL老师生成。","message":"我写了SELECT customer_id, SUM(amount)，但忘了后面怎么写。","decision":"原题作答；new_problem=false；sql，定位给定练习material_id，做分层反馈。"},
 {"context":"正在讲一条SQL，学生刚表示不理解。","message":"换个问法，你能用两行数据说明吗？","decision":"换表达方式，不是换题；new_problem=false；sql。"},
 {"context":"记忆有早先的R缺失值题和当前SQL连接题。","message":"前面那个mean里加的参数，会把原来的NA真的删掉吗？","decision":"明确回到R缺失值历史问题；new_problem=false；r；problem_id选历史R问题实际ID。"},
 {"context":"当前SQL连接题，历史中还有统计回归和R公式问题。","message":"另外那个又该怎么看？","decision":"指代不清；needs_clarification=true；先确认指哪一道，不自行创建新题或展开新课程。"},
]

def routing_instructions(base):
    import json
    return base+"\n"+ROUTING_GUIDANCE+"\n语义示范："+json.dumps(ROUTING_EXAMPLES,ensure_ascii=False)
