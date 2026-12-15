// Topic notes for the static demo. All state belongs to one conversation.
const topics = [
  {id:'paired', domain:'应用统计', name:'配对设计', match:/配对|前后|改版|同一批|两组|t\.test|t\s*检验|实验组|对照组/i,
   prompts:['用 R 怎么写？','如果是两批不同的门店呢？','能说明改版有效吗？']},
  {id:'having', domain:'SQL', name:'分组筛选', match:/having|where|group\s*by|分组|聚合|订单|成交额|总额|销售额/i,
   prompts:['阈值改成 2000 呢？','还要保留每笔明细呢？','用 R 怎么写？']},
  {id:'missing', domain:'R', name:'缺失值', match:/\bNA\b|na\.rm|缺失|空值|mean\s*\(|平均值|均值/i,
   prompts:['可以直接填 0 吗？','怎么找出缺失的行？','举个例子']},
  {id:'join', domain:'SQL', name:'连接与重复行', match:/join|连接|关联表|重复行|去重|笛卡尔/i,
   prompts:['只想每个客户一行','没有订单的客户呢？','举个例子']},
  {id:'window', domain:'SQL', name:'窗口函数', match:/窗口|明细|over\s*\(|partition by|row_number|排名/i,
   prompts:['换成 GROUP BY 呢？','每组只要第一条呢？']},
  {id:'reg', domain:'应用统计', name:'回归选型', match:/回归|模型选择|成绩|及格|预测|自变量|因变量|二分类|lm\(/i,
   prompts:['结果是及格或不及格','用 R 怎么写？','能证明因果吗？']},
  {id:'p', domain:'应用统计', name:'统计显著性', match:/p\s*(值|value|[=<>])|显著性|显著差异|置信区间/i,
   prompts:['举个例子','怎么解释置信区间？']},
  {id:'filter', domain:'R', name:'筛选与列名', match:/dplyr|filter\(|object .*not found|找不到对象|列名|筛选行|数据框/i,
   prompts:['举个例子','怎么找出缺失的行？']}
]
const byId = id => topics.find(t=>t.id===id)
function retrieve(text){
  const words=text.toLowerCase()
  const score=note=>note.keywords.reduce((n,k)=>{
    k=k.toLowerCase()
    const hit=k==='na'?/\bna\b/.test(words):words.includes(k)
    return n+(hit?k.length:0)
  },0)
  return library.filter(note=>score(note)>0).sort((a,b)=>score(b)-score(a))[0]
}
function plan(text,state){
  const note=retrieve(text)
  const answer=route(text,state)
  if(note&&(!answer.next||/count\(|\bnull\b|lm\(|公式|summari[sz]e|mutate|分析单位|共线|残差/i.test(text)&&!/join/i.test(text))){
    const domain={sql:'SQL',statistics:'应用统计',r:'R'}[note.domains[0]]
    return {domain,body:note.body,name:note.section,note,prompts:starters}
  }
  if(note&&answer.next)answer.note=note
  if(answer.next&&/整理思路|总结|小结/.test(text)&&answer.next.topic!=='paired'){
    answer.body='当前主题　'+answer.name+'\n关键判断　'+answer.body.split('。')[0]+'。\n下一步　'+answer.prompts[0]
  }
  return answer
}
function route(text, state) {
  const prev = state.topic
  const follow = /举个例子|举例|整理思路|总结|小结|换个说法|详细一点|再讲一遍/.test(text)
  const r = /\br\b|r语言|用r|t\.test|dplyr|na\.rm/i.test(text)
  let topic = topics.find(t=>t.match.test(text))?.id
  if (/窗口|明细|row_number|排名/i.test(text)) topic='window'
  if (/join/i.test(text)) topic='join'
  if (/缺失|na\.rm|\bNA\b/i.test(text)) topic='missing'
  if (/p\s*(值|value|[=<>])|置信区间/i.test(text)) topic='p'
  if (/分组|group\s*by/i.test(text) && /平均|mean/i.test(text) && r) topic='having'
  if (!topic && prev && (follow || r || /那|这个|刚才|刚刚|继续|怎么写|这段|前面|为什么|代码|阈值|改成|如果|因果|填\s*0|第一条|两批|只想|有效吗|^(\d+|再说|更简单)/.test(text))) topic=prev
  if (prev==='join' && /客户/.test(text) && !/分组|group by/i.test(text)) topic=prev
  if (!topic) return {domain:'DataPilot', name:'等待补充', body:'我能帮你拆解 SQL、R 和应用统计问题。这条消息还没有匹配到演示笔记。\n\n可以贴上报错和相关代码，或描述想比较的两组数据。右上角也可以启用本地模型，直接用自己的问题展开对话。',prompts:starters}
  const t=byId(topic)
  const same=topic===prev
  const s=same ? state : {}
  const example=/例子|举例|具体|简单点/.test(text)
  const summary=/整理思路|总结|小结/.test(text)
  let body='',code='',domain=t.domain
  const next={topic}
  switch(topic){
    case 'paired': {
      const independent= /不同|两批|独立|不配对|不是同一|不一样|换了.*店/.test(text) || (s.independent && !/同一|配对设计/.test(text))
      next.independent=!!independent
      next.confirmed=independent||s.confirmed||/同一|配对|前后|每家/.test(text)
      if(!next.confirmed){
        body='先确认两组数据能不能一一对应。比如同一批门店在改版前后各测一次，和两批不同门店各测一次，用到的检验并不相同。你手里是哪一种？'
        return {...t,body,next,prompts:['同一批门店改版前后','两批不同的门店']}
      }
      body=independent?'这次是两批不同的门店，不能按行相减。若门店之间独立、销售额适合比较均值，可以考虑 Welch 两样本 t 检验，它允许两组方差不同。':'关键是同一家店有两次记录。先按门店 ID 对齐，算出每家店的「改版后 − 改版前」，再看这些差值的平均数是否偏离 0。\n\n如果各店差值相互独立、分布近似正态，可以用配对 t 检验。这里要检查的是差值的分布。'
      if(example) body=independent?'例如 A 组有 20 家店，B 组有 25 家店。两组没有一一对应关系，分别估计均值后再比较。':'甲店从 84 到 93，变化为 +9。乙店从 109 到 107，变化为 −2。平均变化是 (9 − 2) / 2 = 3.5。两家店只用来演示计算，样本太少，不能据此断言改版有效。'
      if(/因果|有效吗|说明改版|证明/.test(text)) body='单凭均值差异不能把变化归因于改版。节假日、促销或客流变化都可能影响销售额。可以加入同期未改版的可比门店，比较两组各自的前后变化，并核对平行趋势等假设。'
      if(r||/代码/.test(text)){
        domain+=' → R'
        body=independent?'两组门店独立时，R 的 t.test 默认使用 Welch 方法。把两组销售额分别传入即可。':'沿用刚才的配对设计。假设 df 每行对应一家门店，before 和 after 分别是改版前后的销售额。把 after 放在前面，正差值就代表增长。'
        code=independent?'t.test(group_b, group_a, paired = FALSE)':'d <- df[complete.cases(df$before, df$after), ]\nt.test(d$after, d$before, paired = TRUE)'
        if(!same) body=body.replace('沿用刚才的配对设计。','同一批门店前后测量，适合先考虑配对设计。')
      }
      if(summary) body=independent?'目标　比较两批门店的平均销售额\n设计　两组独立，确认每店只贡献一个独立观测\n方法　Welch 两样本 t 检验\n报告　均值差、置信区间和研究局限':'目标　估计改版前后的平均变化\n整理　按门店 ID 配对，检查缺失和异常差值\n方法　满足假设时用配对 t 检验\n报告　平均差、置信区间，区分前后变化与因果效应'
      break
    }
    case 'having': case 'window': {
      const old=['having','window'].includes(prev)?state:{}
      const limit=text.match(/(?:超过|大于|改为|改成|阈值|>|^)\s*(\d+(?:\.\d+)?)/)?.[1]||old.limit||'1000'
      const key=/地区|region/i.test(text)?'region':/客户|customer_id/i.test(text)?'customer_id':/城市|city/i.test(text)?'city':old.key||'city'
      const avg=/平均|均值|avg|mean/i.test(text)||(!/合计|总额|求和|sum/i.test(text)&&old.avg)
      const fn=avg?'AVG':'SUM'
      Object.assign(next,{limit,key,avg:!!avg})
      const expr=fn+'(amount)'
      if(topic==='window'){
        const rank=/排名|第一|row_number/i.test(text)
        body=rank?'先给每组的记录按金额从高到低编号，然后在外层取第 1 行。假设 id 唯一，用它处理金额并列。':'窗口函数保留每笔订单，再把同组的统计值附到每一行。需要筛选窗口结果时，在外层查询写 WHERE。以下写法适用于 MySQL 8 等支持窗口函数的环境。'
        code='WITH detail AS (\n  SELECT *, '+(rank?'ROW_NUMBER() OVER (PARTITION BY '+key+' ORDER BY amount DESC, id) AS rn':expr+' OVER (PARTITION BY '+key+') AS metric')+'\n  FROM orders\n)\nSELECT * FROM detail WHERE '+(rank?'rn = 1':'metric > '+limit)+';'
      } else if(r){
        domain='SQL → R'
        body='用 dplyr 表达相同的分组逻辑。先分组，再汇总，最后用 filter 筛选汇总后的行。这里假设 amount 没有缺失。'
        code='library(dplyr)\norders |>\n  group_by('+key+') |>\n  summarise(metric = '+(avg?'mean':'sum')+'(amount), .groups = "drop") |>\n  filter(metric > '+limit+')'
      } else {
        body='WHERE 在分组前筛选单条记录。要判断一整组的'+(avg?'平均值':'合计')+'是否超过 '+limit+'，先按 '+key+' 分组，再用 HAVING 判断 '+expr+'。'
        if(!avg&&Number(limit)>0) body+='\n\n例如同组两笔订单各 '+Number((Number(limit)*0.6).toPrecision(6))+' 元，逐笔筛选会把它们都删掉，但合计 '+Number((Number(limit)*1.2).toPrecision(6))+' 元，应该保留。'
        code='SELECT '+key+', '+expr+' AS metric\nFROM orders\nGROUP BY '+key+'\nHAVING '+expr+' > '+limit+';'
      }
      break
    }
    case 'missing':
      body='mean() 默认会把缺失值传递给结果。若目标是计算有记录的数值的均值，可以设置 na.rm = TRUE。先检查缺失比例，整列都缺失时结果会是 NaN。'
      code='x <- c(80, NA, 120)\nmean(x, na.rm = TRUE)  # 100'
      if(/填|补|替换|0 吗/.test(text)){body='只有确定缺失代表实际为零时，填 0 才合理。80、NA、120 中，剔除缺失的均值是 100，补零后的均值约为 66.67。这两种处理回答了不同的问题。';code=''}
      if(/找|哪些|筛|定位/.test(text)){body='假设列名为 amount。用 is.na 标记缺失，再拿这个逻辑向量选出整行。';code='df[is.na(df$amount), , drop = FALSE]'}
      break
    case 'join':
      body='连接会返回所有匹配的记录对。比如客户 A 有三笔订单，LEFT JOIN 后就会出现三行 A。若目标是每个客户一行，先按客户汇总。没有订单的客户也要保留时，统计右表的非空键，COUNT(*) 会把占位行也算进去。'
      code='SELECT c.id, COUNT(o.customer_id) AS n\nFROM customers c\nLEFT JOIN orders o ON o.customer_id = c.id\nGROUP BY c.id;'
      break
    case 'reg': {
      next.binary=/二分类|及格|是否|逻辑/.test(text)||(!/连续|分数/.test(text)&&s.binary)
      body=next.binary?'结果是通过或未通过，可用逻辑回归估计通过的概率。假设 passed 用 1 表示通过、0 表示未通过。':'假设研究学习时间与连续成绩的关系，可以从线性回归开始。重点检查线性关系、残差模式和异常点。若目标是是否及格，需要换成二分类模型。'
      if(r||example){domain+=' → R';code=next.binary?'fit <- glm(passed ~ hours, data = df, family = binomial())\nsummary(fit)':'fit <- lm(score ~ hours, data = df)\nsummary(fit)'}
      if(/因果/.test(text))body='回归系数描述给定其他变量后的关联。比如学习时间和成绩都可能受原有基础影响。要作因果解释，还需说明研究设计和混杂控制依据。'
      break
    }
    case 'p':
      body='在零假设和统计模型成立时，p 值表示观察到当前或更极端检验统计量的概率。它不表示零假设为真的概率，也不衡量效果大小。'
      if(example||/置信区间/.test(text))body='假设平均销售额增加 2 元，95% 置信区间为 0.5 到 3.5 元。区间排除了 0，但如果每单改版成本是 5 元，这个差异未必有业务价值。'
      break
    case 'filter':
      body='先用 names(df) 检查列名和大小写。裸写 amount 时，R 会在当前环境查找对象。下面明确从 df 取列，只保留金额大于 0 且没有缺失的记录。'
      code='names(df)\ndf[!is.na(df$amount) & df$amount > 0, , drop = FALSE]'
  }
  let prompts=t.prompts
  if(topic==='paired'&&next.independent) prompts=['用 R 怎么写？','如果是同一批门店呢？','举个例子']
  if(code&&r)prompts=prompts.filter(q=>!q.includes('用 R'))
  return {...t,prompts,domain,body,code,next,linked:same||(['window','having'].includes(prev)&&['window','having'].includes(topic))}
}
const starters=['同一批门店改版前后，怎么比较销售额？','SQL 的 WHERE 和 HAVING 有什么区别？','R 里 mean 为什么返回 NA？']
