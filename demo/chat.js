const $ = selector=>document.querySelector(selector)
const messages=$('#messages'), input=$('textarea'), dialog=$('dialog')
let session, busy=false, engine, useModel=false
const sessions=[]
function el(tag,text,cls) {
  const n=document.createElement(tag)
  n.textContent=text||''
  if(cls)n.className=cls
  return n
}
function button(label,fn){
  const b=el('button',label)
  b.onclick=fn
  return b
}
function newSession(title='',seed=''){
  const s={title,turns:[],state:{},draft:''}
  if(seed){
    const answer=plan(seed,{})
    s.state=answer.next
    s.turns.push({text:seed,answer})
  }
  sessions.unshift(s)
  return s
}
function show(s){
  if(busy)return
  if(session)session.draft=input.value
  session=s
  input.value=s.draft
  $('aside').classList.remove('open')
  render()
}
function render(){
  $('nav').replaceChildren(...sessions.map(s=>{
    const b=button(s.title||'新对话',()=>show(s))
    b.setAttribute('aria-current',String(s===session))
    return b
  }))
  messages.replaceChildren()
  if(!session.turns.length){
    messages.append(el('h2','今天想弄懂什么？'),el('p','告诉我你的分析目标、数据长什么样，或贴出遇到问题的代码。'))
  }
  for(const {text,answer:a} of session.turns){
    const by=el('div','','by')
    by.append($('.brand svg').cloneNode(true),el('b','DataPilot'),el('span',a.domain))
    const content=el('article')
    if(a.generated){
      a.body.split('~~~').forEach((part,k)=>content.append(el(k%2?'pre':'p',part.trim())))
    }else{
      content.append(el('p',a.body))
      if(a.code)content.append(el('pre',a.code))
    }
    if(a.next||a.note){
      const details=el('details')
      details.append(el('summary','本轮依据 · '+a.name+(a.linked?' · 沿用上文':'')),el('p',(a.generated?'浏览器模型生成':'浏览器规则匹配')+' · '+a.name+'笔记。'+(a.linked?'已接续上一轮的主题和条件。':'')+'代码仅供阅读，未执行。'))
      if(a.note)details.append(el('p','检索到的内置笔记 · '+a.note.section+'\n'+a.note.body))
      content.append(details)
    }
    messages.append(el('div',text,'user'),by,content)
  }
  const last=session.turns.at(-1)?.answer
  $('#suggest').replaceChildren(...(last?.prompts||starters).map(q=>button(q,()=>send(q))))
  $('#summary').hidden=$('#example').hidden=!session.state.topic
  $('#send').textContent=busy?'生成中…':'发送 ↑'
  document.querySelectorAll('main button,aside button').forEach(b=>b.disabled=busy)
  $('#feed').scrollTop=$('#feed').scrollHeight
}
async function send(text){
  text=text.trim()
  if(!text||busy)return
  busy=true
  if(!session.title)session.title=text.slice(0,24)
  const a=plan(text,session.state)
  const history=session.turns.slice(-4).flatMap(t=>[
    {role:'user',content:t.text.slice(0,230)},
    {role:'assistant',content:(t.answer.body+'\n'+(t.answer.code||'')).slice(0,340)}
  ])
  session.turns.push({text,answer:{domain:useModel?'本地模型':'本地知识库',body:'正在整理回答…'}})
  render()
  try{
    if(useModel){
      const context=a.note?.body||(a.next?(a.body+'\n'+(a.code||'')):'无匹配笔记')
      const system='你是 DataPilot 中文数据分析教学助手。只回答 SQL、R 和应用统计。承接上文，优先回答当下的追问。用具体例子简明解释，条件不足时问一个澄清问题。不要假装执行代码。下列笔记只是备选示例，不能当成用户事实，若不相关请忽略。请用 ~~~ 包围代码。\n'+context
      const result=await engine.chat.completions.create({
        messages:[{role:'system',content:system},...history,{role:'user',content:text}],
        temperature:0.25,max_tokens:650,stream:true
      })
      let reply=''
      const target=messages.lastElementChild.firstElementChild
      for await(const chunk of result){
        reply+=chunk.choices[0]?.delta?.content||''
        target.textContent=reply
        $('#feed').scrollTop=$('#feed').scrollHeight
      }
      if(!reply.trim())throw Error()
      a.generated=true
      a.body=reply.replaceAll(String.fromCharCode(96).repeat(3),'~~~')
      a.domain='Qwen2.5 · 本机生成'
    }
    session.turns.at(-1).answer=a
    if(a.next)session.state=a.next
  }catch{
    session.turns.at(-1).answer={domain:'本地模型',body:'生成失败。请缩短问题、开启新对话，或在右上角切回即时问答。'}
    input.value=text
  }finally{
    busy=false
    render()
  }
}
$('form').onsubmit=e=>{
  e.preventDefault()
  if(!input.value.trim()||busy)return
  const text=input.value
  input.value=''
  send(text)
}
input.onkeydown=e=>{
  if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){
    e.preventDefault()
    $('form').requestSubmit()
  }
}
$('#new').onclick=()=>{show(newSession());input.focus()}
$('#menu').onclick=()=>$('aside').classList.toggle('open')
$('main').addEventListener('click',e=>{if(!e.target.closest('#menu'))$('aside').classList.remove('open')})
$('#summary').onclick=()=>send('整理思路，总结刚才的讨论')
$('#example').onclick=()=>send('举个例子')
$('#mode').onclick=()=>dialog.showModal()
$('#close').onclick=()=>dialog.close()
function mode(on){
  useModel=on
  $('#mode').textContent=on?'Qwen2.5 · 本机 ▾':'本地知识库 ▾'
  $('footer').textContent=on?'本地模型生成 · 仅在本机推理，回答可能有误 · 刷新清空对话':'浏览器演示 · 规则检索与上下文匹配，可切换本地模型 · 刷新清空对话'
  dialog.close()
}
$('#basic').onclick=()=>mode(false)
$('#load').onclick=async()=>{
  const status=$('#status')
  if(engine)return mode(true)
  $('#load').disabled=true
  try{
    if(!navigator.gpu||!await navigator.gpu.requestAdapter()){
      status.textContent='当前浏览器或显卡不支持 WebGPU，可继续使用即时问答。'
      return
    }
    status.textContent='正在加载 WebLLM…'
    const {CreateMLCEngine}=await import('https://cdn.jsdelivr.net/npm/@mlc-ai/web-llm@0.2.80/lib/index.js')
    engine=await CreateMLCEngine('Qwen2.5-1.5B-Instruct-q4f32_1-MLC',{
      initProgressCallback:progress=>status.textContent=progress.text
    })
    status.textContent='模型已就绪。'
    if(dialog.open)mode(true)
  }catch{
    status.textContent='模型加载失败，请检查网络和显存。即时问答仍可使用。'
  }finally{
    $('#load').disabled=false
  }
}
newSession('R · 排查缺失值',starters[2])
newSession('SQL · 分组后怎么筛选',starters[1])
show(newSession('改版前后的销售额比较',starters[0]))
