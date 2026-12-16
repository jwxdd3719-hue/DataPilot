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

**「门店改版后，销售额提高了吗？」** 写出检验代码之前，先要弄清楚一件事。改版前后记录的是同一批门店，还是两批不同的门店？

DataPilot 是面向数据分析初学者的 AI 助教。你可以带着一道题、一段代码或一张报错截图开始。它会结合你已经说过的条件解释方法，接着帮你读懂代码。学完后，换一道题试试，再根据练习记录决定下一次复习什么。

[![DataPilot 对话演示，从配对设计追问到 R 实现](demo/preview.png)](https://jwxdd3719-hue.github.io/DataPilot/)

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

在线演示还可在右上角启用 [WebLLM](https://github.com/mlc-ai/web-llm) 自由问答，无需 API Key。浏览器需支持 WebGPU，首次使用需下载约 1 GB 的模型文件。

本地应用的默认教学模式可以阅读和解释代码，不执行 SQL 或 R，也不接收 CSV、Excel 或 PDF 文件。你可以展开回答中的参考资料核对引用，并在自己的环境中验证代码。

## 教学架构

主对话默认由[同一个教学 Agent](backend/app/agents/single.py) 分两步完成。准备阶段识别问题、选择专业模块，讲解阶段按需[检索教学笔记](backend/app/services/knowledge.py)，结合已知条件作答。缺少关键条件时，Agent 会先追问。

[![DataPilot 教学架构图，左侧为主教学对话，右侧为开发中的独立学业顾问](docs/datapilot-architecture.svg)](docs/datapilot-architecture.svg)

**开发中的学业顾问**使用独立的系统提示词。你可以直接咨询，也可以让它先询问基础和目标，再制定分阶段计划。顾问可参考学习画像，主对话不会自动使用这份计划。此功能尚未随 GitHub 主分支发布。

<details>
<summary>查看单轮教学流程与实现细节</summary>

```mermaid
flowchart TD
    U["问题、截图或追问"] --> C["恢复相关对话、题目条件和学习偏好"]
    C --> P["prepare · 理解意图，选择专业模块"]
    P --> Q{"需要澄清问题吗？"}
    Q -->|是| A["teach · 询问关键条件"]
    Q -->|否| K["按所选模块检索教学笔记"]
    K --> T["teach · 结合上下文生成讲解与代码"]
    A --> D["保存本轮对话"]
    T --> V["校验结构、引用与教学材料"]
    V --> D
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
