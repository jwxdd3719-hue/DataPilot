<h1 align="center">DataPilot</h1>

<p align="center"><strong>在同一段对话里，学会用 SQL 整理数据、用统计方法回答问题、用 R 验证想法。</strong></p>

<p align="center">
  <a href="https://jwxdd3719-hue.github.io/DataPilot/">在线体验</a> ·
  <a href="#如何学习">如何学习</a> ·
  <a href="#教学架构">教学架构</a> ·
  <a href="#本地运行">本地运行</a> ·
  <a href="docs/guide.md">使用指南</a> ·
  <a href="https://github.com/jwxdd3719-hue/DataPilot/issues">反馈问题</a>
</p>

DataPilot 是面向数据分析初学者的 AI 助教。你可以带着一道题、一段代码或一张报错截图开始。它会结合你已经说过的条件解释方法，接着帮你读懂代码。学完后，换一道题试试，再根据练习记录决定下一次复习什么。

[![DataPilot 在线演示，判断 LEFT JOIN 后的行数](demo/preview.png)](https://jwxdd3719-hue.github.io/DataPilot/)

## 如何学习

1. **说清问题。** 把研究问题和你知道的条件告诉 DataPilot。比如，每家门店在改版前后各有一条记录，能用门店 ID 一一对应。
2. **理解选择。** 先看每家店自己的销售额变化。如果各店的差值相互独立且近似正态，可以考虑配对 t 检验。追问「为什么要看差值？」就能继续讨论方法的前提。
3. **写出代码。** 直接问「那用 R 怎么写？」。DataPilot 会沿用刚才的配对条件，解释如何对齐记录，以及为什么把改版后的销售额放在前面。
4. **换个条件练习。** 点击「来道练习」，先交出自己的判断，再按需查看提示和参考答案。试试解释，如果前后是两批独立抽样的门店，原来的方法为什么不再适用？

<details>
<summary>查看示例代码，理解差值的方向</summary>

假设 `df` 每行对应一家门店，`before` 和 `after` 已按门店 ID 对齐。先保留两个时期都有记录的门店，再比较同一家店的前后差值。

```r
d <- df[complete.cases(df$before, df$after), ]
t.test(d$after, d$before, paired = TRUE)
```

这里算的是 `after - before`，平均差为正表示样本中销售额平均上升。单凭前后比较，还不能把增长归因于改版。

</details>

**也可以从代码开始。** 把一段结果行数翻倍的 SQL 发来，问「哪一张表的连接键可能重复了？」。如果卡在 R 报错，可以贴出截图和预期结果。每条消息最多附 3 张 PNG、JPEG 或 WebP 图片，读图需要支持视觉输入的模型。

## 下次打开，接着学

**会话记忆**保留每道题的条件和讲解进度。不同题目可以分开聊。发现题设有误时，直接更正条件，继续追问方法和代码该怎么改。

**学习画像**汇总不同会话的练习记录，区分聊过的知识点、独立答对和看过提示后答对。打开画像，可以查看常见错因和到期复习建议。复习时间根据练习表现估算，适合用来安排下一次自测。

## 选择体验方式

|  | 在线演示 | 本地完整应用 |
| --- | --- | --- |
| 开始使用 | [打开浏览器即可体验](https://jwxdd3719-hue.github.io/DataPilot/) | [启动前后端](#本地运行)，配置模型 |
| 回答方式 | 默认匹配示例场景并检索静态教学笔记 | 结合题目、会话历史和本地教学笔记生成讲解 |
| 学习记录 | 刷新页面后清空 | 按账号保存会话、练习和学习画像 |

在线演示打开后可直接回答 LEFT JOIN 小题，点「学习画像」切换到 R 缺失值或 p 值练习。页面区分独立答对、提示后答对和答错，跳过不计分。练习与诊断由浏览器规则处理，记录仅在当前页面的对话间共享，刷新即清空。

在线演示还可在右上角启用 [WebLLM](https://github.com/mlc-ai/web-llm) 自由问答，无需 API Key。浏览器需支持 WebGPU，首次使用需下载约 1 GB 的模型文件。

本地应用的默认教学模式可以阅读和解释代码，不执行 SQL 或 R，也不接收 CSV、Excel 或 PDF 文件。你可以展开回答中的参考资料核对引用，并在自己的环境中验证代码。

## 教学架构

### 问答 Agent 与学情诊断子 Agent

**问答 Agent 是学生唯一的对话入口。** 它负责澄清题意、检索教学笔记、讲解和出题。学情诊断子 Agent（Prober）只接受问答 Agent 的调用，向它返回诊断与建议，不直接向学生发消息，也不接管会话。

[![问答 Agent 统一与学生对话，按需调用学情诊断子 Agent，并将画像更新交给学习画像服务保存。](docs/dual-agent-architecture.svg)](docs/dual-agent-architecture.svg)

| 环节 | 问答 Agent | 学情诊断子 Agent |
| --- | --- | --- |
| 触发 | 普通问题直接回答。收到有效作答或需要判断前置知识时，传入原题、目标知识点、学生回答、理由、提示记录和相关历史错因 | 对照当前表现与历史记录，定位知识缺口 |
| 追问 | 决定是否采用建议，每次只问一题。收到回答后，连同本轮诊断记录再次调用子 Agent | 证据不足时返回一个建议追问，并说明要验证的疑点 |
| 教学 | 根据诊断决定从哪里讲起，安排变式练习 | 返回作答依据、可能的误区及建议讲解起点 |
| 画像 | 将有依据的更新提交给学习画像服务，按作答 ID 去重 | 按知识点提出画像更新，区分独立答对、提示后答对和待确认的错因 |

**追问可以跳过，画像可以持续更新。** 每次有效作答都可产生画像更新，无须额外追问。学生跳过、已问三题或子 Agent 不可用时，问答 Agent 继续回答原问题。猜对和跳过不计为独立掌握。

例如学生问「为什么 SQL JOIN 后行数翻倍？」问答 Agent 确认连接条件后，如果仍需判断学生是否理解匹配规则，就调用子 Agent。根据子 Agent 的建议，问答 Agent 询问「同一个 ID 在两张表分别出现 2 次和 3 次，只按 ID 做内连接，会得到几行？为什么？」

- 学生回答「2 行，因为左表只有两行」。子 Agent 标记可能的误区为「每行最多匹配一次」，问答 Agent 演示两行各自匹配三行的过程。
- 学生后来能独立解释另一道变式题。子 Agent 建议更新当前表现并保留历史错因，问答 Agent 据此转入实际 SQL 排查。

### 当前实现

本地后端默认使用 `single` 入口。[问答 Agent](backend/app/agents/single.py) 在准备阶段选择专业模块，讲解前按需调用[学情诊断子 Agent](backend/app/agents/prober.py)。原有 `multi` 专业分工模式保持原流程，在线演示使用[浏览器诊断规则](demo/diagnosis.js)。

| 触发条件 | 处理方式 |
| --- | --- |
| 普通问答、题意澄清、生成练习 | 无需额外模型调用 |
| 常规练习反馈 | 复用主问答判分，在保存本轮时更新画像 |
| 学生陈述自己的推理并询问是否正确 | 结合陈述和求证用语触发诊断，学生要求跳过时直接讲解 |
| 上轮诊断题的回答、明显的困惑表达、准备阶段识别的概念误区或知识缺口 | 调用子 Agent，问答 Agent 决定追问还是继续讲解 |
| 同一知识点此前连续两道不同练习首次有效作答错误或部分正确 | 下次提交该知识点的练习反馈时触发诊断 |

每轮最多调用一次诊断工具。模型超时或返回格式不合法时，问答 Agent 继续处理原问题。画像接口的 `diagnostics` 返回按知识点记录的最新诊断，正式练习记录会替代同一知识点的临时判断。诊断题不计入练习正确率和复习曲线。

自由提问只作为本轮学生陈述传给子 Agent，独立题面和上轮追问另传。若诊断缺失或尚未确定，问答 Agent 可随回答提交纠错依据。后端核对学生原话和讲解原文后，只将知识点、诊断和错因标签写入画像。详见[真实模型优化前后对照](docs/学情诊断优化前后对照.md)。

**开发中的学业顾问**使用独立的系统提示词。你可以直接咨询，也可以让它先询问基础和目标，再制定分阶段计划。顾问可参考学习画像，主对话不会自动使用这份计划。此功能尚未随 GitHub 主分支发布。

<details>
<summary>查看单轮教学流程与实现细节</summary>

```mermaid
flowchart TD
    U["问题、截图或追问"] --> C["恢复相关对话、题目条件和学习偏好"]
    C --> P["prepare · 理解意图，选择专业模块"]
    P --> Q{"需要澄清问题吗？"}
    Q -->|是| A["teach · 询问关键条件"]
    Q -->|否| R{"需要分析作答或前置知识吗？"}
    R -->|是| P1["学情子 Agent 返回诊断和追问建议"]
    P1 --> K["按所选模块检索教学笔记"]
    R -->|否| K
    K --> T["teach · 问答 Agent 决定追问或讲解"]
    A --> D["保存本轮对话"]
    T --> V["校验结构、引用与教学材料"]
    V --> D
    D --> E["按有效作答更新画像"]
```

- **如何接住一句「那用 R 呢」？** [会话记忆](backend/app/services/turn_memory.py) 从已完成轮次找回相关原话、题目条件和进度。[学习画像](backend/app/services/learner_profile.py) 提供跨会话偏好和知识点表现。旧题召回使用关键词，换一种表述可能漏掉记录。
- **如何核对回答？** [知识检索](backend/app/services/knowledge.py) 按专业筛选本地资料，后端校验引用 ID。可以区分本次检索命中的资料与一般知识讲解。
- **如何定位失败？** [教学服务](backend/app/services/learning.py) 保存调用任务、状态、耗时与尝试次数。重试时可复用已完成的步骤。[EvalHub](docs/评测中台.md) 用于复查路由、教学材料和用量。

</details>

## 本地运行

准备 Python 3.12、Node.js 20+、PostgreSQL 16。以下命令使用 PowerShell。教学模式无需安装 R。

### 1. 取得源码并准备数据库

```powershell
git clone https://github.com/jwxdd3719-hue/DataPilot.git
cd DataPilot
psql -U postgres -d postgres
```

在 psql 中执行以下语句。如果已有专用账号和空数据库，可直接在下一步填写连接串。

```sql
CREATE ROLE datapilot LOGIN PASSWORD 'datapilot';
CREATE DATABASE datapilot OWNER datapilot;
\q
```

### 2. 启动后端

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item .env.example .env
$secret = .\.venv\Scripts\python -c "import secrets; print(secrets.token_hex(32))"
[IO.File]::WriteAllText((Resolve-Path .env).Path, (Get-Content .env -Raw -Encoding utf8).Replace("SECRET_KEY=change-me", "SECRET_KEY=$secret"))
.\.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

以上复制配置的操作仅用于首次安装。示例中的 `DATABASE_URL` 对应上一步的本地数据库。启动时会自动建表、初始化演示账号和教学笔记。默认 `LLM_MODE=stub` 仅用于验证交互流程。

要体验真实对话，在 `backend/.env` 中设置 `LLM_MODE=real` 和对应服务的 `LLM_API_KEY`，核对 `LLM_BASE_URL`、`LLM_MODEL` 后重启后端。参见 [模型配置](docs/guide.md#agent-接入阿里云百炼)。真实调用可能产生费用，问题、上下文及相关图片可能发送给模型提供商，请先脱敏。

### 3. 启动前端

在项目根目录另开终端。

```powershell
cd frontend
npm ci
npm run dev
```

打开 [localhost:3000](http://localhost:3000)，使用 `demo@datapilot.local` 和 `demo123456` 登录。试着输入“同一批门店改版前后各有一条销售额记录，该怎么比较？请先解释假设，再给出 R 代码”。

> 示例凭据仅供本机开发。请勿将带有默认账号的服务直接暴露到公网。保持 `TEACHING_MODE=true`，使用单个后端进程。运行时模型设置由同一进程内所有用户共享。

## 开发与验证

- [前端](frontend/src/components/learning) 使用 Next.js、React、TypeScript 和 Tailwind CSS。在 `frontend` 中运行 `npx tsc --noEmit` 或 `npm run build`。
- [后端](backend/app) 使用 FastAPI、SQLAlchemy 和 PostgreSQL。默认配置为 `AGENT_ARCHITECTURE=single`，工作流入口见 [single_graph()](backend/app/agents/single.py)。
- [教学测试](backend/tests) 可在独立测试环境的 `backend` 下运行 `python -m pytest tests/test_conversation.py -q`。**测试夹具会删除并重建本机 datapilot_test 数据库**，依赖本机 postgres 管理员连接。完整历史回归还需要 R 环境。
- [EvalHub](docs/评测中台.md) 提供教学评测和结果复算。旧批次证据默认从仓库根目录的 `outputs/` 读取，也可通过系统环境变量 `DATAPILOT_EVIDENCE_ROOT` 指定路径。

## 许可与署名

原创代码采用 [MIT License](LICENSE)。界面参考及其许可见 [第三方声明](docs/THIRD_PARTY_NOTICES.md)。[MySQL](backend/knowledge/mysql8/README.md)、[R](backend/knowledge/r_foundations/README.md) 和 [统计学](backend/knowledge/statistics_foundations/README.md) 教学资料分别保留各自的授权、署名和改编声明。
