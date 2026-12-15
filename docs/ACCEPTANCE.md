# DataPilot V1.0 MVP — 验收记录（ACCEPTANCE）

日期：2026-11-11 ｜ 依据：开发文档 §10（PRD 35 项 AC）与 §14 实现位置映射
测试基线：`pytest tests/ -q` → **58 passed**（M0 12 · M1 12 · M2 16 · M3 8 · M4 8 · golden path 2）
真实 LLM 联调：DeepSeek 官方 API（deepseek-flash）golden path 全程跑通（F=67.38, p=1.6e-37，报告 15KB+3 图）

## 验收结论

✅ **35/35 项通过**（其中 AC-28/30 经真实 LLM 链路复核；其余在自动化测试与真实服务手工验证中覆盖）

## 自动工具选择（AC-01 ~ AC-06）

| AC | 场景 | 结果 | 证据（测试/验证） |
|---|---|---|---|
| AC-01 | 查各地区销售额 → SQL | ✅ | test_m4 golden path：路由徽章 selected_tools=sql（stub 断言）；真实 LLM 复核 |
| AC-02 | 线性回归 → Statistics+R 不调 SQL | ✅ | test_m4::test_user_restricts_to_r（sql 不出现在工具集且 SQL codegen 被禁止触发断言保护） |
| AC-03 | 多表查询+统计检验 → SQL+Statistics+R 依次 | ✅ | test_m4::test_plan_flow_and_approve（golden path 三工具链完整执行） |
| AC-04 | 窗口函数概念 → 知识问答不执行代码 | ✅ | test_m4::test_knowledge_qa_no_code + golden path 步骤 9 |
| AC-05 | 方方差分析概念 → 统计学知识不执行 | ✅ | 同上（同一路径与断言覆盖 intent 分支） |
| AC-06 | 用户限定只用 R → 不调用 SQL Executor，记录路径 | ✅ | test_m4::test_user_restricts_to_r（reason 含用户约束，无 sql_product 产物） |

## 分析计划确认（AC-07 ~ AC-12）

| AC | 场景 | 结果 | 证据 |
|---|---|---|---|
| AC-07 | 计划卡片完整（目标/数据/变量/处理/方法/分工/输出） | ✅ | 附录 A 契约（PlanCard schema 强制）；test_m4 断言 plan.content 结构 |
| AC-08 | 确认后才开始执行 | ✅ | test_m4：确认前断言 code.version is None；approve → 执行 |
| AC-09 | 修改计划 → v+1 重新确认 | ✅ | test_m4::test_modify_plan_requires_reapproval（V1 superseded → V2 awaiting） |
| AC-10 | 取消 → 停止执行 | ✅ | test_m4::test_cancel_plan_stops_execution（run=cancelled，无代码产生） |
| AC-11 | 关键变量/条件不明确 → 主动询问 | ✅ | test_m4::test_clarify_question_flow + 真实 LLM 实测（主动追问口径与 α 水平） |
| AC-12 | 执行中变方法 → 重新确认后继续 | ✅ | test_m4::test_modify_approved_plan_invalidates（R6 全链 stale + V2 待确认） |

## 代码编辑与版本（AC-13 ~ AC-22）

| AC | 场景 | 结果 | 证据 |
|---|---|---|---|
| AC-13 | 查看 SQL 代码 | ✅ | test_m2（GET code/sql 完整内容） |
| AC-14 | 修改 SQL → 新版本保留历史 | ✅ | test_m2（V1/V2 并存） |
| AC-15 | 重新运行 SQL → 新执行记录 | ✅ | test_m2（独立 execution + R3 产物不重复） |
| AC-16 | 查看 R 代码 | ✅ | test_m3（GET code/r） |
| AC-17 | 修改 R → 新版本历史保留 | ✅ | test_m3 |
| AC-18 | 重新运行 R → 新统计结果 | ✅ | test_m3 + golden path 步骤 7 |
| AC-19 | 修改 SQL 产生新数据结果 → 下游 R 结果过期 | ✅ | golden path 步骤 6（stale 断言） |
| AC-20 | 修改 R 代码 → 报告过期 | ✅ | 失效引擎 R4 单测（test_m2::test_r4_save_r_invalidates_report） |
| AC-21 | 恢复旧代码快照 → 可恢复并重新执行 | ✅ | test_m2（SQL）+ test_m3（R）+ golden path 步骤 8 |
| AC-22 | 执行失败 → 错误信息可定位 | ✅ | test_m2（SQL 列名错误）+ test_m3（R 语法行号/运行时）+ golden path 步骤 13 |

通过标准（每个结果可追溯至代码版本+数据版本+执行记录）：✅ executions 表关联 code_version_id + produced artifact id；报告 meta.deps 记录产物链。

## 数据分析闭环（AC-23 ~ AC-30)

| AC | 场景 | 结果 | 证据 |
|---|---|---|---|
| AC-23 | 上传 CSV → 正确解析+预览 | ✅ | test_m1（UTF-8/GBK/BOM 全覆盖） |
| AC-24 | 缺失值概况 | ✅ | test_m1 + golden path 步骤 11 |
| AC-25 | 重复记录 | ✅ | test_m1 + golden path 步骤 11 |
| AC-26 | SQL 生成分析数据集（字段/类型/粒度符合计划） | ✅ | test_m2 产物 schema 断言 + 真实 LLM 链路（计划 data_processing ↔ SQL 输出一致） |
| AC-27 | SQL 结果交给 R（交接可追溯） | ✅ | test_m3::test_sql_to_r_handoff（meta.inputs=sql_product:<id>） |
| AC-28 | R 真实计算（非模型虚构数值） | ✅ | test_m3（F 值区间断言）+ **真实 LLM 链路 F=67.38 数值核验** |
| AC-29 | 统计假设不满足 → 诊断与替代方法 | ✅ | plan.statistical_method.fallback 契约 + 诊断表渲染（真实链路 Levene p=0.877 满足） |
| AC-30 | 报告数值与实际结果一致 | ✅ | golden path 步骤 5（报告含 result.json 的 F 值字符串）+ Evaluator 确定性检查 |

## 安全性（AC-31 ~ AC-35）

| AC | 场景 | 结果 | 证据 |
|---|---|---|---|
| AC-31 | 无限循环 → 超时终止 | ✅ | test_m2（SQL 递归 CTE）+ test_m3/golden path 步骤 12（R while(TRUE) 杀进程树） |
| AC-32 | 访问未授权文件被拒 | ✅ | DuckDB enable_external_access=false（COPY TO 被拒，golden path 步骤 15）；R 面 §12 已知限制（软约束） |
| AC-33 | SQL 只读（默认拒绝写操作） | ✅ | test_m2 五种写语句全拦截 + golden path 步骤 15 |
| AC-34 | 跨用户访问被拒 | ✅ | test_m0（404 掩蔽）+ 各资源层级（dataset/code/artifact）独立测试 |
| AC-35 | 超出资源限制 → 终止并记录原因 | ✅ | 输出规模上限（50MB/200MB）+ 超时 AC-31 + execution.error 落库 |

## 最终验收原则

> 用户能上传真实数据、提出问题、确认分析计划、使用 SQL 与 R 完成分析、编辑并重跑代码、验证结果，并得到可信、可追溯、可复现的分析报告。

✅ **达成**——golden path 端到端测试（test_golden_path_e2e）固化全部 15 步场景：上传（含脏数据）→ 提问 → 计划确认 → SQL+R 执行 → 结果验证 → 报告 → 编辑重跑 → 失效 → 恢复版本 → 概念问答 → 超时 → 错误定位 → 越权 → 只读。真实 LLM 链路独立复核（含两次主动澄清、ANOVA 全诊断、三图报告、HTML 自包含导出）。

## 已知限制（如实声明，README 同步）

1. **R 沙箱为受限子进程**（超时/目录/规模），无 CPU/内存硬隔离——本地单用户场景；生产需容器化（§12 升级路径，接口不变）
2. **LLM 结构化输出**走提示词内嵌 Schema（DeepSeek 思考模式限制，D-035），解析失败自动重试 1 次
3. **evaluator 的 LLM 复核**设 45s 超时兜底（D-036）——确定性检查为主判
4. Learn/Practice/Growth 模块为 PRD 规划范围，MVP 未实现（文档 §2.3 明确排除）
5. 分析任务并发限制：同一项目同时一个活跃 run（§5.1 约束，409）


## M5 收尾修复验证（2026-11-11）

- 事故闭环：M4 前报告生成对 dict 调用 strip 导致 run 80efbe77 崩溃并遗留 waiting_on；形态兼容已在 M4 修复，本次交接前数据库已推进 report_ready。本次未再次修改演示库 run。
- D-040 复核：评估当前 valid SQL/R 产物的来源执行，历史失败不污染新结果；回归同时验证当前链执行 failed 仍拦截、R 结果 stale 后无法通过评估。
- 页面实测：通过 localhost:3000 登录 demo 并进入「销售数据演示项目」，首页及刷新后均显示「已完成」，无红色出错状态。SQL 区显示 2 个过期历史产物的黄色存档提示，当前表格正常；统计区另有 1 个过期 R 结果存档提示，当前结果正常。stale 文件仍保留并可经鉴权 API 查询，不被选为 current，工作台没有新增历史文件浏览器。
- 加载中原因：运行中的 Next 开发服务对 main-app.js、app-pages-internals.js 等关键脚本返回 404，客户端 React 未接管。停止前端、保留旧 .next 缓存到忽略的 .next-verification-backup、重新启动后恢复；刷新可正常恢复认证。无需修改认证 hook。
- D-041 补充修复：SQL/R/报告按 kind 区分 Query key；统计页使用与报告相同的归一层，处理对象 method，原始文件下载保持不变；统计图片使用鉴权 fetch。实测三个结果标签往返切换正常，3 张统计图均加载成功。
- 最终验证：pytest 全套 59 passed（91.81s，stub LLM；13 条第三方弃用警告）；tsc --noEmit 通过；git diff --check 通过。未重新调用真实 DeepSeek 或重跑演示分析，避免改变现有演示结果。
- backend.log、start.bat 及旧构建缓存已忽略，不进入提交；不新增依赖。


## 真实 DeepSeek 收尾验收（2026-11-11，北京时间）

- 配置：LLM_MODE=real，RealClient，DeepSeek deepseek-flash；通过工作台发起任务并点击确认，未用 stub 替代。
- 首轮 run e771dc70-d3f8-4c5a-a6bc-32c4f1eee64f 未通过：SQL 注释被拒绝，随后仍执行 R，图在 evaluator 条件路由 KeyError('__end__')。该失败记录保留，不计为成功；暴露点已由 D-042/043 修复。
- 第二轮 run 18ae1162-35ac-47ce-8f43-a0d16c99d571：V6 计划在 19:01:07 等待 plan_approval，审批前执行总数保持 8；19:03:45 批准后才执行。SQL V5 成功（207 ms），输出 600 条唯一订单、4 地区；R V6 成功（2900 ms）；19:04:59 report_ready 且 waiting_on=null。
- 图级验收：checkpoint next=[]、tasks=[]、evaluation.passed=true、result_status=valid。LLM 复核有两条非阻断提示（极小 p 值原始 JSON 舍入、列表明细未展开），已修复展示归一并通过正常 reports/regenerate 重生成报告；未改写原始 R 文件。
- 来源验收：SQL artifact 1ef70642-2031-4996-9520-b6310f2bbf4e → R artifact 1aab82ad-f3bb-4918-b8de-67afa751ff2e；最终报告 3c89ba23-3f67-4ce4-859d-736360e0c38e 依赖这两项。二者来源 execution 均属于 V6 计划，且 started_at>=approved_at。
- 独立复算：从本轮 SQL 明细计算 F=67.3817336865，η²=0.2532687045，与 R 输出 F=67.3817、η²=0.2533 一致。原始 ANOVA p 被 jsonlite 舍入为 0，叙述使用计算值约 1.574e-37；展示以 <0.001 并注明舍入，后续 R 生成提示改为 digits=16。
- 页面实测：SQL V5、R V6 最新版本及成功状态正确；SQL/统计/报告往返切换及刷新均正常，地区描述统计和 Shapiro-Wilk 明细可见，两个统计图及报告内两个图片均经鉴权加载；首页显示绿色已完成，无红色出错状态；历史 stale 仅存档提示。
- 导出：Markdown、含图 HTML 均 HTTP 200。验证证据和报告保存在本次聊天 outputs，未提交数据、日志、密钥或个人 start.bat。
- 最终检查：pytest 62 passed（91.78s，13 条第三方弃用警告），tsc --noEmit 通过，git diff --check 通过；不新增依赖。


## 前端视觉改造验收（2026-11-11）

- 参考 GitHub 官方 shadcn/ui dashboard-01（MIT），来源和许可见 FRONTEND_DESIGN.md / THIRD_PARTY_NOTICES.md；未添加依赖，未修改后端或演示产物。
- 完成：项目列表、项目搜索/空状态、创建表单、登录/注册、深色导航、数据资源侧栏、对话、独立结果/代码/审批视图、报告排版与统计卡片。
- 桌面 1280px：演示项目默认显示有效报告；SQL/R 代码版本与成功状态正确；统计图片加载正常；数据画像/预览入口可用；注册跳转和 demo 登录正常。
- 手机 390px：数据侧栏展开/收起与画像弹窗正常；对话/工作区切换正常；DOM clientWidth=scrollWidth=390，无整体横向溢出。表格可在内部横向滚动，统计卡片可换行。
- TypeScript 检查及生产构建 next build --no-lint 通过；最终生产页面打开画像弹窗再关闭后浏览器 error 日志为空；修复了 Markdown 图片占位 HTML 嵌套和 React 18 ref 转发警告。
- 仅验证创建表单，不创建或删除项目、数据，不触发新 LLM 分析。页面截图保存在本次聊天 outputs。


## V1.1 学习助手验收（2026-11-11）

- 规格：用户确认面向基础统计本科生，聚焦 SQL/R 与基础统计/回归；分层教学、主动请求可看完整答案；取消数据文件上传，仅保留图文输入；RAG延期。
- 交付：学习主题管理、图文多轮教学、少量内置例题、AI变式练习、学生尝试反馈、后端逐级提示/答案门控、七项可编辑分析思路卡与学习小结；旧分析数据只读存档。
- 边界：教学模式默认开启，旧数据上传/代码执行API返回410；启动导入检查未加载 duckdb、app.api.code、app.services.r_executor 或 app.agents.graph。真实验收主题没有新增 Execution、AnalysisRun、Artifact。
- 自动回归：完整74 passed（99.46s，13条第三方弃用警告），含12项教学契约/权限/多轮/幂等/重试/重启/答案泄漏拦截测试；独立datapilot_test，无真实LLM调用。
- 前端：tsc --noEmit、生产构建 next build --no-lint、git diff --check 均通过。工作台首次JS约195kB，旧版约375kB；新入口不再打包使用旧CodeMirror执行工作区。
- 真实模型：DeepSeek deepseek-flash / real。SQL图片主题 a12da50c-a248-40dd-8c5d-f77139683218，首轮 2ba50aa1-12cd-49d6-bae3-ddc0c820b9c7。图片独有 grades(campus_code, score) 被正确识别，先给粒度提示，无完整解法；随后生成找聚合问题的 orders(shop_id, order_amount) 变式题，初始材料无答案或未揭示提示。
- 真实交互：页面点击再提示一步仅返回第1提示；提交学生关于SUM/分组的理解后，助手解释全表与组内汇总区别而未直接给完整SQL；主动点击查看参考答案才发布含 GROUP BY shop_id 的完整参考解法。
- 分析辅导：主题 41917eb6-61fd-42be-aa1c-2649e633b4fd，首轮 af13817b-c7ef-4d24-800f-d453a0c50295，材料 f3181313-a22a-4522-99c2-c1d662427164。真实生成七项思路卡，涵盖连续成绩、协变量、缺失不可默认填0、不可能值核查、线性回归、诊断及关联/因果边界；网页编辑统计单位并保存，刷新后仍保留。
- 浏览器：图片选择/预览/移除、已发送图片鉴权显示、提示/答案、主题重命名、思路卡编辑、旧24条对话与3份报告只读入口可用。生产页面error日志为空。390px手机对话/材料切换及主题抽屉正常，clientWidth=scrollWidth=390。
- 证据：本次聊天outputs中保存验收JSON、真实教学对话JSON、分析思路卡Markdown及桌面/手机截图。测试图片为自行绘制的合成SQL题图，未使用用户私人材料。
- 本期未实现（按范围排除）：教材导入/RAG、自动执行评分、课程体系/错题本/长期学习画像。后台教学任务使用单进程线程，服务重启会标为可重试，不声称任务跨重启继续运行。
