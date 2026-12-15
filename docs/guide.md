# DataPilot V1.5 · 数据分析学习助手

面向学过基础统计、正在学习 SQL/R 的本科生。支持代码概念与调试教学、例题/变式练习、分层提示和参考答案，以及问题拆解、数据清理、变量与模型选择的分析思路辅导。同一账号可建立多个会话，分别保留题目和对话历史，共享学习画像。可选择接入模型与思考强度。

**当前生效规格**：[开发文档 V1.5 生效章节](./DataPilot_开发文档_V1.0.md)。下方 V1.0 历史规格仅用于归档与兼容回归。

## 核心用法

1. 左侧会话栏新建或选择会话，发文字或 JPEG/PNG/WebP 题目、报错、字段截图（每条最多3张、单张10MB，也可粘贴/拖入）。会话标题取第一句提问，可重命名、置顶、归档与删除；归档后只读，删除不可撤销且会清掉该会话的轮次、练习与图片。
2. 主 Agent 自动协调 SQL、R、应用统计子 Agent。跨领域问题可先选模型再讲 R 实现；可以提交尝试，交回原题老师继续反馈。
3. 点击“来道练习”练习；提示逐级展开，主动点击“查看参考答案”才返回完整解法。刚讲的那一步会配一张理解检查点，判定由后端完成。
4. 分析问题可整理成七项思路卡，并手工编辑；也可生成学习小结。所有材料内嵌在聊天中，可折叠。
5. 输入框下方状态行显示当前模型与思考档、上下文占用、本轮与会话累计费用及契约指纹；点顶部“模型”可切换白名单模型与 off/低/中/高四档，仅对之后的新轮次生效且只在当前进程内保留。
6. 顶部“学习画像”展示跨会话的讲解偏好、知识点表现、常见错因和到期复习。可主动设置偏好，或在对话中说“以后先举例，分步讲解”。选择“开始复习”会在当前会话出一道新练习，做完请从练习卡提交尝试。重置知识点会清除该项画像和复习安排，原对话保留。

### 学习画像如何更新

- 教学服务首次升级启动时自动创建 learning_evidence 和 profile_migrations 表，在一个事务中补录未删除会话的已完成记录。优先使用已有结构化反馈，其次识别明确的整题评价及旧检查卡首次选择。旧检查卡缺少提交时间，按卡片创建日估算。仅提到或没有明确评价的知识点放入“接触过，待验证”。没有可靠标签的内容跳过。补录只在本地运行，不调用外部模型。成功后写入一次性标记，重启不会恢复手动清除的记录。
- 单老师与多 Agent 都使用相同的画像。跨会话只提供固定标签、计数、记忆估计和日期，聊天原文、题图、学生解法与私有参考答案不进入画像。归档保留证据，删除会话会级联清除该会话的证据。手动设置的偏好独立于会话。
- 仅统计练习卡上首次可判断的有效作答。老师根据解法标注主要考点、作答结果与有证据的错因。看过答案的练习不计，提示后答对不算独立答对。没有匹配标签或模型未给出有效标注时跳过。掌握度是估计值，可在面板中重置。
- 按学生和知识点分别重放有效作答，按北京时间计算。记忆保留率估计为 R(t) = R₀ × 2^(-t/H)，t 为距上次有效更新的天数，H 为半衰期。首次独立答对默认 3 天后达到 85% 目标，之后根据实际间隔、答题前的估计保留率和历史失误更新 H。同日重复答对不推迟复习。答错、部分正确或借助提示后初始保留率下降，次日复习。最长间隔 180 天。参数为启发式初值，未经真实人群校准，不代表考试成绩。面板可查看未来 30 天曲线和到期项，不发送站外通知。

不上传 CSV/XLSX/PDF 等数据文件，不执行 SQL/R 或绘图。代码反馈为阅读与推理，不声称已运行。已接入三个专业的基础RAG，当前为内置笔记的本地文本检索；用户教材后续通过后台补充。旧分析项目/产物保留，可从“历史存档”查看只读记录。

## 本地启动

需要 Python 3.12+、Node.js 18+、PostgreSQL 16；**教学模式不要求 R、R 包或执行 checkpoint 数据库**。

后端：
```powershell
cd backend
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt
copy .env.example .env
# 配置 DATABASE_URL、SECRET_KEY；真实教学设置 LLM_MODE=real 与 LLM_*。
.venv/Scripts/python -m uvicorn app.main:app --port 8000
```

默认 `TEACHING_MODE=true`。启动自动执行幂等增量建表与 V1.5 会话迁移（新增列、解除 user_id 唯一约束、把升级前的旧会话命名为“默认会话”），已有数据保留。

### Agent 接入阿里云百炼

在 `backend/.env` 中设置 `LLM_MODE=real`，填写北京地域的 `LLM_API_KEY`。新环境可复制 `.env.example`，示例默认使用本地模拟。请勿将密钥放到前端或提交到 Git。

- 百炼使用 `LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1` 和 `LLM_MODEL=deepseek-v4.1-flash`。单 Agent、多 Agent、普通回答与流式教学共用客户端。
- “模型”面板只列出当前服务支持的模型。百炼的 off 关闭思考，low 和 medium 都使用 high 推理强度，输出预算分别至少为 16K 和 32K，high 使用 max 强度。运行时修改影响同一进程的全部用户，重启后恢复环境配置。
- 百炼按实际返回的 token 展示用量。费用以百炼账单为准，缺少美元费率时不运行依赖美元预算的 EvalHub 评测。
- 如需恢复 DeepSeek 直连，须同时更换对应密钥、地址 `https://api.deepseek.com` 和模型 `deepseek-flash` 或 `deepseek-v4-pro`。

前端：
```powershell
cd frontend
npm install
npm run dev
```

浏览器打开 http://localhost:3000；演示账号 `demo@datapilot.local`，密码 `demo123456`。

PG 重启后需要重新启动服务。运行 Next 生产构建时先停止 dev，避免共同写入 .next 缓存。

## 数据与权限

- learning_conversations 每个账号可有多行，一行配一个隐藏容器 project，所有权、游标历史与只读存档入口都按该 project 走；会话标题/置顶/归档/删除标记保存在会话行上。教学轮次、材料与图片仍存 learning_turns/materials/images，旧主题不删除或合并。
- 同一会话重新打开后，助手从已完成轮次中找回讲解偏好、纠错、练习尝试和相关原话。可用“回顾第 5 轮”或“继续之前那道窗口函数题”定位。原话时间线最多 96 条、共 16000 字符，优先保留首轮、最近一轮和明确引用的轮次。旧题按题目和已知、待确认条件匹配，最多补回 4 道相关题。检索使用关键词，换说法可能漏掉记录。讲过的步骤只表示教学进度。
- 图片以 PostgreSQL 二进制附件存储，通过鉴权接口读取；检查图片容器、尺寸及大小，不信任扩展名。
- 练习未揭示提示/答案保留在后端私有字段，初始接口不返回。思路卡与学生尝试持续保存在各自会话中；练习追踪原题和出题专业 Agent。
- 每账号同时只允许一个生成任务（跨会话同样串行），发送具备幂等键，生成失败可重试，服务重启会将中断任务标记为可重试。当前按单进程部署使用后台线程，不配置多个 uvicorn worker。
- 归档会话只读：发问与材料操作返回 410，历史仍可查阅；归档会取消置顶，恢复后不自动置顶。删除中的会话若有轮次在生成返回 409；删除成功只留不含内容的墓碑（标题与会话记忆清空，轮次/材料/图片/调用记录级联清除，容器 project 标 deleted）。
- 教学部署不挂载旧分析执行路由，并对旧数据上传/执行端点返回410。没有仅靠隐藏按钮阻止执行。
- `TEACHING_MODE=false` 仅用于旧版兼容回归/归档开发，会恢复旧执行接口，**正常教学部署保持 true**。
- 教学部署关闭旧主题写接口与历史材料修改；仅当前主对话可写。未发送图片可单独移除；已发送图片随对话保存。
- 每步调用的结果与状态持久化；重试只补失败部分，已成功子 Agent 不重复调用。缓存提示/答案不再次调用模型。

## 验证

> 测试夹具会删除并重建本机 datapilot_test 数据库，请只在独立测试环境运行。

```powershell
cd backend
.venv/Scripts/python -m pytest -q
# 只跑教学契约
.venv/Scripts/python -m pytest tests/test_conversation.py -q
```

测试使用独立 datapilot_test 数据库、stub LLM 和临时存储。完整回归保留旧版测试，所以完整回归仍需历史 R 环境；仅使用教学产品不需要。

前端检查：`npx tsc --noEmit`；生产构建：`npm run build`。

## 实现位置

- backend/app/api/learning.py：教学消息/图片/重试/提示/答案/思路卡/检查点判定/存档 API。
- backend/app/agents/orchestrator.py：主 Agent 调度、三个专业节点、跨领域衔接和持久化重试。
- backend/app/agents/teaching.py：教学输出契约与 V1.1 兼容图。
- backend/app/agents/teaching_policy.py：本轮篇幅/范围/材料约束、先讲后练闸与检查点步骤校验；backend/app/agents/contract_stamp.py：契约指纹，使材料可追溯当时规则版本。
- backend/app/api/conversation.py：会话列表/新建/改名/置顶/归档/恢复/删除、游标历史与只读存档入口；backend/app/services/conversations.py：归属、自动命名与公开视图。
- backend/app/agents/model_profile.py：模型白名单、思考档到 provider 参数映射与分档输出预算；backend/app/api/settings.py：`PATCH /api/settings/llm`；backend/app/services/usage.py：本轮与会话累计用量、费用区间与上下文占用。
- backend/app/agents/teaching_examples.py：经检查的内置例题与专业标签，为基础RAG提供启动资料。
- backend/app/services/learning.py：多轮图文上下文、材料持久化与检查点判分及进度推进。
- frontend/src/components/learning：图文教学对话及学习材料；LearningSidebar.tsx 会话栏、LearningStatus.tsx 状态行、ModelSettings.tsx 模型与档位面板。

技术栈保持 FastAPI、PostgreSQL、LangGraph、Next.js、Tailwind、shadcn；不新增依赖。界面参考 shadcn/ui dashboard-01，MIT 来源见 [第三方声明](./THIRD_PARTY_NOTICES.md)。

## 基础RAG

三个专业共享PostgreSQL片段表，按领域检索并展示可核对引用，当前使用14条内置教学资料。文本检索不调用embedding，不是向量搜索。后台补教材及JSON格式见 [知识库维护](../backend/knowledge/README.md)。资料更新保留历史引用快照；私有练习答案不进入公共库。

