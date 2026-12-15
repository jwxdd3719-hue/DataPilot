# 教学回答契约与JSON可靠性

日期2026-11-18。当前修复保持主Agent+三个专业Agent与single模块候选，multi仍默认。无新模型、依赖、执行/绘图、数据文件上传或联网能力。

## 三类修复

1. 范围：教学提示统一列出本科基础范围；Plan新增scope=in_scope/out_of_scope。对明确要求高级方法推导/实现的文本，后台维护的窄范围方法目录提前拒绝；否定与普通列名等有控制用例。其他范围判断由计划scope补充。out_of_scope规范化为同一简短范围说明，不进入教材检索、专业生成/汇总，不存新材料、不改旧问题已知条件或摘要。不是仅在长推导前加一句“超范围”。目录不是任意自然语言的完备分类器，仍需真实新题评测。
2. 本轮收紧：同一套可信契约进入规划/专业教学/汇总及single两步。普通公开内容≤1000字符、明确简短/只解释公式≤600字符、明确详细≤1800字符（含代码）；明确一句/两句另校验句数。只解释R公式时最多1个代码块5行，只允许一条完整公式表达式（可赋值、换行、注释），按基础公式函数范围排除导入、检查、对象打印或系数/残差读取；不展开相关检验、绘图、预测、诊断、其他模型。SQL与基础统计公式按各自专业处理，不套R专属函数限制。超限后要求完整重写；若前两次都未满足公开回答契约，最多再给一次指出具体违规函数/步骤的重写（总计最多3次），不裁断代码/公式。Plan.summary是内部会话记忆，不是可见小结，不能应用公开材料校验。
3. JSON：已查官方说明并用真实deepseek-flash验证json_object。当前教学调用使用chat_json绑定response_format=json_object和max_tokens=8192，普通chat与旧分析兼容路径保留。严格读取一个JSON对象，可接受完整JSON围栏；拒绝多个对象、重复键、NaN、数组、前后说明与错误转义。原生JSON不等于Schema或教学正确，仍校验字段、引用、材料与私有解答；空白/截断依然可能失败并保留error，不能伪装成功。

## 材料、引用与记忆

明确“不生成材料”等请求，以及普通消息/反馈中的“只解释公式”，其附加example/exercise/study_card/summary在Schema与公开校验前剔除，正文仍校验。否定表述不等于实际教授额外步骤，公式守卫区分两者。私有练习提示与完整答案不套公开字数上限，继续做完整性与泄漏检查；用户要求题面字数时另验question。需要生成的材料仍按动作要求检查。

source_ids允许值以本轮动态附加约束提供，实际仍严格集合校验，拒绝虚构ID，不猜测映射或静默接受。动态ID放固定system/schema之后，保留既有提示缓存前缀。澄清轮两架构均跳过检索，不自动加“教材未覆盖”前缀。

拒绝说明由后台生成并保存在既有成功步骤中，调度/教学步骤记录不等于模型请求；实际成本仅按provider事件。源码与旧调用结果仍按既有重试策略固定，新修复不强行重跑旧成功步骤；新请求使用新约束。

## 配置与观测

TEACHING_JSON_MODE=true（默认）；TEACHING_MAX_TOKENS=8192。仅教学结构化入口使用；其他兼容供应商不支持原生JSON时可显式关闭，仍保留对象解析与Schema校验。不自动吞掉400或改用不同模型。

provider事件新增json_mode与finish_reason；不记录正文/图片/密钥/推理。validation记录category=json/schema/reference/material/contract，contract使用contract_rejected，其他沿用format_rejected。JSON/Schema/引用/私有材料校验仍默认最多修正1次；额外第3次仅由公开回答契约失败触发。parse_attempt>1统计的是全部校验修正请求，不应解释为纯JSON语法重试。校验回馈只给类别/可信约束，不回传整段未通过的私有内容。

## 回归与真实复测

冻结backend/evals/teaching_ab_cases.json，原12场景19轮×两架构×两轮，不改输入、顺序、原6类预期或教材。与V1.3.5同模型/账号隔离/AB-BA交替/两对并发，原提示缓存、权限、图片上下文与默认架构保持。正式结果单独保存；此前探索误判/停止的试跑另留记录，不能混入正式76轮或删掉其错误。

重点复核本轮范围/篇幅目标及JSON失败；SQL/R知识断言仍须逐条审核，引用合法不保证知识正确。直接拒绝场景的低耗时/零token与原模型长回答不是等质工作量，不能拿总均值认定某架构更快。除总成本/耗时外应另列排除拒绝/缓存的模型教学轮。

官方依据：https://api-docs.deepseek.com/guides/json_mode/ 。原生JSON可返回全空白，仍须处理失败；不承诺永不失败。实测费用继续按https://api-docs.deepseek.com/quick_start/pricing/ 估算区间，不是账单。


## 2026-11-18正式验收

全套210项通过（134.01秒，13条已有弃用提醒），包括单对象/重复键/空白JSON、原生绑定与用量隐私、精确重写、句数/R标识符、计划记忆、范围拒绝与旧状态保护、公式函数/表达式边界、SQL窗口与基础统计公式放行。

原集两轮共76轮，两架构各38/38完成。中间JSON拒绝multi5次/single4次，预算内恢复，最终JSON失败0；这不是供应商不再出错。4次R公式追问仅聚焦公式，4次高级推导直接范围拒绝。旧6类×2轮复核multi12满足/single11满足1失败，失败为SQL >=排名知识错误；不是总体准确率或独立盲评。另有single一条附加example自动候选，不直接等同违规练习。

正式批次耗时平均multi7.597秒/single6.186秒，中位7.214/6.735秒；应用记录模型调用80/70。估算USD费用multi0.033851—0.067702、single0.028520—0.057041，非账单。相同场景剔除高级推导/执行要求/原题缓存后各32轮，平均8.230/7.005秒。范围短路、输出变短、JSON模式与缓存预热均参与变化，不能单独归因于Agent数量。

正式证据目录为本次交付的outputs/reliability_v136_2026-11-18；其他同日探索目录单列，不混正式76轮。探索也消耗token，正式比较表不是任务总账单。保持multi默认、single候选；没有改教材、删demo/历史或新增依赖。前端未改，本轮不重复已通过的前端构建。

## 2026-11-22 · V1.4.0 契约指纹、先讲后练闸与理解检查点

教学范围、三专业、single默认与multi候选、无执行/绘图/数据文件上传及§3/§17依赖清单不变；无新表、无迁移、无新增依赖。

### 契约指纹

`app/agents/contract_stamp.py` 把进入模型输出的固定文本（SYSTEM、RULES、MASTER、PREPARE、私有规则、ROLES、R 少样例正文）、契约代码形态（teaching_policy、sql_context、single、orchestrator 源码，含拼装顺序）、Plan/TeachingReply/UnifiedReply 三个 JSON Schema，以及影响输出的设置开关折叠成 SCHEMA_VERSION+16位哈希。组件文本仅进程内缓存，热更新后由调用方 `parts(refresh=True)` 失效。每轮 `drive_turn` 落一条 application/contract_fp（turn_id、action、fp），每张新生成材料在 private_data.contract 存紧凑 {v,fp}。密钥、数据源连接串与学生正文不进入指纹，完整组件哈希也不随材料进入模型上下文。改提示词、篇幅规则或少样例开关后，历史材料与历史评测证据不会被新规则重判；离线归因用 `diff(before,after)` 列出变化的组件名。评测脚本以 fingerprint() 作为跑批前冻结的契约标识，并要求同一批内唯一。

### 先讲后练闸

`narration_gap(reply)` 在交付 exercise 或 check 时要求回复含至少一句实际讲解：剔除代码围栏与内联代码后按句切分，长度不足12、以问号结尾、以“请/给你/下面是/来做/试着/你来”开头的提问或公告，以及“你已理解了/这道题/检查点/先独立作答/只考/本轮只”这类只描述学生状态或材料本身的句子都不算讲解。命中返回 contract 类拒绝并要求先讲清概念再请学生作答，重写预算沿用公开契约最多总计3次。reply 说“本轮暂停检查点”属合理表述，闸口不按该措辞拦截；其拒绝行为由 tests/test_narration_gate.py 与浏览器一次真实拦截提供证据，V1.4.0 冒烟批次内0次触发。

### 步骤骨架与进度后移

Plan/prepare 新增 steps（新题按依赖顺序最多6步、每步不超20字动作短语、不含答案），同题追问沿用给定骨架，澄清与超范围轮强制为空。骨架随问题保存在会话记忆 problems[].steps，保存轮次不写进度；step_index 只在 grade_check 判定“答对且锚定 frontier 那一步”后 +1，答对更后面的步骤不能越过未完成的前一步，答错与跳过都不动进度。检查点 step 允许取本轮 reply 刚讲清的任一步（可与 frontier 不同），契约要求逐字取自给定步骤之一，比对时做空白归一化。

### 检查点判定与隐私

check 是新的材料 kind：公开 content 仅 question/choices/step/status/attempts，正确索引与逐项 misreads 只存 private_data，跨用户访问按既有权属掩蔽。POST /api/learning/materials/{id}/check 走 owned_resource 与项目行锁，纯后端缓存比对、零模型调用，落 application/check_graded(material_id/verdict/step)。答错保留 pending 并返回该选项的误读说明；已判定卡片的重复请求幂等返回原结论；失败轮次重试沿用既有成功步骤复用，不重新发布材料、不重置已揭示提示或已判定检查点。

### 观测口径

validation 的 category 仍为 json/schema/reference/material/contract；检查点 step 非逐字、误读说明出现在公开讲解、先讲后练缺口均归 contract。parse_attempt>1 统计全部校验修正，不解释为纯 JSON 语法重试。新增的 contract_fp 与 check_graded 都是 application 事件，不代表 provider 调用。

### 冒烟对照与局限

outputs/ckpt_smoke_ab_2026-11-22：7道R题+3道SQL对照，两臂只切换检查点通道（关臂从 Schema 摘掉 check、删除 SYSTEM 检查点段落与本轮 frontier 句子，steps 骨架/篇幅范围契约/先讲后练闸/判分逻辑两臂一致），10题×两臂各1轮共20次真实 deepseek-flash 回答，契约指纹 5252f3047878c7b1。开臂交付6张卡、7次请求中6次命中（唯一未交付那轮 prepare 未给骨架，模型按契约留空），6张全部程序化判 passed 且零模型调用，4张锚 frontier 推进、2张答对也不推进；关臂6道同题退化为 exercise 练习卡。每题每臂仅1轮，样本20次，只支持方向性差异。步骤骨架来自 prepare 采样、逐轮在0—6步波动，直接改变通道可用性，是触发率测量的主要噪声源。

### 回归与既有波动

全套 262 项通过（140.00秒，13条既有弃用提醒），前端 npx tsc --noEmit 通过；检查点触发、判定、进度、跳过、幂等与隐私掩蔽由 tests/test_checkpoints_v140.py 覆盖，先讲后练闸由 tests/test_narration_gate.py 覆盖，指纹组件覆盖与密钥排除由 tests/test_contract_stamp.py 覆盖。遗留两条见 D-V1.4.0-06：模型把内部术语说给学生，以及 prepare 对“接着讲”式第一句可能不给骨架；两条都应在 prepare 契约与措辞上修，不在 teach 端加提示词补丁。tests/test_golden_path.py 的旧SQL执行重跑确定性用例在一次全量中出现负载相关偶发 failed，单跑与该轮重跑均通过，未计入本轮回归结论，后续仍作为既有波动观察。
