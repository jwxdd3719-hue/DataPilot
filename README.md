# DataPilot · 数据分析学习助手

用中文学 **SQL、R 和应用统计**。把报错截图或自己的解法发给 DataPilot，跟着讲解走一步，做一道变式题，再根据作答记录复习容易出错的知识点。

**[三分钟互动演示](https://jwxdd3719-hue.github.io/DataPilot/)** · [本地运行](#本地运行) · [使用指南](docs/guide.md) · [知识库](backend/knowledge/README.md) · [MIT](LICENSE)

## 试一题

> 一座城市有两笔订单，各 600 元。要找出总成交额超过 1000 元的城市，为什么用 `WHERE amount > 1000` 会漏掉它？

`WHERE` 会先过滤每笔订单，两笔都过不了。先按城市分组，再用 `HAVING SUM(amount) > 1000` 筛选，就能保留总额 1200 元的这组。

在线演示还可以试做 R 缺失值处理和配对检验。选错时会解释原因，也可以逐级查看提示。演示使用预设反馈，无需登录或 API Key，刷新后进度清空。下载源码后双击 [demo/index.html](demo/index.html) 也能离线体验。

[![互动演示截图，点击开始练习](demo/preview.png)](https://jwxdd3719-hue.github.io/DataPilot/)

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

打开 [localhost:3000](http://localhost:3000)，使用 `demo@datapilot.local` 和 `demo123456` 登录。试着输入“用两笔订单解释 WHERE 和 HAVING 的区别，然后让我自己写一道题”。

> 示例凭据仅供本机开发。请勿将带有默认账号的服务直接暴露到公网。保持 `TEACHING_MODE=true`，使用单个后端进程。运行时模型设置由同一进程内所有用户共享。

## 开发与验证

- [前端](frontend/src/components/learning) 使用 Next.js、React、TypeScript 和 Tailwind CSS。在 `frontend` 中运行 `npx tsc --noEmit` 或 `npm run build`。
- [后端](backend/app) 使用 FastAPI、SQLAlchemy 和 PostgreSQL。[教学编排](backend/app/agents/orchestrator.py) 支持统一老师和多 Agent 两种模式，示例默认 `AGENT_ARCHITECTURE=single`。
- [教学测试](backend/tests) 可在独立测试环境的 `backend` 下运行 `python -m pytest tests/test_conversation.py -q`。**测试夹具会删除并重建本机 datapilot_test 数据库**，依赖本机 postgres 管理员连接。完整历史回归还需要 R 环境。
- [EvalHub](docs/评测中台.md) 提供教学评测和结果复算。旧批次证据默认从仓库根目录的 `outputs/` 读取，也可通过系统环境变量 `DATAPILOT_EVIDENCE_ROOT` 指定路径。

## 许可与署名

原创代码采用 [MIT License](LICENSE)。界面参考及其许可见 [第三方声明](docs/THIRD_PARTY_NOTICES.md)。[MySQL](backend/knowledge/mysql8/README.md)、[R](backend/knowledge/r_foundations/README.md) 和 [统计学](backend/knowledge/statistics_foundations/README.md) 教学资料分别保留各自的授权、署名和改编声明。
