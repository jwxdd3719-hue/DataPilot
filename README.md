# DataPilot · 数据分析教学 Agent

**在同一个对话里，从「该用什么方法」追问到「这段 R 代码为什么这样写」。** DataPilot 面向正在学习 SQL、R 和应用统计的人。你可以直接贴代码、报错截图或研究问题，随时补充条件、纠正前提，也可以回到之前没讲完的一步。

**[打开对话 Demo](https://jwxdd3719-hue.github.io/DataPilot/)** · [Agent 如何回答问题](#agent-如何回答问题) · [本地运行](#本地运行) · [使用指南](docs/guide.md) · [MIT](LICENSE)

## 试着改变一个条件

> **你**　同一批门店改版前后，怎么比较销售额？<br>
> **DataPilot**　先按门店 ID 对齐，计算每家店的前后差。如果各店差值独立且近似正态，可以考虑配对 t 检验。<br>
> **你**　那用 R 怎么写？<br>
> **DataPilot**　沿用刚才的配对设计，把改版后的销售额放在前面。这样正差值表示增长。

```r
d <- df[complete.cases(df$before, df$after), ]
t.test(d$after, d$before, paired = TRUE)
```

再追问 **「如果是两批不同的门店呢？」**。配对前提变了，原来的代码就不适用。接下来需要确认两组是否独立、比较均值是否合适，再考虑 Welch 两样本 t 检验。

[![对话演示：从配对设计追问到 R 实现](demo/preview.png)](https://jwxdd3719-hue.github.io/DataPilot/)

### 在线体验与完整应用

- **[在线 Demo](https://jwxdd3719-hue.github.io/DataPilot/)** 可直接输入问题、贴代码、切换会话。默认由浏览器匹配场景规则并检索 [项目内置教学笔记](backend/app/services/knowledge.py) 的静态副本，覆盖有限。点击「本轮依据」查看匹配情况。刷新后清空对话。
- **自由问答** 可在右上角选择浏览器本地模型。首次需下载约 1 GB 的模型文件，依赖 WebGPU 和可访问的模型源。通过 [WebLLM](https://github.com/mlc-ai/web-llm) 在本机生成回答，无需 API Key。
- **完整 Agent** 需要[本地启动](#本地运行)并配置 `LLM_MODE=real`。GitHub Pages 上的演示没有连接生产后端。下文的 LangGraph 编排、图片理解、持久记忆和学习画像由完整应用提供。

## Agent 如何回答问题

DataPilot 用 LangGraph 组织教学对话。每轮先判断用户是在提新问题、补充条件，还是追问前面的步骤。计划里记录已知条件、待确认信息、当前步骤和需要调用的专业模块。

```mermaid
flowchart TD
    U["问题、截图或追问"] --> C["恢复当前题目、相关历史与学习偏好"]
    C --> P["理解意图，规划本轮教学步骤"]
    P --> S["single · 统一老师选择专业模块"]
    P --> M["multi · 主 Agent 按顺序调度专业 Agent"]
    K[("SQL / R / 应用统计教学笔记")] -. 按领域检索 .-> S
    K -. 按领域检索 .-> M
    S --> T["统一生成讲解"]
    M --> A["单个结果直接返回，多个结果合并讲解"]
    T --> V["校验结构、引用与教学材料"]
    A --> V
    V --> D["保存轮次，更新题目进度"]
    D --> U
```

| 编排方式 | 同一句「怎么选检验，再用 R 实现？」会怎样处理 |
| --- | --- |
| [统一老师 single](backend/app/agents/single.py) · 默认 | 先制定计划，分别检索统计与 R 资料，再由同一位老师把检验前提和代码串起来。 |
| [多 Agent 协作 multi](backend/app/agents/orchestrator.py) | 主 Agent 可先安排统计 Agent 判断设计，再让 R Agent 读取前一步的公开讲解并写出实现。主 Agent 汇总为一条回复，学生始终在同一个窗口追问。 |

在 `backend/.env` 中修改 `AGENT_ARCHITECTURE=single` 或 `multi` 并重启后端。两种方式共享会话、教学规则与学习画像。

- **如何接住一句「那用 R 呢」？** [会话记忆](backend/app/services/turn_memory.py) 从已完成轮次找回相关原话、题目条件和进度。[学习画像](backend/app/services/learner_profile.py) 提供跨会话偏好和知识点表现。旧题召回使用关键词，换一种表述可能漏掉记录。
- **如何核对回答？** [知识检索](backend/app/services/knowledge.py) 按专业筛选本地资料，后端校验引用 ID。可以区分本次检索命中的资料与一般知识讲解。
- **如何定位失败？** [教学服务](backend/app/services/learning.py) 保存调用任务、状态、耗时与尝试次数。重试时可复用已完成的步骤。[EvalHub](docs/评测中台.md) 用于复查路由、教学材料和用量。

## 完整应用能做什么

| 学习场景 | 可以这样用 |
| --- | --- |
| 调试 SQL 和 R | 粘贴代码、题目或报错截图，追问某一步为什么出错。每条消息最多 3 张图片，支持 PNG、JPEG 和 WebP。 |
| 选择统计方法 | 从研究问题、变量类型和数据结构入手，整理可编辑的分析思路卡，再追问如何用 R 实现。 |
| 检查理解 | 回答讲解中的检查题，或点击“来道练习”。提交自己的尝试获取反馈，按需展开提示和参考答案。 |
| 安排复习 | 多个会话分别保留题目和对话。学习画像汇总知识点、常见错因和到期复习，区分独立答对与提示后答对。复习时间是启发式估计。 |
| 核对来源和用量 | 本地检索教学笔记并展示引用。可切换支持的模型与思考档位，查看上下文占用和用量估算。 |

默认教学模式通过阅读代码提供反馈，不执行 SQL 或 R，不接收 CSV、Excel 或 PDF 数据文件。模型回答可能出错，请用自己的环境核对结果。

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
- [后端](backend/app) 使用 FastAPI、SQLAlchemy 和 PostgreSQL。[教学编排](backend/app/agents/orchestrator.py) 支持统一老师和多 Agent 两种模式，示例默认 `AGENT_ARCHITECTURE=single`。
- [教学测试](backend/tests) 可在独立测试环境的 `backend` 下运行 `python -m pytest tests/test_conversation.py -q`。**测试夹具会删除并重建本机 datapilot_test 数据库**，依赖本机 postgres 管理员连接。完整历史回归还需要 R 环境。
- [EvalHub](docs/评测中台.md) 提供教学评测和结果复算。旧批次证据默认从仓库根目录的 `outputs/` 读取，也可通过系统环境变量 `DATAPILOT_EVIDENCE_ROOT` 指定路径。

## 许可与署名

原创代码采用 [MIT License](LICENSE)。界面参考及其许可见 [第三方声明](docs/THIRD_PARTY_NOTICES.md)。[MySQL](backend/knowledge/mysql8/README.md)、[R](backend/knowledge/r_foundations/README.md) 和 [统计学](backend/knowledge/statistics_foundations/README.md) 教学资料分别保留各自的授权、署名和改编声明。
