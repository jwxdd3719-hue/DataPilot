// Static practice runs locally, including when free chat uses WebLLM.
const drills={
  join:{
    label:'SQL · 表连接', gap:'按匹配的记录对计数',
    questions:[
      ['左表只有一位客户，右表有这位客户的 3 笔订单。按客户 ID 做 LEFT JOIN 后，结果有几行？',
       ['1 行','3 行','4 行'],1,'把这位客户分别和每笔订单配对。',
       '同一位客户会分别匹配 3 笔订单，产生 3 行。LEFT JOIN 保证左表每行至少保留一次，不限制匹配次数。'],
      ['左表有两行 ID 为 7，右表有三行 ID 为 7。两表没有其他行，只按 ID 做 INNER JOIN，结果有几行？',
       ['6 行','2 行','3 行'],0,'左表的每一行都要和右表的每一条匹配。',
       '左表两行各匹配右表三行，得到 2 × 3 = 6 行。排查行数膨胀时，先检查两边连接键的重复次数。']
    ]
  },
  missing:{
    label:'R · 缺失值',gap:'区分缺失标记和普通取值',
    questions:[
      ['在 R 中，比较两个缺失值，NA == NA 的结果是什么？',
       ['TRUE','FALSE','NA'],2,'如果两个值都未知，能确定它们相等或不相等吗？',
       '结果是 NA。两个值都未知，无法判断是否相等。判断一个元素是否缺失要用 is.na()。'],
      ['已知 x <- c(2, NA, 5)。哪个表达式会返回 FALSE、TRUE、FALSE？',
       ['x == NA','is.na(x)','!is.na(x)'],1,'找出每一个缺失的位置，不需要取反。',
       'is.na(x) 逐元素检查是否缺失。x == NA 会得到三个 NA，而 !is.na(x) 标记非缺失元素。']
    ]
  },
  p:{
    label:'统计 · p 值',gap:'区分观察数据的概率和假设成立的概率',
    questions:[
      ['一次假设检验得到 p = 0.03。这里的 3% 代表什么？',
       ['原假设成立的概率','实验结果可以复现的概率','原假设和模型成立时，观察到当前或更极端结果的概率'],2,
       '计算 p 值时，先假定原假设成立。','第三种解释正确。p 值在原假设和模型成立的条件下计算，不能据此断言原假设有 3% 的概率成立。'],
      ['两项实验都得到 p = 0.02。仅凭这一点，能判断哪项实验的效果更大吗？',
       ['不能，还要看效应量','能，两者效果相同','能，样本量更大的一项效果更大'],0,
       '显著性还受样本量和数据波动影响。','仅凭 p 值不能比较效果大小。需要比较效应量，并结合置信区间了解估计的不确定性。']
    ]
  }
}
const progress=new Map()
function drillTopic(text,current){
  if(/join|连接键|表连接/i.test(text))return 'join'
  if(/缺失|\bNA\b|is\.na/i.test(text))return 'missing'
  if(/p\s*(值|value|=)|原假设/i.test(text))return 'p'
  return Object.hasOwn(drills,current)?current:null
}
function startDrill(key){
  const d=drills[key], record=progress.get(key)
  const index=record?.next??0
  const q=d.questions[index]
  const prior=record?.last==='答错'?'上次需要巩固「'+record.gap+'」，这次换个例子。':''
  return {domain:d.label+' · 学情诊断',body:prior+q[0],probe:{key,index},choices:q[1],
          prompts:['给我提示','跳过，直接讲解'],next:{topic:key},local:true}
}
function checkAnswer(text,probe){
  const {key,index,hinted}=probe, d=drills[key]
  const [question,choices,correct,hint,explain]=d.questions[index]
  const skip=/跳过|直接讲|看答案|不想答/.test(text)
  if(!skip && /提示|不确定|不知道|不会答|没想好/.test(text)){
    return {domain:d.label+' · 提示',body:hint+'\n\n'+question,probe:{...probe,hinted:true},
            choices,prompts:['跳过，直接讲解'],local:true}
  }
  let choice=choices.findIndex(c=>c.toLowerCase().replace(/\s/g,'')===text.toLowerCase().replace(/\s/g,''))
  if(/^(?:选|答案是)?[abc][。.!！]?$/i.test(text))choice='ABC'.indexOf(text.match(/[abc]/i)[0].toUpperCase())
  if(key==='join' && /^(?:应该是|我觉得|是)?\s*\d+\s*行?(?:[，。,.！!]|$)/.test(text)){
    choice=choices.findIndex(c=>parseInt(c)===Number(text.match(/\d+/)[0]))
    if(choice<0)choice=choices.length
  }
  if(!skip && choice<0){
    if(/^(我选|我猜|答案|选项|应该|我认为|我觉得)|^[^？?]{1,12}$/.test(text) && !drillTopic(text) && !/换题|举例|练习|整理|例子|SQL|怎么|为什么/i.test(text))
      return {domain:d.label+' · 待确认',body:'这次回答还不能自动判分。请选择最接近你想法的一项，或输入 A、B、C。',probe,choices,prompts:['给我提示','跳过，直接讲解'],local:true}
    return null
  }
  const result={domain:d.label,body:explain,next:{topic:key},local:true,prompts:['再练一题',...byId(key).prompts.slice(0,1)]}
  if(skip)return {...result,signal:'已跳过 · 本题不计入学习画像'}
  const record=progress.get(key)||{attempts:0,independent:0,hinted:0,errors:0}
  record.attempts++
  record.next=(index+1)%d.questions.length
  const gap=key==='p'&&index===1?'区分显著性与效应大小':d.gap
  if(choice!==correct){
    record.errors++
    record.last='答错'
    record.gap=gap
  }else if(hinted){
    record.hinted++
    record.last='提示后答对'
  }else{
    record.independent++
    record.last='独立答对'
  }
  progress.set(key,record)
  result.signal=record.last+' · '+(choice===correct?'已更新学习画像':'建议巩固「'+gap+'」')
  return result
}
function diagnosis(text,session){
  const pending=session.turns.at(-1)?.answer.probe
  if(pending){
    const answer=checkAnswer(text,pending)
    if(answer)return answer
  }
  if(/跳过|不用问|直接讲|不要追问|直接告诉/.test(text))return null
  const key=drillTopic(text,session.state.topic)
  if(!key)return null
  const request=/再练一题|来道练习|开始练习|还是没懂|测测我|学情诊断|没搞懂|考考我/.test(text)
  const claim=/我认为|我的理解|我觉得|应该|理解对吗|是不是|意味着|肯定|一定|说明|最多只/.test(text)
  if(request || (drillTopic(text) && claim && /[?？]|对吗|吧$/.test(text)))return startDrill(key)
  return null
}
