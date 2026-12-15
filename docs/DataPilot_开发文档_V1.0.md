# V1.6.0 讲透优先：取消理解检查点，改题末例题（2026-11-23）

产品决定：把"讲完一步就出一道四选一"换成"一条 reply 把当前待补步骤讲透并给出可照做的结论或完整代码，本题骨架全部讲到之后追加一道题末例题"。教学范围、三个专业、single 默认与 multi 候选、无代码执行/绘图/数据文件上传、§3/§17 两条自我约束（不新增依赖、不扩 Agent 能力边界）均不变；无新表、无新依赖、无迁移框架（`learning_materials.kind` 是自由文本列，`check` 只停止新生成，旧行照旧读）。决策见 DECISIONS D-V1.6.0-01…03 与 D-EV-20/21。

- 契约 backend/app/agents/teaching.py + single.py：`TeachingReply.check` 与 `Check` 模型删除，改 `taught_step`（可选，逐字取自本轮给定步骤之一，声明这条 reply 实际讲到的最后一步）；SYSTEM 提示词换成"讲课节奏 + 题末例题"两段。`contract_stamp.SCHEMA_VERSION` 2→3，材料自身仍冻结当时指纹，旧材料不被新规则重判。
- 闸 backend/app/agents/teaching_policy.py：`contract()` 下发本轮骨架与已讲到集合，`violation()` 新增三条硬约束——`STEP_LIST`（自述步骤必须在骨架里）、`EXAMPLE_EARLY`（骨架没讲完不许发例题，并列出待讲步骤）、`EXAMPLE_NO_ARTIFACT`（学生要完整代码时，交付物未成型不许发例题）；可选附件不合规就丢弃并记 `example_dropped`（原 `checkpoint_dropped` 的后继），讲解正文照旧交付。旧的 `check` 逐字校验与"先讲后练"在检查点上的分支一并撤掉。
- 篇幅 backend/app/agents/teaching_policy.py + config：full_code 题 20000 字符、detailed 6000、formula/short 600；`TEACHING_MAX_TOKENS` 8192→16384（`.env.example` 同步）。放宽是为了让"讲透一步 + 一整段可提交代码"装得下，不是放松篇幅——超上限仍按 `within_budget` 判失败。
- 进度 backend/app/services/progress.py（新）：`key()` 去空白对齐 `checks`，`covered()` 把 `covered` ∪ `steps[:step_index]` ∪ `mastered` ∪ 通过的旧卡折成一个讲到集合（旧会话进度不回退），`frontier()` 取第一个缺口，`teach()` 按自述讲到第 k 步即记 k 及之前，`apply()` 把讲到集合归一到骨架顺序并重算指针。`learning.drive_turn` 只在真正授课的轮次记账（澄清与超范围不记）；`grade_check` 退为 legacy 读路径，已存在的检查点卡仍可判定并走 `progress.apply`。
- 评测中台 backend/evalhub：判定按证据自身的 `contract_v` 分代（v1/v2 判 `card_delivered/anchored/progress_delta`，v3 判 `example_present/example_gated/example_plain/covered_delta`），runner 在提交**之前**读一遍会话状态拿 `covered_before/step_index_before`、轮后拿 `covered_after/step_index_after` 与 `taught_step`（v3 指针在轮内移动，事后读会把指针继承掩盖掉），报表列与"被丢弃"口径随代别切换但旧批数字逐项不变；`r-few-shot-ab` 的 `requires` 与两臂期望指纹按 v3 重探（off `ca6d58d352af656a`、on `fe58d1078c9ee6fa`，\$0 探针 `--verify` 通过）。用法与口径见 docs/评测中台.md 的「契约换代（V1.6.0，契约 v3）」。
- 前端（V1.6.0-B）已于 2026-11-24 用批内已付会话做 \$0 只读点验（决策 D-V1.6.0-04）：v3 格渲染"讲透一条 + 完整代码"且页面上没有任何卡片节点，进度行是"讲到 6/6 · 本题步骤已全部讲到"；`steps=0` 的空骨架格进度行整行不出现、不报错；检查点时代的旧会话里 `check` 卡仍能渲染、选项仍 disabled 并写着"判定在后端完成，本轮没有再调用模型。"，进度行"讲到 2/6 · 已讲到 1 步"证明 `mastered` 折进了讲到集合、旧会话进度没被换代清零。**未点验的一条如实留着**：v3 题末例题的文字渲染——库里 v3 时代从未生成 `example` 材料（0/60），只能等邀请语重写后的下一批真实批再看；`ModelSettings.tsx` 里"检查点等结构化卡片更易校验不过而被丢弃"的档位说明仍是检查点时代措辞，留 V1.6.1。

验收：`tests/test_examples_v160.py` 覆盖 v3 交付物（`example.content == {"text": …}`、`private.contract.v == 3`、`logged.covered == STEPS[:3]`、抢跑例题被丢弃并记事件、纠正后仍不合规则丢弃而讲解照旧、legacy 检查点卡仍可判定、v1.6 之前会话的进度读回不回退）。evalhub 四期 121 项绿、全量 427 passed（`work/v160-full-pytest-rerun-2026-11-24.log`，2026-11-24），其中四批旧证据的 `verify` 复算逐项相等（484 / 125+5+8 / 413 / 36）——换代没有改写任何旧数字。真实 v3 批已跑完（2026-11-23，`r-few-shot-ab` 60 格 = 15 题 × on/off × 2 轮，0 格 infra，两臂指纹恰为登记值）：实付 \$0.153892（低谷）–\$0.307775（高峰），预算走 \$0.25 抬到 \$0.36 的追加批准、批到的 \$0.52 没用上；R 判分 on 臂 30/30、off 臂 25/30，五处非 pass 全在 off 臂，但两侧 Wilson 区间重叠，只作方向性表述（D-EV-25）。开跑前那条 \$0.1513 的 dry-run 高峰低估了 2.03 倍，根因是取样混了契约代——已改成按 `contract_v` 取样并在混代时明写"这条是下限"（D-EV-27）。题末例题 0/60 触发，判为提示词缺陷排进 V1.6.1（D-V1.6.1-01）。回放语料仍是 v1 契约录的，例题闸的 \$0 行为级覆盖要等按真实 v3 证据重建语料（V1.6.1）。数字与读法见 docs/评测中台.md 的「第一批 v3 真实批」。

---

# V1.5.0 多会话、模型档位与会话栏观测（2026-11-22）

用户要求：能选自己接入的模型与思考强度、要 LearnHarness 式左侧会话栏、在输入框下方显示上下文占用与模型，并把改进压进一个版本。教学范围、三个专业、single 默认与 multi 候选、无代码执行/绘图/数据文件上传、§3/§17 依赖清单均不变；新增列与索引走幂等增量迁移，无新表、无新依赖、无迁移框架。会话栏只借信息结构不借配色。产品决策见 DECISIONS D-V1.5.0-01…13；§3/§17 两条自我约束（不新增依赖、不超出既有 Agent 能力边界）按用户批准保留为默认约束，未来版本需要加包或扩能力时必须在改动方案里单列例外并单独批准（D-V1.5.0-11）。

- 多会话数据层 backend/app/services/conversations.py + backend/app/db/migrate_v15.py：`learning_conversations` 增列 title/pinned/archived_at/deleted_at，解除 `user_id` 唯一约束改普通索引；容器 project 与会话一一对应，因此所有权、client_id 幂等与项目行锁原样沿用，并发仍是账号级单轮串行（同账号另一会话在跑返回 409）。旧库升级时把升级前的行命名为“默认会话”，新建草稿写入可读标题“新会话”而不是空串——迁移每次启动都跑，空串只作旧行标记，否则重启会把刚建的会话改名（回归 `test_restart_migration_keeps_draft_sessions_draft_named`）。标题取本轮提问前 24 字本地截断，纯图片提问记“图片提问”，显式命名过的会话不被后续提问覆盖。
- 会话 API backend/app/api/conversation.py：`GET /api/learning/conversations[?archived=true]` 列表（置顶优先、再按最近活动，带 turn_count/pending/practice/last_turn_at）、`POST /api/learning/conversations`（可选标题）、`PATCH /api/learning/conversations/{cid}`（标题或置顶，空标题与空请求体 400）、`POST .../archive`（归档同时取消置顶）、`POST .../restore`、`DELETE .../{cid}`（204，生成中 409）。删除只留不含内容的墓碑：title 清空、state 置空，级联清 turns/materials/images/agent_calls，容器 project 标 deleted，之后读写一律 404；归档会话仍可读但发问与材料操作返回 410。兼容入口 `POST /api/learning/conversation` 仍返回该账号最近可用会话，全归档时新开一个。
- 模型 allowlist 与思考档位 backend/app/agents/model_profile.py：白名单 deepseek-flash（支持题图）与 deepseek-v4-pro（不支持题图），别名 deepseek-v4-flash 归一化，名单外一律 400；统一四档 off/low/medium/high 由 provider 映射（off→`thinking:{type:"disabled"}`，low/medium/high→`thinking enabled` + `reasoning_effort` low/high/max），输出预算 8192/16384/32768/65536 且不超过模型上限 393,216。`llm.RealClient` 把 thinking 经 `extra_body` 送达（作为普通 kwarg 会被 openai SDK 判成未知参数），并把 model/effort/预算写进 `learning_agent_calls` 与 cache.jsonl 观测行。`GET /api/learning/models` 一次返回名单、当前选择、每档 `effort_preview`（实际发送参数与输出预算）与费率；`PATCH /api/settings/llm` 归一化后改当前进程配置，重启回 `.env`。`contract_stamp` 纳入 `llm_reasoning_effort`，档位变化即契约变化。默认档位为 medium：真实调用证明 provider 默认是“思考开启 + effort high”，即 V1.4 的生效行为，off 不是“现状而是更省的一档”。档位实测（6 道检查点题 × off/low/high，18 轮真实请求，程序判定）：卡片送达 off 3/6、low 4/6、high 6/6，off/low 各有 1 轮整轮硬失败，平均时延 10.5s/16.0s/31.6s，6 轮费用 $0.012–0.024/$0.014–0.029/$0.023–0.045；被丢弃的卡片原因全是 choices 与 misreads 数量不一致。结论是 medium 继续当默认（V1.4 参照 6/7 送达、0 硬失败、12.0s），high 只多买到“卡片齐”而买不到“卡片指对刚讲那一步”，off 不适合要出检查点的题；frontier 命中率的绝对值（off 0/3、low 1/4、high 0/6）受“18 轮共用一个会话、同题共用一份步骤骨架”造成的指针继承影响，已按“一用例一会话”重测修正为 off 2/3、low 3/5、high 2/6（总体 7/14：7 张锚定卡答对后进度 0→1，另 10 张学生答对而进度不动）；重测后横向对比方向不变（off 66.7%、low 60.0%、high 33.3%，加大思考量不改善出题指向），并新暴露“本轮没有步骤骨架时 check.step 不受任何校验”的漏口（D-V1.5.1-02/03）。该错配的根因是契约没有绑定“本轮教第几步”而进度只在锚定 frontier 时推进，已立为 V1.5.1 首项（D-V1.5.1-01，测量口径修正见 D-V1.5.1-01a）；证据与口径限制见 outputs/v150_tiers_smoke_2026-11-22/ 与 outputs/v150_frontier_retest_2026-11-22/，档位结论见 D-V1.5.0-13。
- 可靠性 backend/app/agents/orchestrator.py + json_output.py：Schema 拒绝的纠正轮不再只收到常量文案，`format_reason` 给出违规字段路径与规则文案（不回显模型正文），规则本身点明 choices 与 misreads 数量必须一致；仍失败的最后一次只对可选 `check` 卡片降级丢弃并完整重跑引用/材料/契约校验，学生点名要的练习照旧报错——misreads 与 choices 长度不一致会在 `last_misread[choice]` 越界，因此补齐或截断都不可接受。`format_rejected` 事件带 detail，新增 `checkpoint_dropped` 事件，失败留在证据里。
- 观测 backend/app/services/usage.py：`GET /api/learning/conversations/{cid}/usage` 返回本轮与会话累计的 agent_calls/llm_round_trips/tokens/费用区间（低谷与高峰两档），并区分 `calls_unreported`（token 未上报）与 `calls_unpriced`（模型不在费率表）；上下文占用取本轮最大的一次真实输入 token ÷ 模型上限，缺观测时 `ratio:null` 且前端显示“未上报”，不伪装成 0。
- 前端 frontend/src/components/learning/：`LearningSidebar.tsx` 会话列表（搜索、全部/进行中/有练习筛选、行菜单重命名/置顶/归档/删除、已归档折叠区恢复与删除、删除二次确认写明轮数与不可撤销）、`LearningStatus.tsx` 输入框下方状态行（模型 · 思考档、上下文占用、本轮与会话累计费用、契约指纹）、`ModelSettings.tsx` 模型与档位面板（名单卡片、四档说明、实际发送参数预览、题图不支持提示、仅当前进程生效说明）。行操作按钮不再 hover-only（应用内视口是抽屉，触屏点不到）。缓存失效约定：全局 `refetchOnWindowFocus:false` 下，新建会话的 bootstrap 查询 `refetchOnMount:'always'`、归档/恢复同时失效两份列表、打开设置面板时失效 `settings-llm`、本轮 busy→idle 时刷新列表并清掉成功前的错误提示，否则会“看不见刚建的会话”“归档后还能发消息”“状态行停在旧契约”。

验收：全套 295 项 pytest 通过（含 V1.5 新增 model_profile/sessions/usage 三个文件、3 项检查点降级与纠正轮用例、迁移重启回归；提交前后两次全量各 295 passed，用时 152.57s 与 230.99s）。其间有一次全量在旧版非教学用例 `test_golden_path_reruns_are_deterministic`（SQL 重复执行产物不累积）负载下 failed，单跑与重跑均通过，属 V1.4 已记录的既有波动而非本轮回归，断言未放宽。`npx tsc --noEmit` 与 `npm run build` 通过（仅剩既有 `<img>` 提醒）。真实浏览器逐项点验：新建与自动命名、重命名（空标题被拦并提示“会话标题不能为空”）、置顶与“取消置顶”文案、归档后输入框换成只读横幅且检查点选项禁用、恢复后可继续、删除先取消再确认并核对级联（turns/materials/images 归零、容器 project 标 deleted、墓碑 title/state 清空）、搜索与筛选、切换会话看到各自历史与用量、模型切到 v4-pro 后状态行与契约指纹变化并回滚。旧数据（V1.4 之前 `learning_agent_calls` token 为 NULL）在状态行如实显示“未上报”。方案 §九 的档位实测按用户批准的 B 案执行（6 题 × off/low/high = 18 轮真实请求，不加 v4-pro 对照，$0.049–0.098），medium 沿用 V1.4 参照不重复花钱；§3/§17 两条约束按“保留为默认、例外单独批”继续有效（D-V1.5.0-11）。证据见 outputs/v150_plan_2026-11-22/ 与 outputs/v150_tiers_smoke_2026-11-22/。

---

# 评测中台 evalhub P0（2026-11-22，工具侧，不改产品行为）

用户要求给 agent 做一个评测中台，边界先固定：只服务 DataPilot（内部台）、场景是版本前跑批出报告 + 线上真实会话回归、判定用程序层加"先人工校准才许上桌"的模型裁判、题源是合成题加用户手工脱敏的真实题、每批 ≤\$1、裁判模型继续 deepseek-flash、线上学生原文不进 provider、代码进仓 `backend/evalhub` + `backend/evals`。P0 零花费，只做一件事：把已经跑完的四批证据回收成有主的数据，并证明新口径不漂移。

- 六张表 `eval_runs`/`eval_run_items`/`eval_checks`/`eval_scores`/`eval_labels`/`eval_alerts` 自带 `EvalBase`，`ensure_database_ready()` 不碰；落库按 `(suite, evidence_dir)` 与 `(run, case, variant, round)` 幂等 upsert。`eval_checks.met` 三态（NULL 是 na，不是 fail 也不抹分母），`subject` 分 product/harness 两层且永不合并成一个平均分，程序层是唯一门禁。
- 注册表 `backend/evals/{cases,suites,rubrics}.json` 是唯一用例真源：旧四批回收出 checkpoint 10 题 + teaching_ab 19 题、4 个 suite；`evals/rubrics.json` 首次消费 BC-01…BC-06 台账（6 条，不是改动方案原先写的 8 条），并要求它与 `evals/teaching_ab_cases.json` 逐字段相等、只允许多出 `disposition`。
- `contract_stable` 的期望指纹来自独立来源（tiers/retest 用 `fidelity_probe.json`，checkpoint-smoke 用 `metadata.json`），不从被检行反推；未登记期望值一律 na。旧实现拿本行指纹当期望值属自证，已修（D-EV-03）。
- 验收判据即"逐项复算等于旧 `summary.json`"：checkpoint-smoke 484 项、tiers-smoke 125 复算 + 5 carried + 8 条声明不复算、frontier-retest 413 项、architecture-ab 36 项，0 项 mismatch/missing/extra。两处表示差异不算漂移但必须先归一化：PG `timestamptz` 按 UTC+8 回读（旧时间串原样存进 `run.notes.carried`），`None` 键序列化成 `"null"`、tuple 变 list（两侧都过一遍 JSON 再比）。
- `run.git_commit`/`git_dirty` 只装旧批自己登记的修订：四批里只有 architecture-ab 登记过（`implementation_commit=1d38718`），其余三批留 NULL 并在 `notes.revision_note` 写明原因，导入当时中台的修订另存 `notes.import_revision`——不拿 HEAD 冒充"这批是用哪版代码跑的"（D-EV-06）。
- 测试：`tests/test_evalhub_p0.py` 32 项（注册表七类漂移、na 与 fail 的分界、幂等重导入与陈旧检查项清理、CLI 参数与修订归属、四批复算回归——证据目录不在本机时 skip 而非算通过），全套 327 项绿（161.13s）。P0 花费 \$0。

P0 当时仍待批准的三处口径，用户随后逐条定了：报告产物继续留仓外 `outputs/<主题>_<日期>/`、脱敏由用户手工按中台给的检查规则做、P4 锚定集 24 道合成 + 6 道脱敏真实题（脱敏没到位前用 `pending_desensitized` 占位不缩分母）。命令与隐私边界见 docs/评测中台.md；决策见 DECISIONS D-EV-01…06。

---

# 评测中台 evalhub P1（2026-11-23，工具侧，不改产品行为，花费 \$0）

P1 要解决的是"四批证据各写一遍脚本"：预算、档位、会话隔离、失败分类、落库、续跑这些口径散在 `work/run_*.py` 里，改一处没有第二处会报错。收敛成一入口 `scripts.evalhub run` + `backend/evalhub/runner.py`，教学边界与依赖清单不变（只用 stdlib 与既有 FastAPI/SQLAlchemy/httpx/pytest，按 D-V1.5.0-11 不申请例外）。

- 计划先冻结、闸门后花钱 backend/evalhub/runner.py：`make_plan()` 按注册表顺序展开格子（用例 → 变体 → 轮次），`--variants/--cases/--rounds/--limit` 只收窄不改执行顺序，`--cases` 同时认用例 id 与整份用例文件名（`checkpoint`）；`gate()` 在任何一次 provider 请求之前拒绝——`variant_kind` 未登记、`arm` 批（要靠打过补丁的 Schema 重演，runner 不改产品代码）、环境前置与 settings 不符、表里没有正式批 completed 格的真实均值（估不出花费就不许花钱）、real 模式缺 `--budget`/`--approval`、高峰估计超预算。预算按**峰值**比较，`--dry-run` 同样把拒跑理由打到 stdout 与 stderr 并返回退出码 2，审批时看得见（D-EV-07）。
- 会话隔离写成硬断言：一格一个新临时账号（`evalhub-*`），发问前 `turns_before==0` 且 `step_index_before==0`、发问后恰好 1 轮，证据存 `eval_run_items.isolation` → D-V1.5.1-01a 的指针继承污染不可能再用 runner 复现（D-EV-08）。
- 档位与契约保真：`tier_params_faithful` 逐次比对 provider 用量事件的 `effort/thinking/max_tokens` 与注册表登记值（抄自 `fidelity_probe.json`，不从被检行反推），`contract_stable` 比对登记期望指纹；`llm_reasoning_effort` 在 `contract_stamp` 里，所以档位一变指纹就变——实测把 effort 置成 `off` 后复算出 `8096d5f9840ac4b3`，与旧 off 档批登记值逐字节相同，跨批复算可比。
- 失败与续跑：`infra_error` 不进分母且续跑重跑该格、`agent_error` 留在分母绝不自动重试、人为中断落 `cancelled` 且证据保留但不进指标（`report.usable` 排除）、续跑以**组**为单位并用"格子集合 + `cases_sha256`"双条件校验冻结协议（D-EV-09）。缺 token 的事件不算 0 花费：计入 `unknown_usage_events` 并按 `per_call_usd` 加追加估计。
- 预演（\$0）能证明的与不能证明的：`LLM_MODE=stub` 下 runner 走真实 API 端到端出真检查点卡并判分（复用后端 `/materials/{id}/check` 缓存，零额外模型调用），但 `contract_stable`/`tier_params_faithful`/`usage_reported` 只能记 na 并写明理由；预演证据落 `preflight_stub/` 不进正式批目录也不进历史均值；出现 `layer="provider"` 事件即 `SpendRisk` 整批停（模式与配置不符 = 可能正在花钱）（D-EV-10）。
- 本轮修的产品侧真缺陷只有一条，在跑批侧：`Harness.append_log` 读 `row["variant"]`，而行里存的是 `tier`/`architecture`/`arm`，逐格日志一写就 `KeyError` → 改走 `row_variant(row)`。另修 `protocol_version` 哈希口径（见 D-EV-10）。
- 测试：`tests/test_evalhub_p1.py` 24 项（dry-run 定价与来源、七条闸门逐个拒、格子收窄与错别字、协议版本冻结与漂移、新格与导入旧格同表同口径、stub 端到端 \$0 预演、provider 事件哨兵、中断批保留证据不进指标、infra 重跑而 completed 不重跑、序列格整组重跑、架构走请求体不走全局 settings、检查点判分不多打一次调用、缺用量不当 0 花费、CLI run/resume 参数与歧义引用）。`test_evalhub_p0.py` + `test_evalhub_p1.py` 56 项绿，全套 351 项绿（164.25s）。P1 花费 \$0。
- stub 客户端缺口（同一轮踩到）：`StubClient` 只服务多 Agent 路径，`AGENT:single` 落到默认分支就返回缺 `primary_domain` 的 JSON，产品侧直接 `ValueError("Agent回复格式校验失败")` → P1 测试自带固定应答的 single 分支（照 `tests/test_single_v135.py:13-27` 的既有做法），只证明跑批管线，不作为教学质量证据。

P1 验收里那条"跑一小批 6 轮（off 档）与重测结果一致"已 dry-run 并报数（6 格与旧 off 档批同一组用例同一顺序，谷估 \$0.011169 / 峰估 \$0.022339，旧批实测 \$0.011978 / \$0.023957），用户在批预算：给的 \$0.02 低于峰值估计，闸门拒跑，未发任何请求。命令与闸门清单见 docs/评测中台.md；决策见 DECISIONS D-EV-07…10。

2026-11-23 更新：这条待办**撤掉**，不再补预算——V1.6.0 把理解检查点换成"讲透 + 题末例题"之后，这批要复现的三项指标（`card_delivered`/`anchored`/`progress_delta`）在 v3 产品路径上只会被判 na，花真钱测一批注定没有测量对象的数是假信号；旧 off 档批的证据留在库里作历史对照即可（D-EV-22）。

---

# 评测中台 evalhub P2（2026-11-23，工具侧，不改产品行为，花费 \$0）

P2 把"每批一份一次性报告脚本"换成一套通用报告：`report.run_report()` 只读 `eval_runs/eval_run_items/eval_checks`，任何批（导入的旧批与 runner 新跑的批）走同一条代码路径，产品代码未改、依赖未加（stdlib + 既有 SQLAlchemy）。决策见 DECISIONS D-EV-11、D-EV-12，用法见 docs/评测中台.md 的「报告（P2）」。

- 两套分母各答各的问题：`measured()` 是产品分母（整轮失败格留在里面，只排 `infra_error` 与未跑格），`usable()` 是管线分母（只数 completed）。旧两份手写报告用的就是产品分母，P2 复算与之逐项对齐——off 档卡片送达 3/6、平均正文 241 字（失败格的 0 字正文计入），而不是 3/5 与 289 字（D-EV-11）。取消/失败的批两套都空：半截批不进指标，逐格证据照旧可查。
- 逐检查项三态率 + Wilson 95%：`na` 不进比率分母但单列可见，`passed+failed+na == cells` 逐条断言；分母为 0 时区间给 `None`，不拿 [0,1] 冒充无知。product 与 harness 两层各出一表、各给合计与区间，报告里没有"综合分"。
- 拒绝事件口径：`拒绝事件` 列不含 `checkpoint_dropped`（丢弃另列一栏，同一张卡不数两次），完整计数留在 JSON 的 `rejection_events`；checkpoint-smoke 旧批按 `category` 记名、其余三批按 `event` 记名，混用时加 `category:` 前缀标出来。
- 花费：合计从 token 复算，不把舍入到 6 位的逐格价相加（旧 off 档登记合计 0.011978 与逐格相加 0.011977 差在第六位）；缺完整用量上报的格计入 `unpriced_cells` 并写进"结论的边界"，不当 0 花费。
- baseline 差值 `report --run <id> --baseline <id>`：只允许同 suite（跨 suite `ReportRefused`、退出码 2），逐检查项并列本批/基线的分子分母与各自区间，全 na 项给 `delta_pp=None` 加理由；差值是描述量，正文不写"变好了/变坏了"。
- "结论的边界"固定段自动生成，甩不掉：样本量只支持方向性表述、判定全程序化、两层不合并、P4 裁判未校准前不出现、未登记产品修订时免责、费用是区间不是账单、合计从 token 复算；预演批与半截批各自再加一条。
- CLI：`report` 不带 `--run` 仍是 P0 的中台总览（既有回归不破）；带 `--run` 时 JSON 与 Markdown 两份都写，`--format md` 只决定 stdout 打哪种。
- 验证：`tests/test_evalhub_p2.py` 22 项——两套分母在真实批上确实不同、Wilson 已知值、na 不被抹掉、两层不相加、off/low/high 三档与合计的每个数逐项等于 `档位实测报告.md` 与 `锚定率重测报告.md`（tiers off 21 次往返 / \$0.01198 / 241 字 / 50.0% 送达 / 拒绝事件 11 + 丢弃 2；retest off 判得了 3、锚定 2 = 66.7%、答对而进度不动 4、空骨架且带卡 3）、拒绝事件相加等于事件总数、合计从 token 复算、跨 suite 拒、自比差值为 0、缺用量不当 0、预演与中断批的声明、Markdown 表格列数对齐、报告可 JSON 序列化、CLI 三种出口码。evalhub 三期 78 项绿，全套见 `outputs/evalhub_p2_2026-11-23/`。P2 花费 \$0（未发出任何一次真实 provider 请求）。

---

# 评测中台 evalhub P3（2026-11-23，工具侧，不改产品行为，花费 \$0）

P3 要解决的是"每次回归一个已确认的缺陷，都要再花一次钱重掷模型"：V1.5.1 首项（检查点没绑住刚讲那一步）已经用 \$0.02 级别的真金白银观测到一次，但它活在 `outputs/` 的 JSON 里，改一版代码没人能免费确认它还在不在。做法是把 2026-11-22 frontier-retest 那 18 格（6 题 × off/low/high × 1 轮）的应答与检索命中集重建成录音 `backend/evals/recordings/*.json`，用 case 键控的回放客户端顶掉 provider（`evalhub/recordings.py` + `run --replay`），产品侧编排、契约校验、检查点判分、进度推进全部真跑。依赖清单不变（stdlib + 既有 SQLAlchemy/FastAPI/pytest，按 D-V1.5.0-11 不申请例外），产品代码一行未改。决策见 DECISIONS D-EV-13…15，用法见 docs/评测中台.md 的「确定性回放（P3）」。

- 保真度分层写死（D-EV-13）：provider 原始字节从来没归档过（`app/agents/llm.py:116` 只留 usage 与哈希），所以被采纳的应答从 `learning_agent_calls.result` 重建——那是过完全部后端校验的模型输出，检查点 `answer/misreads` 从 `LearningMaterial.private_data` 逐字带回，`fidelity` 恒为 `stored_call_result`、`raw_bytes_archived=False`。被拒尝试的原文已丢，只能合成，且只有重跑校验得到的 `format_reason(exc)[:200]` 与归档 `detail` **逐字节相等**时才收进录音（语料里 7 条全部相等，不相等的构建期直接不收）；每个文件带 `provenance`（`built_at`/`builder`/`evidence`/`turn_id`/`stripped_keys`/`declared_gaps`/`unreproducible`），`unreproducible` 明写"被拒尝试的原文（只归档了拒绝理由）"，回归禁止这些声明被抹掉。
- 决定性有两条缝，只钉一条等于没钉（D-EV-14）：第一次端到端探针复现出来的不是产品缺陷，而是 `category="reference"` 的引用闸拒绝——归档应答引用 `r4-carp-missing`，当前 r 域命中集却是 `["builtin-missing","builtin-r-na"]`（教材库在 2026-11-22 之后长过），后端要求重写 → 那一槽只录了一次往返 → `ReplayExhausted` → 整格 `error`、0 张卡，而 `provider_calls` 仍是 0：证据漂移，不是产品退步。应答通道打在 `StubClient.chat/chat_json` 的**类**上（`runner.set_variant` 每格 `reset_llm_cache()`，钉实例第二格就失效），检索通道钉 `app.agents.single.retrieve` 供录音归档的 `retrievals`（按 `domain` 取一路并弹出，取不到 `ReplayRetrievalMissing`，绝不退回真检索）；反证留档 `drift_without_pinned_retrieval.json`（只解开检索这条缝，跑出 `error`/0 卡/1 条引用拒绝事件）。补丁只活在 `patch_offline()` 的 `restore()` 作用域内，槽位按提示词标记分派（提示词里没有槽位名），`single_prepare` 先判，因为 PREPARE 里也含"标识AGENT:single"。
- 语料先过体检再落盘：`scripts/evalhub_recordings.py`（只读、0 请求）写盘前逐个过 `recordings.problems()` + `cross_check()`——结构齐全、每槽恰好一条被采纳且是最后一条、合成件带拒绝块与 `parse_attempt` 序号、payload 过对应 Schema、检索块带 `domain`/`status`、`student_text` 与注册表逐字相等、variant/suite 都已登记。`evalhub recordings check` 对盘上语料重跑同一套：录音 18 条 / 往返 43 次（重建的被拒尝试 7 次），体检 0 条不通过。隐私口径同 P0：语料只装合成题面，构建与测试两头都扫邮箱/手机号形状内容（先掩掉 sha256/UUID 这类十六进制段再扫，否则 11 位纯数字必然误报）。
- 回放能证明与不能证明（D-EV-15）：`contract_stable`/`tier_params_faithful`/`usage_reported` 在回放批恒 na——`llm_mode` 本身在契约指纹里，回放也不产生 provider 事件，所以档位与花费类结论仍只能来自真实批。`llm_mode=real` 直接 `Refused`；plan 里任一格子缺录音整批 `Refused`，不静默掉回 stub 默认应答；`SpendRisk` 哨兵照旧守"回放批出现 layer=provider 就停"。逐格证据盖 `replay=<recording_id>` 与 `replay_gaps`，批次 `notes.replay=true`，`resume` 沿用批次冻结的回放方式。别扭处记录在案：P1 的花费闸门不区分回放，中台库里没有该 suite 正式批均值时 `run --replay` 会先被"估不出花费"挡下——这条不放宽，干净库走 pytest（直接构造 `Harness`）。
- 缺陷落点：`test_v1510_checkpoint_freeze_reproduces_offline` 一条断言复现 D-V1.5.1-01/01a——`r-missing-mean` 的 high 档卡考的是第 2 步（`step_in_steps=1`、`frontier_before=0`、`is_frontier=False`），判分 `passed` 之后 `step_index_after` 仍是 0，`checks.derive` 给 `anchored=False`、`progress_delta=False`，`provider_calls=0`、`tokens` 全空、metrics 里 0 条 provider 层事件。正向对照换 `r-granularity` 的 off 档（考的就是 frontier，指针 0→1、`anchored=True`），证明冻结不是回放管线的常量；`r-missing-mean` 的 off 档录音里归档骨架本就为空，断言卡照样发、`step_in_steps` 是 `None`、锚定记 na 且理由指向 `teaching_policy.py:125`。
- 整批复放（`outputs/evalhub_p3_2026-11-23/replay_all_18.json`）：18 格跑完（那条单测计时 8.47s），逐格与录音里的 `observed`（归档真实批的观测，不从被检行反推）比 status/骨架/发卡数/逐张卡的 8 项字段/材料种类/正文长度/拒绝事件，**18/18 全等**；合计 43 次往返、17 张卡、7 次拒绝事件、provider 层事件 0、`spend_usd_offpeak=spend_usd_peak=0.0`。
- 测试：`tests/test_evalhub_p3.py` 16 项（语料体检与总量锁死、隐私形状、声明不可复现项、被采纳 payload 过 Schema 且不带 `_` 私有键、客户端按序供数与耗尽/未知槽/`structured` 拒绝、**批次自装自拆回放通道**、缺陷复现、逐项一致、正向对照、空骨架 na、拒绝理由逐字复现、整批 \$0、real 模式拒、缺录音拒、CLI `recordings check` 退出码与文案）。P3 单模块 16 项绿 15.48s，全套 **389 项绿（176.59s）**，比 P2 基线 373 项多出的正是这 16 项；第一轮全套里 `test_golden_path.py::test_golden_path_reruns_are_deterministic` 在负载下 failed 一次（单跑 3.69s、整模块 19.09s 均通过），是 V1.4.0 起就记在案的既有波动而不是本轮回归，失败日志照例留着（`pytest_full_run1_golden_flake.txt`）。P3 花费 \$0，未发出任何一次真实 provider 请求。
- 本轮抓到并修掉的自伤：回放通道原本由测试模块的 autouse fixture 安装，`Harness` 只 `recordings.select()` 录音不装客户端 → pytest 全绿、CLI `run --replay` 却拿 `StubClient` 默认应答冒充回放（实测那格 `turn_not_completed`/`status=error`，行上仍盖 `replay=<id>`）。修法是把装/拆收进 `Harness.configure()/restore()`（`patch_offline()` 的 `restore()` 一并 `select(None)`），删掉那个 fixture，并留一条断言：不预先打补丁也要回放得起来、批次结束通道必须还原、`reply_chars` 与卡片 `step` 必须等于归档值。教训与 D-EV-03 同源——**能自证的补丁不许放在被检对象旁边**。

---

# V1.4.0 理解检查点、先讲后练闸与契约指纹（2026-11-22）

用户要求把改进压进一天：先让每个生成物能回答“当时按哪版契约生成”，再用后端硬约束保证“先讲后练”和“进度只由证据推进”，最后交付只考刚讲那一步的理解检查点。教学范围、三个专业、single 默认与 multi 候选、无代码执行/绘图/数据文件上传、§3/§17 依赖清单均不变；无新表、无迁移、无新增依赖。

- 契约指纹 backend/app/agents/contract_stamp.py：把 SYSTEM/RULES/MASTER/PREPARE/私有规则/ROLES/R 少样例正文、teaching_policy 与 sql_context/single/orchestrator 源码形态、Plan/TeachingReply/UnifiedReply Schema、影响输出的开关折叠成版本+16位哈希，组件文本仅进程内缓存。每轮记 application/contract_fp，每张新材料在 private_data.contract 存紧凑 {v,fp}；密钥、数据源与学生正文不进入指纹。改规则后旧材料与旧评测证据不被重判，离线用 diff() 归因到变化组件。
- 先讲后练闸 teaching_policy.narration_gap：交付 exercise 或 check 的回复必须含一句实际讲解。剔除代码后按句判定，提问句、“下面是/这道题/检查点”等材料公告、“你已理解了”等状态评价都不算讲解；命中按 contract 类拒绝要求完整重写（沿用最多总计3次）。回复说明“本轮暂停检查点”属合理表述，闸口不按措辞拦截。
- 步骤骨架与进度后移：Plan/prepare 新增 steps（新题按依赖顺序最多6步、每步≤20字动作短语、不含答案），同题追问沿用，澄清与超范围轮强制为空；骨架随问题保存在会话记忆 problems[].steps，不随模型每轮重述漂移。step_index 只由后端 grade_check 在“答对且锚定 frontier 那一步”时 +1，答对后面的步骤不能越过未完成的前一步，答错与跳过不动进度，保存轮次不再凭模型自述前进。
- 理解检查点：TeachingReply/UnifiedReply 新增可选 check（step 逐字取自本轮步骤、question 只考这一步一个理解点、2—4 个选项各配一句 misread，契约校验选项不重复不空白）。正确索引与误读说明只存 private_data，公开 content 为 question/choices/step/status/attempts；判定走 POST /api/learning/materials/{id}/check，用权属校验、项目行锁与后端缓存比对，零模型调用，答错逐次返回该选项的问题，跳过记为 dismissed 不算答错。check 不是练习：不布置新的写代码任务，请求练习、明确不生成材料或只需澄清时由后端剔除；两种编排共用同一套闸与契约。
- 前端：检查点卡片标明“刚讲的步骤 · X”与待作答/已跳过/这一步已确认，选项内代码用反引号渲染，已判定卡片不显示“这条正确”之类提示语，跳过不写成“下一步”；输入框上方在步骤数>1 时显示“步骤 n/N · 已确认 k 步”，进度取自后端返回的 step_index。类型定义补充 Problem 的 steps/step_index/checks。
- 观测与隐私：validation category 沿用 json/schema/reference/material/contract，检查点 step 非逐字、误读出现在公开讲解、先讲后练缺口均归 contract；新增 application 事件 contract_fp、check_graded。材料级判定记录写入既有会话记忆（problems[].checks 保留最近8条），跨用户访问仍按所有权掩蔽；重试复用已成功的判定与已揭示提示，不重发材料。

验收：全套262项通过（140.00秒，13条既有弃用提醒），含契约指纹组件覆盖与密钥排除、先讲后练闸的提问/公告/状态评价反例、检查点选项与误读校验、判定与进度推进/跳过/幂等、重试不重发已判定材料；前端 npx tsc --noEmit 通过。真实浏览器点击验证判定请求、跳过不计为答错且进度不变、frontier 答对后步骤前进。冒烟对照 outputs/ckpt_smoke_ab_2026-11-22（7道R+3道SQL，两臂只切换检查点通道，10题×2臂各1轮共20次真实 deepseek-flash 回答，契约指纹 5252f3047878c7b1）：开臂交付6张检查点卡，7次请求中命中6次，唯一未交付那轮 prepare 未给步骤骨架、模型按契约留空（扣掉无骨架轮次后6/6）；6张卡全部程序化判 passed 且零模型调用，4张锚 frontier 使 step_index 0→1、2张锚非 frontier 答对仍为0→0；关臂6道同题退化为 exercise 练习卡，通道无等价写法；3道负向对照两臂都不发卡，超范围题两臂各0次 provider 请求；两臂泄露/超篇幅/谎称运行代码0次、契约拒绝0次，开臂多1次 Schema 格式重试后成功；平均正文323.6 vs 367.2字符，平均耗时11.99 vs 11.48秒，估算费用合计0.0260—0.0519 USD。样本仅20轮，只支持方向性差异；步骤骨架逐轮0—6步采样波动是触发率的主要噪声源。此前一次全量出现 test_golden_path 旧SQL执行重跑确定性用例在负载下偶发 failed，单跑与重跑均通过，属既有波动而非本轮回归。维护说明见 docs/教学回答契约与JSON可靠性.md，评测复现见该 outputs 目录报告。

---

# R 按题检索少样例实验（2026-11-18）

单 Agent 选择 R 模块后，可以按原题措辞检索最多两条经本机 R 校验的短示范。示范涵盖零行表、空组、无记录和全缺失、尾随窗口，放在固定系统提示与 JSON Schema 之后。以当前题目输出要求为准。示范单独编号，仅记录编号用于评测，引用仍以教材检索结果为准。原题提示、练习反馈、公式说明、澄清及其他专业沿用各自流程。

用 `TEACHING_R_FEW_SHOT_ENABLED=true` 在服务重启时开启。默认关闭，默认教学架构仍是 `single`。本地 A/B 用相同模型、教材和题目测 84 次作答，其中 R 新题两组均为 16/18。独立评测脚本使用 R 与 DuckDB 对公开回答做本地验算。应用中的能力仍是教学代码生成与解释。

# V1.3.7 单 Agent 默认和教学续问修复（2026-11-18）

- 新轮次默认采用单 Agent 的准备与教学两步，按题加载 SQL、R、应用统计模块。可用 `AGENT_ARCHITECTURE=multi` 或请求中的 `architecture=multi` 复现原多 Agent 路径。既有轮次仍按提交时固定的架构重试。
- 对明确的数据库和版本，后端从本轮文字提取并按题保存。同题续问继承版本，新题独立记录。教学与汇总收到可信版本约束。MySQL 5.7 代码块的常见窗口函数和 CTE 写法走已有的有界校验重写。
- 完整编程题可给足必要代码，说明文字仍保留句数限制。两种模式共用的专业规则要求核对窗口粒度、连接空匹配与金额全缺失、R 零行结果及无有效数据组。应用仍只作教学解释，SQL 和 R 代码在独立评测中验算。
- 识别“先给一点方向”等简明求提示表达，已定位原练习时直接推进下一条存储提示。沿用原题归属校验、发送幂等、答案私有与并发约束。

# V1.3.6 教学边界、篇幅与JSON修复（2026-11-18）

用户要求修复双架构实测中的过度展开、超范围与JSON失败，再用原集复测。保留multi默认与single候选，继续遵守§3/§17，无新增依赖或教学外能力。

- 两种架构共用教学范围与本轮回答契约；明确高级方法推导/实现由后端简短拒绝，其他范围判断由Plan.scope补充，拒绝不进入专业教学或汇总，不改旧摘要/已知条件。
- 只解释公式、简短/指定句数通过实际校验与有针对性的完整重写约束，不能截断代码。明确不要材料时由后端去除附加材料；Plan.summary与公开小结严格区分。
- 当前DeepSeek原生JSON模式已真实验证，替代早期教学仅靠提示词的方式；仍做单对象、字段、引用与私有材料检查，JSON/Schema/引用/私有材料最多修正一次，公开回答契约失败可再增加一次有界重写；最终失败保留error。动态引用ID不进入固定前缀。
- 两架构澄清轮均跳过无意义检索，避免误加教材未覆盖提示。既有所有权、原题缓存、题图、失败恢复、旧执行关闭及知识库不变。
- 原12场景19轮与6类预期不改，按同样两轮76轮复测；探索记录与正式记录分开，成本/耗时记录全部实际调用及修正，不将短路拒绝冒充模型加速。

验收：全套210项通过；原集两架构各38/38完成，最终JSON失败0（multi5次/single4次中间JSON拒绝均恢复）。4次公式追问收紧、4次高级推导短路拒绝；仍保留single一条SQL并列排名知识错误，不计为本次成功。平均耗时multi7.597秒/single6.186秒，估算USD费用0.033851—0.067702/0.028520—0.057041；零调用拒绝与缓存另列，不将总均值当纯架构加速。维护说明见docs/教学回答契约与JSON可靠性.md；原文与逐条复核另附报告。

---

# V1.3.5 单Agent专业模块候选与双架构评测（2026-11-18）

用户批准保留现有多Agent，新增单Agent+SQL/R/应用统计模块并用历史badcase比较。V1.3.5 交付时默认为 multi；本节允许在既有单一主对话内选择后端编排实现，其他教学范围及§3/§17不变。

- 新增single两步LangGraph：同一老师理解/选模块，再加载所选专业规则和教材直接授课；无独立子Agent、无汇总调用。通常2次模型调用，明确区分Agent身份与请求数。
- 共用原有计划定位、材料权限、已知/待确认条件、摘要/问题索引、题图、提示/答案缓存、引用与私有解法校验。单Agent结果保留专业归属，不将学生内容放入公共教材缓存。
- AGENT_ARCHITECTURE 自 V1.3.7 起默认 single，V1.3.5 初始默认 multi；后台请求可显式architecture。提交时在既有调用表固定轮次策略，成功步骤复用、失败继续；切换默认不改变已提交轮次。无新表或新依赖。
- 保留多Agent提示词和教材，提取共用定位/上下文函数。单Agent专业模块复用同一专业规则，按需加载；澄清跳过教材检索。
- 冻结历史12场景19轮、6类badcase，真实DeepSeek两轮配对对照，分开记录教学效果、实际token/请求、耗时和高峰/低谷单价估算；不把API完成率当正确率，不自动切换默认。
- 前端仅兼容“教学老师”的中文调用摘要；无架构选择器、无主题入口，无新增执行/绘图/数据文件上传或联网能力。

验收：182项回归及前端生产构建通过；真实76轮各37/38完成。单Agent估算费用低29.3%、平均耗时低27.3%，但中位耗时高15.9%，仍有范围/篇幅/JSON问题，保留multi默认。维护与评测复现见docs/单多Agent对照维护.md；原文与逐条复核另附实测报告。

---

# V1.3.4 分层缓存与原题复用（2026-11-17）

用户批准实施缓存建议，保持现有教学范围和§3/§17依赖。当前新增provider/application/node三层指标，专业提示固定规则和schema前置，动态任务与资料后置。主Agent与个性化回复不做跨轮缓存。

- RealClient保存实际供应商用量与耗时；缺失缓存字段记unknown，格式重试单独标识。指标仅写已有storage下JSONL，不持久化敏感正文，无公开统计接口。
- LangGraph CachePolicy仅缓存公共教材分词预处理，实时active查询与检索排序仍执行；输入包含完整正文、版本、关键词，TTL300秒、最多32个键。资料变化立即改变键，无学生上下文或私有练习输出复用。
- 自然语言提示/完整答案的保守快捷入口复用原题，保留否定和所有权检查；未选定材料的旧题指代交主Agent定位，复杂请求不强行归类。原题反馈与明确“不出题”请求不能新建练习。
- 现有成功节点恢复复用保留，另外记录application指标。前端结构、数据库结构和依赖不变；后台脚本汇总缓存token加权比例和未知字段覆盖，区别于应用/节点命中。

验收：全套171项通过；真实对话两次自然提示均复用原题且推进进度，无模型调用或新练习。8次小样本前缀探针输入缓存占比18.33%→45.26%，不作为生产命中率或延迟承诺。

维护与验证说明见docs/缓存与用量观测.md。

---

# V1.3.3 R与应用统计教材接入（2026-11-14）

用户要求按SQL教材同样方式补充R和应用统计资料，不扩展现有Agent边界。本节覆盖历史“R和应用统计教材后补”条款；主对话、三个专业Agent、§3/§17和现有教学范围不变。

- R新增16条：13条The Carpentries《R for Reproducible Scientific Analysis》公开课程中文选编，固定源码修订83d7f60d5205228a20edeaada0d9c6c128265a70；3条自编公式、拟合对象缺失处理和因子编码补充。适用R4.x基础及dplyr1.x常用写法，不升级R或安装包。
- 应用统计新增16条：15条依据OpenIntro Statistics第4版的中文选编，固定源码修订fee25091fb24e89c36296fd67c48c1fcf7a93b6e；1条自编清理思路。覆盖单位/变量、设计与抽样、描述、CI/p值、配对、基础回归、诊断与解释边界。不引入高级建模或自动分析。
- R改编/自编正文采用CC BY4.0，保留The Carpentries署名、作者和原许可（示例代码另有MIT）。统计改编沿用原作CC BY-SA3.0，自编清理笔记CC BY4.0；改编名为DataPilot统计学习导读，注明原书作者、版权及原作名称，不暗示原作者背书。没有使用原图、封面、商标、章末答案或教师专用资源。
- 每条包含固定原文与许可链接、版本及中文改编/自编说明；source_manifest记录章节定位、固定修订和上游文本SHA256（UTF-8/LF归一化）。所有正文少于1000字符，公开引用摘要可完整保留来源和知识点。
- 复用现有knowledge_chunks及lexical检索，R和statistics分别强制专业隔离；当前话语优先、辅助上下文、最多3条、引用ID校验、跨专业汇总和历史快照保持。资料里的示例对象与数值仍不能当作用户事实。
- 分别执行python -m app.services.knowledge knowledge/r_foundations/chunks.json和knowledge/statistics_foundations/chunks.json显式发布，每包完整覆盖自己的两个source_id。既有SQL资料不变；全部发布后62条active=14内置+16SQL+16R+16统计。新部署按各README导入，启动仍只自动种入14条内置笔记。
- 不修改Agent编排、前端结构或依赖。没有增加Agent、R/SQL执行、绘图、文件上传、联网搜集或自动处理学生数据；安装、文件操作、绘图、自动报告和复杂方法的教材流程不纳入本包。
- 新增25项回归覆盖中文召回、来源/授权/版本、发布幂等与既有来源保护、三专业隔离、跨域引用与练习私有内容。最终全套152项通过；真实DeepSeek七场景完成且引用相关资料，另增单层/多层分组默认规则独立复验；demo确认两类教材来源及授权展示。页面复验发现默认分组讲解偏差后补强R汇总片段，定向36项回归通过。

资料、校订及部署说明见backend/knowledge/r_foundations/README.md和backend/knowledge/statistics_foundations/README.md。

---

# V1.3.2 MySQL 教材接入（2026-11-14）

用户确认 SQL 教学以 MySQL 8.0/8.4 为主。本节覆盖此前“方言未指定不假定”和“教材以后补”的 SQL 部分；主Agent、SQL/R/应用统计子Agent与学习工具边界继续保持，§3/§17无新增依赖。

- 新增后台审核的16条SQL片段：11条Wikibooks《MySQL》Queries中文改编导读，固定原文oldid=3678607；5条DataPilot自编MySQL8.x补充笔记。覆盖SELECT/WHERE/GROUP BY/HAVING/ORDER BY/LIMIT/DISTINCT/UNION/连接/子查询，以及严格分组、NULL计数、除法、CTE和窗口函数。
- 开放教材改编保留作者历史、固定原文、CC BY-SA 4.0授权、中文改编与版本校订声明，完整授权随资料包保存；Oracle手册仅用作事实核对和阅读链接，不镜像或翻译入库。教材旧版不当写法已选择性剔除或校订。
- 默认SQL提示采用MySQL8.0/8.4；学生明确指定其他方言/版本时尊重其选择，并说明知识片段的适用限制。应用自身的PostgreSQL存储不迁移。
- 沿用既有lexical检索与knowledge_chunks，仅domains=[sql]，不进入R/统计检索。当前原话得分优先、调度任务/当前主题作为0.25权重补充，防长任务挤掉当前问题资料；短追问仍能用上下文召回。最多3条、active过滤、引用ID校验与历史快照规则保持。
- 通过既有python -m app.services.knowledge knowledge/mysql8/chunks.json显式发布。当前库已发布，连同14条内置笔记共30条active；启动自动种入的仍只有内置资料，新部署按资料包README执行一次发布。重复发布幂等，同来源旧片段软失效。
- 页面参考资料文案改为通用来源说明，展示教材/自编笔记各自名称、版本、原文与授权链接。只有真正使用的来源才随回复显示，不能把命中数当作引用数。
- 回归新增13项覆盖中文召回、授权/版本、幂等、专业隔离、公开引用和长任务干扰/短追问。另用真实DeepSeek做分页、WHERE/HAVING、1055严格分组、/与DIV、窗口练习五场景验收；它们证明该样本中的接入与引用链路，不保证所有模型结论正确。未增加执行、绘图、学生教材/数据文件上传、联网Agent或新的Agent。

验收：最终全套127测试通过，前端生产构建（含类型检查）通过，真实DeepSeek五场景完成且引用对应资料；浏览器确认教材来源、版本及授权可展开。

来源、校订明细和发布说明见backend/knowledge/mysql8/README.md。

---

# V1.3.1 主Agent上下文少样本路由（2026-11-12）

- 路由通过当前话语、近期对话、学习摘要、问题索引与显式关联练习判断，不要求学生使用“换题/继续”等口令。
- 新增10条（上下文、学生话语、期望关系）少样本示范，由主Agent系统提示固定加载，覆盖隐式新题、同题追问、同题跨专业、目标变化、原题作答、回到旧题与模糊指代。样本独立于专业教材RAG，不加入公共教材片段，不训练或微调模型。
- 同题从统计方法转到R实现可以更换子Agent而不创建新问题；换说法/请求小例子通常继续原题。独立的数据对象和任务明确出现时即使没有换题词也可新建内部问题段。新段不继承旧练习和变量。
- 新增可选needs_clarification布尔字段。确实无法定位指代或关系时，保留当前问题和已确认事实，派一个子Agent仅问一项必要澄清，不生成额外材料；单位/样本量未知本身不等于主题不明。
- 显式原题作答仍交回出题专业老师。既有提示/答案缓存、来源引用、权限与执行关闭边界不变。
- 结构契约以自动回归验证；语义判断使用真实DeepSeek评测，关键词Stub不作为语义能力证据。小样本评测及边界歧义不等于总体准确率保证。

维护说明见docs/主Agent_语义路由维护.md。

---

# V1.3 基础RAG生效补充（2026-11-12）

用户确认先为SQL、R、应用统计接入RAG，教材以后补。本节覆盖下文“本期不接入RAG”的历史条款，其他教学边界保持。

- 三个专业子Agent共用PostgreSQL knowledge_chunks和检索服务；每次按专业与active状态强制过滤，最多3条。先发布14条内置教学笔记和例题，来源明确为DataPilot内置资料，无教材假页码。
- 当前采用本地文本检索（lexical：关键词/标识符/中文二元词相关性），不是embedding向量检索；无embedding配置、pgvector或新依赖。语义召回和大规模索引后续再评估。
- 专业节点在实际生成前检索，将片段作为参考数据，不能改变系统教学职责；引用ID必须属于本次检索结果，跨专业汇总只能引用子节点实际引用的来源。无匹配时明确按一般知识讲解；有片段但未标注引用时界面也区分说明。
- 引用及检索片段快照存入既有LearningAgentCall成功结果；失败重试不重复执行已成功专业节点或改用新版来源。公开接口只返回经校验的引用元数据和最多1000字摘要、领域/方法/命中状态，不返回原始调用结果或私有练习解法。
- 新增source_ids为可选输出字段；单一主对话内增加可展开参考资料，显示资料名、章节、版本和当时摘要。
- 后台python -m app.services.knowledge导入审核后的公共JSON片段，同来源完整版本发布时旧片段软失效，事务提交；内置来源保留，防跨来源ID覆盖。学生端不增加教材或数据文件上传。
- 只新增knowledge_chunks表，create_all启动幂等建表并种入内置资料，已有库可先执行python -m app.db.migrate_v13。RAG_ENABLED默认true，可关闭；§17无新增依赖。
- 对话记忆、学生图片、私有练习答案不进入公共知识库。主Agent与三个专业Agent、图文学习、提示答案缓存、旧存档只读、执行/绘图/数据上传关闭等边界保持。

维护说明见backend/knowledge/README.md。

---

# DataPilot V1.2 主从教学 Agent——当前生效规格

## V1.2.1 教学体验改善（2026-11-12）

在 V1.2 单一主对话及 SQL/R/应用统计边界内改进：跨领域汇总携带原问题、动作和已知/待确认事实，按用户要求控制篇幅，通常正文600字内（提示词指导，非硬截断），最多追问1—2项必要条件；专业子节点的内置例题按领域过滤，缺失清理示例可由R和统计共享，无匹配时不强塞例题；选中练习后明确文字请求提示/完整答案，即使前端使用feedback动作，也读取原题缓存并保持幂等；提示耗尽说明下一步，不重复上一提示或自动公开答案。仍采用既有主从Agent、图片输入、私有解法和教学API边界，不新增依赖或功能模块。

## V1.2 单一主对话生效规格（2026-11-11）

用户确认“按照方案修改”。本节优先于下方 V1.1/V1.0 的主题导航、教学编排、页面与接口条款；§3 技术栈和 §17 依赖清单继续有效，本次未新增依赖。

- 每账号唯一、持续保存的主对话，登录直接进入。没有学习主题创建、选择、重命名或新聊天列表。
- 一个主 Agent 维护上下文与调度，三个专业子 Agent：SQL、R、应用统计。各有独立提示词与实际 LLM 调用、LangGraph 节点；练习、例题和反馈由对应专业节点生成，没有独立练习 Agent。
- 主 Agent 通常选一个专业节点；跨领域最多按依赖顺序调用两个，如应用统计→R。单节点结果直接呈现，多节点由主 Agent 再调用模型衔接公开讲解。
- 独立 learning_conversations 表以 user_id 唯一约束与用户行锁实现幂等创建。每个对话固定关联一个隐藏的内部 project（learning_internal），仅复用既有附件/轮次/材料所有权，不按题目创建项目，不合并或删除旧主题。
- 新增 learning_agent_calls，按 turn_id/slot 唯一保存调用任务、状态、耗时、重试次数与结果。成功节点结果可重用，失败只重跑未完成节点；未完成轮次不标记成功、不重复入库材料。公开 API 仅返回调用摘要，私有练习解法及原始调用结果不公开；不保存模型隐藏思维链。
- 会话记忆包括最多12个近期轮次、6000字内累积摘要、内部问题分段及已知/待确认事实、当前练习与作答记录。发给主 Agent 的分段上下文至多最近20段加当前/显式关联段，完整历史仍在库中。专业节点可恢复指定练习的最近3次作答、关联旧题图；每次最多3张相关图片。
- 材料仍为 example/exercise/study_card/summary，随对应回复内嵌并可折叠，没有右侧材料面板和手机聊天/材料切换。练习以私有元数据关联 creator_agent/problem_id；所有学生尝试以 material_id 关联原题，显式作答交回出题专业节点。新练习成为当前练习，换题清除旧题默认绑定；点击旧题提示会重新定位到该题。
- 初始材料不得返回未揭示提示/答案。私有 answer 必须是完整解法，拒绝“暂不公开/待提交”等占位答案；拒绝完整私有解法/长提示出现在新题公开区，结构化校验失败可修正一次。提示/答案按钮及简单明确的文本请求读取缓存，不发起模型调用。主动要求完整解答时允许给出。
- 七字段思路卡保持可编辑；图片输入保持选择、粘贴、拖放、预览、最多3张与单张10MB、JPEG/PNG/WebP。历史图片仍通过鉴权读取。
- TEACHING_MODE=true 时关闭旧项目 POST/PATCH/DELETE、按项目教学发送/上传与历史材料写操作；旧 SQL/R 执行、绘图、数据文件上传仍关闭。TEACHING_MODE=false 保留 V1.0/V1.1 兼容回归入口。
- V1.0 分析记录和 V1.1 学习主题保留，从“历史存档”只读查看；旧 /projects/[id] 页面显示只读存档，含旧图文、材料及过期报告标记。旧记录不混入主对话上下文。
- 新入口：POST /api/learning/conversation 幂等创建；GET 同路径取历史（limit 1..60，before 为当前用户轮次游标）；POST .../turns；POST .../images；GET /api/learning/archives 与 /archives/{pid}。保留鉴权图片读/未发图删除、当前对话轮次 retry、材料 hint/answer/PATCH 接口。
- 数据迁移仅新增两张表，旧表结构和旧数据不改动。启动执行 create_all 及 app.db.migrate_v12 幂等增量建表；已有库可单独运行 python -m app.db.migrate_v12。并发唯一创建和迁移重复执行纳入回归。
- 单进程后台线程 + 轮询部署，重启中断轮次标记可重试。没有引入队列、额外代理框架、RAG、向量库或执行服务。

验收明细见 [V1.2 实施与验收](DataPilot_V1.2_实施与验收.md)。

---

# V1.1 历史教学规格

## V1.1 教学助手规格（与 V1.2 冲突处以 V1.2 为准）

用户于 2026-11-11 确认转向教学助手。本节取代下方 V1.0 的产品范围、执行链、上传、页面、接口和验收要求；旧章节仅作为历史实现档案。技术栈与依赖清单继续有效，不新增大型依赖。

- 对象：具备基础统计知识、正在学习 SQL/R 的本科生。范围：SQL 基础、R 数据处理、基础统计与回归。
- 两条路径：代码概念/调试/分层教学/变式练习；分析问题拆解/清理/变量/方法/诊断/解释边界。
- 用户主动要求完整答案时允许提供；否则按思路、局部步骤逐级提示。练习答案与未揭示提示在后端独立保存，初始响应不得泄露。
- 文字及最多 3 张 JPEG/PNG/WebP 图片输入，单张上限 10MB。支持题目、报错、字段和已有结果截图。关键内容模糊时先澄清，不虚构数字或数据结论。
- 本期无教材导入和 RAG。内置经过检查的小例题，模型生成变式须标注来源。
- 使用现有 projects 作为学习主题，新增 learning_turns、learning_materials、learning_images，历史 messages/runs/executions/artifacts 不迁移或删除。
- 教学部署 TEACHING_MODE 默认 true，不挂载旧数据上传/SQL/R/执行编排路由；教学图没有执行节点，启动不导入旧执行器。旧代码仅在显式兼容模式加载，用于历史回归。
- 新 API：GET/POST /api/learning/projects/{pid}/turns；POST .../images；GET/DELETE /api/learning/images/{id}；POST /api/learning/turns/{id}/retry；POST /api/learning/materials/{id}/hint 或 /answer；PATCH /api/learning/materials/{id}；PATCH /api/projects/{pid} 重命名。
- turn 状态 processing/completed/error；一个主题最多一个 processing turn；请求 client_id 幂等。完整上下文和图片按最近对话传入 DeepSeek 多模态；生成后台执行、轮询状态。启动中断的 turn 标 error，允许重试。
- 学习材料包括 example/exercise/study_card/summary；exercise 的 private_data 存参考答案和提示，公开 content 只含题目与已揭示内容。思路卡字段 question/unit/variables/cleaning/methods/checks/limits，可编辑。
- 图片以受权限控制的数据库附件存储，检查实际图片头/尺寸/容器长度及大小；原图只经鉴权接口读取，项目删除时数据库级联清除。附件一次发送后不可解绑，未发送附件可删除。
- 页面：主题导航、教学对话（图文预览/粘贴/拖拽）、学习材料；无数据上传、执行审批、编辑运行或绘图按钮。兼容手机。
- 验收：文本与真实图片教学、多轮追问、分层提示、无答案泄漏、变式题与反馈、可编辑思路卡、错误重试、并发/幂等/跨用户权限、旧执行入口关闭、生产构建。

---

# V1.0 历史规格（以下与 V1.1 冲突的条款不再生效）

# DataPilot V1.0 开发文档 —— MVP「分析闭环」技术规格

- **产品**：DataPilot —— 面向大学生的 AI 数据分析学习与实践 Agent
- **本文档范围**：V1.0 MVP，聚焦 Analyze 分析闭环（上传数据 → 计划确认 → SQL → R → 验证 → 报告，含代码编辑/版本/依赖失效）
- **来源**：由《DataPilot_V1.0_产品需求文档_最终修订版》转化；范围与技术选型已由产品负责人确认
- **文档读者**：AI 编程智能体（coding agent）与人类工程师
- **版本**：1.0（2026-11-10）

---

## 1. 如何使用本文档（执行开发的 AI 必读）

1. **本文档是唯一事实来源（Single Source of Truth）**。与 PRD 原文冲突时，以本文档为准；本文档内部冲突时，以 §16 偏差表为准。
2. **按 §13 里程碑 M0 → M5 顺序实现**。每个里程碑的「完成标准」必须全部满足（代码可运行、测试通过）才能进入下一个里程碑。
3. 本文中的**字段名、API 路径、目录结构、规则编号（R1–R7）为强约束**，不得重命名（前端展示文案除外）。
4. 文中的示例 JSON 是**接口契约**：LangGraph 节点输出、API 响应、R 脚本产物必须遵循其结构与字段名。
5. 用户可见文案一律为**简体中文**；代码标识符（变量、函数、表、目录）一律为英文。
6. 遇到本文档未覆盖的细节：选择**最简单且不与本文档冲突**的方案，并把决策追加到 `docs/DECISIONS.md`（一行一条：问题 → 决策 → 理由）。
7. 不要引入本文档依赖清单之外的框架和大型库（§17）。

---

## 2. 产品与 MVP 范围

### 2.1 一句话定位

用户上传自己的数据、用自然语言提出分析问题；系统自动规划分析方案，**重要分析计划必须经用户确认**后才执行；用 SQL 做数据整理、用 R 做统计计算与可视化，代码全程可查看、可编辑、可重跑；所有结果与报告可追溯到具体代码版本与执行记录。

### 2.2 MVP 目标（Golden Path，全程必须打通）

> 用户上传销售数据 → 提问「分析不同地区的销售表现，并检验不同地区的平均销售额是否存在显著差异」→ 系统生成分析计划卡片 → 用户确认 → SQL 按地区×客户聚合 → R 做单因素方差分析（含正态性/方差齐性诊断）+ 箱线图 → Evaluator 验证 → 生成 Markdown 报告 → 用户修改 SQL 并重跑 → 下游 R 结果与报告标记「已过期」→ 重跑 R → 新报告生成。

### 2.3 范围内 / 范围外

**范围内（MVP 必做）**

| 能力 | 说明 |
|---|---|
| 用户系统 | 注册、登录（JWT）、按用户隔离全部数据（AC-34） |
| 项目 | 项目 CRUD，每个项目一个独立分析空间 |
| 数据上传与画像 | CSV / XLSX 上传；字段、类型、缺失、重复、异常摘要（AC-23/24/25） |
| 任务对话 | 项目内聊天，自然语言发起分析任务或知识提问 |
| 意图与工具路由 | 自动选择 SQL / Statistics / R，保留选择理由（AC-01~06） |
| 分析计划 | 结构化计划卡片；确认 / 修改 / 追问 / 取消 / 关键信息澄清（AC-07~12） |
| 代码与执行 | SQL（DuckDB 只读）、R（受限子进程）执行；错误定位（AC-13~18、22、28、31~35） |
| 版本与依赖失效 | 代码版本链、产物依赖图、下游过期标记（AC-19/20/21） |
| 验证与报告 | Evaluator 检查 + Markdown/HTML 报告（AC-26/27/29/30） |

**范围外（MVP 不做，但架构不排斥）**

- Learn / Practice / Growth 三大模块（知识课程、练习题、错题本、学习画像）——仅预留路由与数据库扩展空间
- RAG 知识库（pgvector）——知识问答走 LLM 直答
- 面向用户的 Python 学习或执行（PRD 明确排除）
- 工具手动切换 UI 开关（自然语言说「只用 R」即可生效，AC-06 仍满足）
- Quarto 排版导出（用 Markdown + 自包含 HTML 替代）
- SSE/WebSocket（用轮询替代）、多人协作、企业数据源接入、Docker 容器沙箱（设计见 §12 升级路径）

### 2.4 术语表（PRD 概念 → 本系统实体）

| PRD 术语 | 本系统实体 |
|---|---|
| 分析计划 | `analysis_plans` 表，版本化 |
| 计划卡片 | 计划 `content` JSON（结构见附录 A） |
| 代码版本 | `code_versions` 表（SQL/R 各自独立递增） |
| SQL 数据产物 / R 分析结果 / 报告 | `artifacts` 表（kind = `sql_product` / `r_result` / `report`） |
| 执行记录 | `executions` 表 |
| 依赖失效 | `artifact_edges` 表 + §6 规则引擎 |
| 产物交接 | SQL 产物以 Parquet 文件传递给 R（称为「交接产物」） |
| Orchestrator 等 5 类 Agent | LangGraph 图中的节点（§8），不是独立服务 |

---

## 3. 技术栈（已确认，不得更换）

| 层 | 选型 |
|---|---|
| 后端框架 | Python 3.12 + FastAPI + Pydantic v2 |
| 编排 | LangGraph（`langgraph` + `langgraph-checkpoint-postgres`），LLM 通过 `langchain-openai` 的 `ChatOpenAI(base_url, api_key, model)` 接入 **OpenAI 兼容接口** |
| 业务数据库 | PostgreSQL 16（SQLAlchemy 2.0 ORM；建表用 `create_all` + 幂等 seed 脚本，不引入 Alembic） |
| SQL 执行 | DuckDB（内存连接，注册 Arrow 只读视图；`enable_external_access=false`） |
| R 执行 | 本机 `Rscript` 子进程（受限工作目录 + 超时 + 进程树终止），R ≥ 4.3，包：tidyverse、arrow、car、jsonlite、broom |
| 产物存储 | 本地文件系统（Parquet / PNG / MD）+ PostgreSQL 元数据 |
| 前端 | Next.js 14+（App Router，TypeScript）+ Tailwind CSS + shadcn/ui + TanStack Query + TanStack Table |
| 代码编辑器 | CodeMirror 6（`@uiw/react-codemirror`；SQL 用 `@codemirror/lang-sql`；R 用 `@codemirror/legacy-modes` 的 r mode） |
| 报告渲染 | `react-markdown`（前端）；导出 `.md` 与自包含 `.html`（图表 base64 内嵌） |
| 实时性 | HTTP 轮询（run 状态 2s、执行状态 1.5s） |
| 测试 | pytest + httpx（后端，LLM 用 stub 模式保证确定性）；前端不强制端到端测试 |

---

## 4. 系统架构

### 4.1 组件图

```
┌─────────────────────────── 前端 Next.js (localhost:3000) ───────────────────────────┐
│  登录/注册 │ 项目列表 │ Analyze 工作台（数据区/对话区/计划卡/代码区/结果区）          │
└───────────────────────────────────────│ REST + JWT ───────────────────────────────┘
                                        ▼
┌─────────────────────────── 后端 FastAPI (localhost:8000) ──────────────────────────┐
│  API 层：auth / projects / datasets / messages / runs / plans / code / executions   │
│          / artifacts / reports                                                       │
│  ────────────────────────────────────────────────────────────────────────────────  │
│  编排层：LangGraph 图（意图路由→统计方法→计划生成→[中断:确认]→代码生成→执行→验证→报告）│
│  │   LLM 访问：ChatOpenAI(base_url, api_key, model)   stub 模式用于测试              │
│  ────────────────────────────────────────────────────────────────────────────────  │
│  服务层（确定性，可脱离 LLM 单测）：                                                  │
│   DatasetProfiler │ SqlExecutor(DuckDB) │ RExecutor(Rscript) │ InvalidationEngine    │
│   ArtifactManager │ DependencyGraph     │ ReportGenerator(jinja2) │ AuthService      │
└───────│──────────────────────────────────────│──────────────────────────────────────┘
        ▼                                        ▼
 PostgreSQL 16                          storage/ 本地文件
 (业务数据·权威状态)                    (数据集·产物·报告·执行日志)
```

### 4.2 目录结构（强约束）

```
datapilot/
├── backend/
│   ├── app/
│   │   ├── main.py                 # FastAPI 入口、CORS、路由注册
│   │   ├── config.py               # pydantic-settings，读取 .env
│   │   ├── db/
│   │   │   ├── base.py             # engine、SessionLocal、Base、get_db 依赖
│   │   │   ├── models.py           # 全部 ORM 模型（§5.1）
│   │   │   └── seed.py             # 建表 + 演示项目/演示数据集（幂等）
│   │   ├── api/                    # 按资源分文件：auth.py projects.py datasets.py
│   │   │                           # messages.py runs.py plans.py code.py
│   │   │                           # executions.py artifacts.py reports.py
│   │   ├── schemas/                # Pydantic 请求/响应模型（与附录契约一致）
│   │   ├── agents/
│   │   │   ├── llm.py              # LLMClient 协议 + RealClient + StubClient
│   │   │   ├── graph.py            # LangGraph 图定义（build_graph）
│   │   │   ├── state.py            # AnalysisState TypedDict（§8.2）
│   │   │   ├── nodes/              # intent.py stat_method.py plan.py codegen.py
│   │   │   │                       # evaluate.py qa.py
│   │   │   └── prompts/            # 各节点提示词（.md 或 .py 常量）
│   │   ├── services/
│   │   │   ├── profiler.py         # DatasetProfiler
│   │   │   ├── sql_executor.py     # DuckDB 执行
│   │   │   ├── r_executor.py       # Rscript 执行 + harness 契约
│   │   │   ├── artifacts.py        # ArtifactManager（创建/查询/内容哈希）
│   │   │   ├── invalidation.py     # InvalidationEngine（规则 R1–R7）
│   │   │   └── report.py           # ReportGenerator（jinja2 模板）
│   │   └── core/
│   │       ├── security.py         # JWT、密码哈希、ownership 校验依赖
│   │       ├── errors.py           # 错误码与统一错误响应
│   │       └── storage.py          # storage/ 路径约定与文件读写
│   ├── templates/report.md.j2      # 报告模板
│   ├── r/harness.R                 # R 执行包装器（错误捕获、行号、契约检查）
│   ├── tests/                      # §15 测试规范；fixtures/llm/ 为 stub 应答
│   ├── seed_data/sales_data.csv    # 演示数据（可由 scripts/make_seed.py 生成）
│   ├── requirements.txt
│   └── .env.example
├── frontend/
│   ├── src/
│   │   ├── app/                    # (auth)/login (auth)/register page.tsx
│   │   │   │                       # page.tsx（项目列表）projects/[id]/page.tsx
│   │   ├── components/
│   │   │   ├── analyze/            # ChatPanel PlanCard CodeWorkbench ResultsPanel
│   │   │   │                       # DataPanel ArtifactTable StatCards ReportView
│   │   │   │                       # EvaluatorPanel ExecLogPane StaleBadge VersionMenu
│   │   │   └── ui/                 # shadcn/ui 生成组件
│   │   ├── lib/api.ts              # 统一 fetch 封装（JWT、错误处理、类型）
│   │   ├── lib/types.ts            # 与后端 schema 对应的 TS 类型
│   │   └── lib/hooks.ts            # TanStack Query hooks（useRun useExecutions…）
│   └── package.json
├── docs/
│   ├── DataPilot_开发文档_V1.0.md  # 本文档（随仓库提交）
│   └── DECISIONS.md                # 开发中补充决策（AI 自维护）
└── README.md                       # 快速启动（Quickstart）
```

### 4.3 关键设计决策（理解后再动手）

| # | 决策 | 理由 |
|---|---|---|
| D1 | **PostgreSQL 是权威状态**。LangGraph checkpoint 只用于「规划→确认→首次执行」这条链的挂起/恢复；用户后续编辑代码、重跑、失效、重生成报告全部走确定性 REST + 服务层，不再进图 | 代码编辑/重跑是确定性流程，不需要 LLM 重新规划；避免图状态与 DB 双写不一致（PRD §8.2 的 CodeEditing 状态由 REST 路径承载） |
| D2 | 执行动作（sql_exec/r_exec）做成**幂等服务**，graph 调用与用户手动触发走同一函数，`trigger` 字段区分 `agent` / `user` | 一套失效与记录逻辑，两种入口 |
| D3 | LLM 一律通过 `LLMClient` 协议访问；`LLM_MODE=stub` 时返回 `tests/fixtures/llm/` 的固定应答 | CI 无 Key 也能全量跑通编排逻辑 |
| D4 | SQL 与 R 的产物交接用 **Parquet**（保类型），由 `ArtifactManager` 统一管理文件与元数据 | CSV 丢失类型（如前导零、日期）；统一管理才能做依赖图 |
| D5 | 轮询而非 SSE | MVP 简单可靠；接口不依赖长连接 |
| D6 | 报告也是 artifact（kind=`report`），自带依赖边 | 依赖失效规则对报告自动生效，无需特判 |

---

## 5. 数据模型

### 5.1 PostgreSQL 表（全部 UUID 主键，`created_at timestamptz default now()`，下略）

```sql
users(
  id PK, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL
)

projects(
  id PK, user_id FK→users NOT NULL, name TEXT NOT NULL,
  description TEXT DEFAULT '', status TEXT DEFAULT 'active'  -- active|deleted
)

datasets(
  id PK, project_id FK→projects NOT NULL, name TEXT NOT NULL,
  original_filename TEXT NOT NULL, storage_path TEXT NOT NULL,  -- 原文件相对 storage/ 路径
  parquet_path TEXT,            -- 规整后 parquet；画像完成前为 NULL
  format TEXT,                  -- csv|xlsx
  row_count BIGINT, columns JSONB, profile JSONB,
  status TEXT DEFAULT 'processing'  -- processing|ready|failed
)

analysis_plans(
  id PK, project_id FK→projects NOT NULL, version INT NOT NULL,
  content JSONB NOT NULL,            -- 附录 A 结构
  status TEXT NOT NULL,              -- draft|awaiting_approval|approved|cancelled|superseded
  source TEXT DEFAULT 'agent',       -- agent|user_modified
  approved_at TIMESTAMPTZ,
  UNIQUE(project_id, version)
)

code_versions(
  id PK, project_id FK→projects NOT NULL, plan_id FK→analysis_plans,
  language TEXT NOT NULL CHECK (language IN ('sql','r')),
  version INT NOT NULL, content TEXT NOT NULL,
  parent_version_id FK→code_versions NULL,
  source TEXT NOT NULL DEFAULT 'agent',  -- agent|user|restore
  UNIQUE(project_id, language, version)  -- 版本号在项目内按语言全局递增
)

executions(
  id PK, project_id FK→projects NOT NULL, user_id FK→users NOT NULL,  -- 权限主体（PRD 11.1）
  code_version_id FK→code_versions NOT NULL,
  kind TEXT NOT NULL,                -- sql|r
  trigger TEXT NOT NULL,             -- agent|user
  status TEXT NOT NULL,              -- running|succeeded|failed|timeout
  started_at TIMESTAMPTZ, finished_at TIMESTAMPTZ, duration_ms INT,
  error JSONB,                       -- {stage,message,line,stderr_tail}
  workdir TEXT                       -- storage/exec/<id>/
)

artifacts(
  id PK, project_id FK→projects NOT NULL,
  kind TEXT NOT NULL,                -- sql_product|r_result|report
  uri TEXT NOT NULL,                 -- 相对 storage/ 的路径
  meta JSONB NOT NULL DEFAULT '{}',
  content_hash TEXT,                 -- §6 哈希定义
  status TEXT NOT NULL DEFAULT 'valid',  -- valid|stale
  produced_by_execution_id FK→executions NULL,  -- report 由 ReportGenerator 产生，可为 NULL
  produced_at TIMESTAMPTZ
)

artifact_edges(
  downstream_id FK→artifacts NOT NULL,
  upstream_id   FK→artifacts NOT NULL,
  PRIMARY KEY (downstream_id, upstream_id)
)
-- 典型边：dataset的概念上游不入库；sql_product→r_result、sql_product→report、r_result→report

messages(
  id PK, project_id FK→projects NOT NULL,
  role TEXT NOT NULL,                -- user|assistant|system
  content TEXT NOT NULL,             # assistant 的正文
  payload JSONB DEFAULT '{}'         -- {routing:{task_type,selected_tools,reason}} | {plan_id} | ...
)

analysis_runs(
  id PK, project_id FK→projects NOT NULL,
  thread_id TEXT NOT NULL,           -- LangGraph thread（checkpoint 表内对应）
  status TEXT NOT NULL,              -- routing|awaiting_approval|executing|evaluating
                                     -- |report_ready|error|cancelled
  waiting_on JSONB,                  -- 如 {"type":"plan_approval","plan_id":"..."}
  input_message_id FK→messages NULL,
  updated_at TIMESTAMPTZ
)
```

**约束**：同一项目同一时刻最多一个非终态 run（发起新任务前检查，冲突返回 409）。

**当前结果指针**：不落库。查询时按 `kind` 取该项目 `status='valid'` 且 `produced_at` 最新的 artifact。stale 产物保留可查看，但 UI 必须显示「已过期」徽章，不得作为当前结果呈现（PRD §6.2）。

### 5.2 文件存储布局（相对 `STORAGE_DIR`）

```
datasets/<dataset_id>/original.<csv|xlsx>     # 用户原文件（只读保留）
datasets/<dataset_id>/clean.parquet           # 规整后数据
exec/<execution_id>/input/<name>.parquet      # 交给代码的输入（如 SQL 产物副本）
exec/<execution_id>/user_script.R             # 实际执行的 R 代码快照
exec/<execution_id>/run.log                   # stdout/stderr 完整日志
exec/<execution_id>/outputs/result.json       # R 契约产物
exec/<execution_id>/outputs/chart_*.png
artifacts/<artifact_id>/data.parquet          # sql_product 产物
artifacts/<artifact_id>/result.json           # r_result 契约产物（同 exec outputs）
artifacts/<artifact_id>/chart_*.png
artifacts/<artifact_id>/report.md             # report 产物
reports/                                       # 保留别名目录可不实现
logs/app.log
```

---

## 6. 核心机制：代码版本、产物与依赖失效（本系统的心脏）

### 6.1 内容哈希

`artifact_content_hash`：对 Parquet 做逻辑哈希—— `(schema 列名+类型序列, 行数, 每行规范化值)` 序列化为规范 JSON 后取 SHA-256。实现放 `services/artifacts.py`，必须与写入时间戳等物理因素无关（保证同一逻辑数据重复执行哈希不变，支撑 R3）。

### 6.2 失效规则（强约束，实现在 `services/invalidation.py`）

| 规则 | 触发 | 动作 |
|---|---|---|
| **R1** | 保存 SQL / R 代码新版本 | 仅创建 `code_versions` 新行；任何产物状态不变；UI 显示「代码已更新（结果基于 V<sub>n-1</sub>）」提示 |
| **R2** | SQL 执行成功且产物 `content_hash` ≠ 当前 sql_product 哈希 | 创建新 sql_product（valid，挂边到依赖的 r_result 规则见下）；旧 sql_product 的全部下游（`artifact_edges` 传递闭包）→ `stale` |
| **R3** | SQL 执行成功但哈希不变 | 仅追加 execution 记录；不创建新产物、不失效 |
| **R4** | 保存 R 代码新版本 | 依赖当前 r_result 的下游（report）立即 → `stale`（满足 AC-20 字面语义） |
| **R5** | R 执行成功 | 创建新 r_result（valid），`edges: sql_product→r_result`；旧 r_result 下游（report）→ stale；随后**自动**触发 Evaluator 验证与报告重新生成。R 执行失败：旧产物保留原状态，execution 记录失败与错误信息 |
| **R6** | 计划实质变更（目标/方法/关键变量修改）且新版本获批准 | 旧计划版本下产生的全部产物 → stale；终止执行中的旧 run；由 Agent 按新计划重新生成代码（AC-12） |
| **R7** | 删除 dataset | 该 dataset 派生的全部下游产物 → stale；关联文件删除，原文件软删除 |

附注：
- 修改计划、恢复历史版本（AC-21）→ `restore` 创建**新**版本号（内容为旧快照副本），后续规则照常适用。
- 失效必须用**传递闭包**（`WITH RECURSIVE` 或服务层 BFS）。
- R4 已按 PRD AC-20 的字面语义取「保存即失效报告」；SQL 侧按 PRD 4.3「产物变化才失效」。见 §16 偏差表。

### 6.3 版本链（PRD §6.2 的规范重述）

```
Plan V1 ─批准→ SQL V1 ─执行→ sql_product#A1 ─┐
                                             ├─→ R V1 ─执行→ r_result#B1 ─→ report#C1
（SQL 更新为 V2 并重跑，产物哈希变化）          │
Plan V1 ─────→ SQL V2 ─执行→ sql_product#A2 ─┘
                       A1、B1、C1 全部 stale；B1 标注「依赖的 SQL 产物已过期」
用户重跑 R（基于 A2）→ r_result#B2（valid）→ 自动验证 → report#C2（valid）
```

---

## 7. 执行环境（确定性服务，可独立单测）

### 7.1 SqlExecutor（DuckDB）

- 每次执行**新建内存连接**：`duckdb.connect(":memory:", config={"enable_external_access": False})`。数据由 Python（pyarrow）读入后 `con.register(name, arrow_table)` 注册——**原始数据物理只读**（AC-33：对注册视图的 INSERT/UPDATE/DELETE 直接报错），文件级访问被禁用（AC-32 的 SQL 面）。
- 一次执行只运行一条/一组语句（接受以 `;` 分隔的多语句），执行产物 = 最后一条 SELECT 的结果；无 SELECT 则报错「SQL 必须以返回结果集的查询结尾」。
- 结果转 Arrow → 写 `artifacts/<id>/data.parquet` + 计算 `content_hash` + 元数据记录 `schema`、`row_count`、生成该产物所用的全部输入 dataset 名（入 `meta.inputs`）。
- 超时 `SQL_TIMEOUT_SECONDS`（默认 30s，软中断检查）；行数上限 `MAX_SQL_ROWS`（默认 1,000,000，超出截断并在 meta 标记 truncated）。

### 7.2 RExecutor（Rscript 子进程）

**调用契约（强约束）**：

1. 后端为每次执行创建 `exec/<execution_id>/` 工作目录；
2. 输入数据写为 `input/<logical_name>.parquet`（SQL 产物或原始 dataset 副本；执行元数据 `input_manifest.json` 记录 logical_name → 文件、列、类型、行数）；
3. 用户代码写入 `user_script.R`，由 `r/harness.R` 包装执行：

```bash
Rscript --vanilla harness.R <execution_dir> <timeout_seconds>
```

4. **harness.R 职责**（必须实现）：
   - 读 `input_manifest.json`，把每个 parquet 加载为同名 data.frame（`arrow::read_parquet`）；
   - `source("user_script.R", echo=TRUE)`（echo 输出进 run.log，便于定位）；
   - **契约校验**：执行后必须存在 `outputs/result.json` 且能被 `jsonlite` 解析为 §附录 B 结构；缺失则视为失败，错误信息指明「R 脚本必须用 write_json 将结果写入 outputs/result.json（含 method/statistics/diagnostics/charts 字段，见契约）」；
   - 错误捕获：先用 `parse()` 做语法检查（语法错误给出**精确行号**）；运行时错误用 `tryCatch` 捕获 message/call，连同 run.log 的 echo 尾部（最后 30 行）写入错误报告；
   - 正常退出码 0，失败非 0；stdout/stderr 全量写 `run.log`。
5. **后端进程管理**：`subprocess.Popen` + `timeout` 参数；超时用 `psutil` **杀掉整个进程树**（AC-31）；`duration_ms` 记录；失败把 harness 的错误 JSON 解析进 `executions.error`（AC-22：错误信息含 message + line（尽力获取）+ stderr_tail）。
6. 资源限制（AC-35）：超时（`R_TIMEOUT_SECONDS`，默认 60s）、输入行数上限（`MAX_R_INPUT_ROWS`，默认同 SQL）、输出文件大小上限（单文件 50MB、`outputs/` 总量 200MB，超出判失败并记录原因）。CPU/内存硬限制在 Windows 本地不做，记录为已知限制（§12）。
7. **R 代码生成提示词必须内置的约定**（给 R Agent 的硬要求，写进 §8.4 提示词）：
   - 输入数据已以 data.frame 形式存在，直接使用，**不要** `read.csv`；
   - 结果必须 `jsonlite::write_json(result, "outputs/result.json", auto_unbox=TRUE, na="null")`；
   - 图表用 ggplot2，`ggsave("outputs/chart_<名称>.png", width=8, height=5, dpi=150)`；中文标签正常工作（Windows 默认字体即可，若乱码在 DECISIONS.md 记录并加 showtext 处理）；
   - 只允许读写工作目录内文件（软约束 + 审计提示）。

### 7.3 DatasetProfiler

- 上传后后台任务执行（`datasets.status: processing → ready/failed`，前端轮询）。
- CSV：`charset-normalizer` 探测编码（含 UTF-8 BOM / GBK），分隔符嗅探；XLSX：每个 sheet 生成一个 dataset。规整为 `clean.parquet`（类型推断：数值/日期/布尔/字符串）。
- `profile` JSON：`{row_count, column_count, columns:[{name,type,missing_count,missing_rate,unique_count,is_constant,duplicated_in_key,p5,p50,p95,mean,min,max,outlier_count(by IQR)}], full_row_duplicates, duplicate_example_row_ids, warnings[]}`。
- 上传限制：单文件 ≤ `MAX_UPLOAD_MB`（默认 100MB）。

### 7.4 ReportGenerator（jinja2，`templates/report.md.j2`）

输入：plan content（附录 A）、SQL/R code_versions、executions、sql_product 概要、r_result（附录 B）、charts 清单、Evaluator 结论。输出 Markdown，章节**固定**为：研究问题 / 数据概况 / 数据处理过程（含 SQL 代码块与版本号）/ 统计方法与适用条件 / 前提诊断 / 结果（表格 + 数值）/ 图表 / 结论 / 局限性 / 可复现代码附录（SQL vN、R vN、依赖产物说明）。图表以相对路径引用 `chart_*.png`。导出 HTML 时把图片转 base64 内嵌（自包含单文件）。

---

## 8. Agent 编排（LangGraph）

### 8.1 LLM 接入

```python
class LLMClient(Protocol):
    def structured(self, prompt: str, schema: type[BaseModel], *, system: str | None = None) -> BaseModel: ...
    def chat(self, messages: list[dict]) -> str: ...
```

- Real：`ChatOpenAI(base_url=settings.LLM_BASE_URL, api_key=settings.LLM_API_KEY, model=settings.LLM_MODEL, temperature=0, streaming=True).with_structured_output(schema)`。
- Stub：按 `(node名, 输入摘要)` 返回 `tests/fixtures/llm/*.json` 构造的对象；`LLM_MODE=stub` 激活。
- 配置：`LLM_BASE_URL / LLM_API_KEY / LLM_MODEL / LLM_MODE`。**绝不硬编码 Key**。
- **已验证的接入环境（2026-11-10 实测，开发时必须遵守）**：
  1. 服务为 **DeepSeek 官方 API**（`https://api.deepseek.com`），流式与非流式均支持；function calling 与 `response_format: json_object` 均已验证可用。
  2. 模型 `deepseek-flash`（V4.1-Flash，带 reasoning，响应含 `reasoning_content` 字段——解析时取 `message.content`，忽略 reasoning 字段）。
  3. **前缀缓存已生效**（响应含 `prompt_cache_hit_tokens`）：各节点 system prompt 保持固定前缀、置于消息列表最前，以最大化缓存命中（命中输入 0.02 元/M，未命中 1 元/M，高峰翻倍闲时减半）。
  4. 性能预算：官方无限流封禁，但单次真实联调测试仍应控制请求量；`.env` 三件套为 `LLM_BASE_URL=https://api.deepseek.com / LLM_API_KEY=<用户私密，在 backend/.env，不入库> / LLM_MODEL=deepseek-flash`。

### 8.2 AnalysisState（映射 PRD §8.1 全部字段）

```python
class AnalysisState(TypedDict, total=False):
    # 任务与路由（PRD: task_type / selected_tools / tool_selection_reason）
    task_type: Literal["data_analysis", "knowledge_qa"]
    selected_tools: list[Literal["sql", "statistics", "r"]]
    tool_selection_reason: str
    # 计划（PRD: analysis_plan / plan_status / plan_version）
    plan_id: str | None
    plan_version: int
    plan_status: Literal["draft","awaiting_approval","approved","cancelled","superseded"]
    approval_required: bool          # PRD: approval_required
    # 代码（PRD: sql_code/r_code/version）
    sql_code: str; sql_code_version: int
    r_code: str;   r_code_version: int
    # 产物（PRD: sql_result_artifact_id / r_result_artifact_id / result_status）
    sql_result_artifact_id: str | None
    r_result_artifact_id: str | None
    result_status: Literal["none","pending","valid","stale","failed"]
    # 执行（PRD: execution_status）
    execution_status: str
    # 上下文
    run_id: str; project_id: str; user_message: str
    dataset_profiles: list[dict]
    clarify_question: str | None     # AC-11 关键信息不明确时的问题
    error: dict | None
```

### 8.3 图结构

```
START → intent_router
          ├─ knowledge_qa → qa_answer → END                （不执行代码；AC-04/05）
          └─ data_analysis → stat_method ─→ plan_generator
                                ▲                │
                                │      content_hash 无实质问题
                                │                ▼
                                │        [interrupt: plan_approval]  waiting_on={"type":"plan_approval"}
                                │          resume.action ∈
                                │            approve → tool_router
                                │            modify  → plan_generator（用 DB 最新 plan 重画卡，重新 interrupt）
                                │            （cancel/追问 走 REST，不 resume 图，见 8.5）
                                ▼
                          clarify_user [interrupt: 提问]（仅当关键变量/条件缺失，AC-11）
                                                   │ resume=用户回答 → stat_method
tool_router（按 selected_tools 条件分支，SIGMA 最短路径：只走需要的分支）
   ├─ sql 需要 → sql_codegen → sql_exec
   ├─ 仅 R    → r_codegen → r_exec
   └─ 两者    → sql_codegen → sql_exec → r_codegen → r_exec
r_exec / sql_exec → evaluator
evaluator ──通过──→ report_generator → END（run.status=report_ready）
evaluator ──执行失败/契约失败──→ END（run.status=error，错误进 messages，引导用户到代码区编辑重跑）
```

- checkpoint：`PostgresSaver`（复用业务库），`thread_id = run_id`。
- 计划生成后**必须 interrupt**（重要分析未经确认不执行，FR-002）；确认前不生成代码。
- 图执行放在 FastAPI BackgroundTask / 后台线程；run.status 由各节点落库并随 API 轮询暴露。
- 用户编辑重跑**不进图**（D1）：REST 直接调 `sql_executor/r_executor` 服务，规则引擎照常失效。

### 8.4 节点与提示词契约（每个节点的输出都是 Pydantic 模型）

| 节点 | 输出模型（关键字段） | 提示词硬要求 |
|---|---|---|
| intent_router | `Intent{task_type, selected_tools[], tool_selection_reason}` | 覆盖 PRD §6.1 五种路由的 few-shot：查询/聚合→sql；统计/回归/可视化→statistics+r；先查后析→sql+statistics+r；单语言问题→只调度相关能力；概念问答→knowledge_qa 不执行代码。用户明说「只用 R/不要用 SQL」→ selected_tools 不含 sql（AC-06），reason 必须记录该约束 |
| stat_method | `MethodProposal{method, why, applicability[], diagnostics[], fallback, expected_outputs[]}` | 必须给适用条件、需要做的诊断检查和不满足时的替代方法（AC-29）；依据变量类型/组数/设计选方法（如 ≥3 组均值比较→单因素方差分析） |
| plan_generator | `PlanCard`（附录 A） | 全部字段必填；数据处理用中文描述 SQL 的职责与粒度；**关键变量或条件不明时输出 missing_info[] 而不是猜测**（AC-11 → clarify_user） |
| sql_codegen | `CodeGen{code, explanation}` | 只用注册视图（dataset 英文表名）； DuckDB 方言；必须以 SELECT 结尾；只读 |
| r_codegen | `CodeGen{code, explanation}` | §7.2 第 7 条全部约定；统计代码必须真实计算（stats/car），诊断与主方法都要做；图表必须 ggplot2 且轴标签中文 |
| evaluator | `Evaluation{passed, issues[{severity, message, location}]}` | 确定性检查（见下）+ LLM 复核两部分 |
| qa_answer | `str` | 知识解释给概念、示例、常见误区；**不执行任何代码** |
| report_generator | （非 LLM 或仅做摘要润色） | 由 ReportGenerator 模板生成；结论段落可由 LLM 依据 result.json 起草，但数值必须来自 result.json，禁止编造 |

**Evaluator 的确定性检查（先于 LLM 复核）**：所有相关 executions 均 succeeded；result.json 满足附录 B 且诊断项全部存在；报告/结果中出现的数值可回溯到 result.json 的statistics/posthoc/diagnostics（数值字符串匹配）；图表文件存在且被报告引用；使用方法与 plan.statistical_method.name 一致。LLM 复核：结论是否超出证据、局限性是否如实陈述。

### 8.5 人机交互（REST 与图的衔接）

| 用户动作 | 端点 | 图行为 |
|---|---|---|
| 确认执行 | `POST /api/plans/{id}/approve` | `Command(resume={"action":"approve"})`，进入执行 |
| 修改计划 | `POST /api/plans/{id}/modify`（DB 创建 v+1，status=awaiting_approval） | `Command(resume={"action":"modify"})` → 重新 interrupt 展示新卡（AC-09） |
| 追问 | `POST /api/projects/{pid}/messages`（payload 附 plan_id） | **不 resume 图**；用 LLM 基于 plan JSON 直接回答；若回答引出实质变更，引导用户点「修改计划」（PRD 4.2） |
| 取消 | `POST /api/plans/{id}/cancel` | **不 resume 图**（线程废弃）；run.status=cancelled，plan.status=cancelled（AC-10） |
| 关键信息澄清 | 图内 interrupt `waiting_on={"type":"clarify","question":...}` | 用户以下一条 chat 消息回答 → resume 继续规划（AC-11） |
| 已批准后变更方法 | `POST /api/plans/{id}/modify`（允许作用于已批准计划的最新版本） | 旧 run 标 error/superseded；走 R6 失效；新版本重新等待批准（AC-12） |

### 8.6 PRD 状态机映射

| PRD 状态 | 本系统 |
|---|---|
| TaskCreated / TaskAnalyzed / PlanGenerated | run.status=routing（一个阶段内完成） |
| WaitingApproval | run.status=awaiting_approval + graph interrupt |
| Executing / Evaluating | run.status=executing / evaluating（执行中逐节点更新） |
| ReportReady | run.status=report_ready |
| CodeEditing | 无专门 run 状态：报告就绪或出错后，用户在代码区的编辑/重跑（REST 路径） |
| Cancelled / Error | run.status=cancelled / error |

---

## 9. 后端 API 规格

约定：全部以 `/api` 为前缀；JWT 放 `Authorization: Bearer <token>`；响应错误统一 `{ "error": { "code": "...", "message": "..." } }`；分页参数 `page`（1 起）/ `page_size`（默认 50）；**所有资源必须校验归属当前用户**（AC-34，404 掩盖不存在与无权限）。

### 9.1 端点总表

| 方法与路径 | 说明 |
|---|---|
| POST `/api/auth/register` `{email,password}` | 注册，返回 `{token,user}` |
| POST `/api/auth/login` | 登录，同上 |
| GET `/api/auth/me` | 当前用户 |
| GET/POST `/api/projects` | 项目列表 / 创建 |
| GET/DELETE `/api/projects/{pid}` | 详情（含 datasets 概要、当前 run、当前产物指针）/ 删除（级联：datasets、artifacts、executions、reports、文件） |
| POST `/api/projects/{pid}/datasets` (multipart `file`) | 上传（≤100MB；XLSX 多 sheet → 多 dataset），返回 processing 中的 dataset 列表 |
| GET `/api/projects/{pid}/datasets` | 列表（含 profile 摘要与 status） |
| GET `/api/datasets/{did}` | 画像详情 |
| GET `/api/datasets/{did}/preview?page&page_size` | `{columns,rows,total}` |
| DELETE `/api/datasets/{did}` | 删除（触发 R7 软删除与失效） |
| GET `/api/projects/{pid}/messages` | 消息列表（含 payload） |
| POST `/api/projects/{pid}/messages` `{content}` | 发起任务/追问；返回 `{run_id}`；助手回复入 messages 由前端轮询 |
| GET `/api/projects/{pid}/runs/current` | `{status, waiting_on, updated_at}`（无活动 run 返回最近一个） |
| POST `/api/runs/{rid}/cancel` | 取消执行中的 run |
| GET `/api/projects/{pid}/plans` | 计划版本列表 |
| GET `/api/plans/{plan_id}` | 计划详情 |
| POST `/api/plans/{plan_id}/approve` | 确认（AC-08） |
| POST `/api/plans/{plan_id}/modify` `{changes:PartialPlan}` | 修改 → v+1 重新待确认（AC-09/12） |
| POST `/api/plans/{plan_id}/cancel` | 取消（AC-10） |
| GET `/api/projects/{pid}/code/{lang}` | 当前版本 + 版本号 + 最近执行状态 |
| GET `/api/projects/{pid}/code/{lang}/versions` | 历史版本列表（id, version, created_at, source） |
| POST `/api/projects/{pid}/code/{lang}` `{content}` | 保存 → 新版本（source=user；R1/R4） |
| POST `/api/code-versions/{vid}/restore` | 恢复快照 → 新版本（AC-21） |
| POST `/api/code-versions/{vid}/execute` | 触发执行（trigger=user）→ `{execution_id}` |
| GET `/api/executions/{eid}` | `{status, error, duration_ms, artifact_ids[], log_tail}` |
| GET `/api/executions/{eid}/log` | 完整 run.log 文本 |
| GET `/api/projects/{pid}/artifacts?kind&status` | 产物列表（含 status 徽章数据） |
| GET `/api/artifacts/{aid}` | 元数据 + 当前有效性 |
| GET `/api/artifacts/{aid}/data?page&page_size` | 表格类产物数据 |
| GET `/api/artifacts/{aid}/file` | 文件下载（parquet/png/md） |
| GET `/api/projects/{pid}/reports/current` | 当前报告（md + status；stale 附原因） |
| POST `/api/projects/{pid}/reports/regenerate` | 重新生成（依赖链需全部 valid，否则 409 并提示先重跑） |
| GET `/api/artifacts/{rid}/download?format=md\|html` | 报告下载 |
| GET `/api/health` | `{status:"ok", db, llm_mode}` |

### 9.2 关键响应示例

`POST /api/projects/{pid}/messages` 触发分析后，前端轮询 `messages`，助手消息示例：

```json
{
  "role": "assistant",
  "content": "已生成分析计划（V1），请确认后开始执行。",
  "payload": {
    "routing": {"task_type": "data_analysis", "selected_tools": ["sql", "statistics", "r"],
                "reason": "需要按地区聚合销售额（SQL），再检验组间均值差异（方差分析，R）"},
    "plan_id": "0f9c…", "plan_version": 1
  }
}
```

`GET /api/executions/{eid}` 失败示例（AC-22）：

```json
{
  "status": "failed", "duration_ms": 1420,
  "error": {"stage": "r_exec", "message": "object 'total_sale' not found",
            "line": null, "stderr_tail": "result <- data %>% group_by(region) %>% summarise(mean_sales = mean(total_sale))"},
  "artifact_ids": []
}
```

`result.json`（R 契约产物，附录 B）：

```json
{
  "method": "one-way ANOVA",
  "inputs": {"dependent": "total_sales", "group": "region", "n": 240, "groups": ["华东","华北","华南","西南"]},
  "statistics": {"F": 3.42, "df_between": 3, "df_within": 236, "p_value": 0.0176, "eta_squared": 0.042},
  "posthoc": [{"pair": "华东-华北", "estimate": 412.5, "p_adj": 0.041}],
  "diagnostics": [
    {"name": "Shapiro-Wilk 残差正态性", "statistic": 0.99, "p_value": 0.31, "passed": true},
    {"name": "Levene 方差齐性", "statistic": 1.91, "p_value": 0.128, "passed": true}
  ],
  "tables": [{"name": "分组描述统计", "columns": ["region","n","mean","sd"], "rows": [["华东",60,2531.2,412.7]]}],
  "narrative": "地区间平均销售额差异显著（F(3,236)=3.42, p=0.018）；华东-华北差异经 Tukey 校正后显著。",
  "charts": ["chart_region_boxplot.png"]
}
```

---

## 10. 前端规格

### 10.1 页面

| 路由 | 内容 |
|---|---|
| `/login` `/register` | 表单，登录后进 `/` |
| `/` | 项目列表（名称/描述/更新时间）、新建项目、进入 |
| `/projects/[id]` | **Analyze 工作台**（MVP 唯一核心页面） |

### 10.2 Analyze 工作台布局

```
┌───────────────────────────────────────────────────────────────────────┐
│ ProjectHeader：项目名 │ run 状态徽章（routing/待确认/执行中/报告就绪/出错） │
├──────────────┬────────────────────────────────────────────────────────┤
│ DataPanel    │ 主视图（随 run 状态切换）：                                │
│ ├ 上传按钮    │  ① 任务对话 ChatPanel（消息流+输入框；助手消息可内嵌        │
│ ├ DatasetList│     PlanCard 与路由徽章）                                 │
│ │  名称/行数/ │  ② PlanCard：附录 A 字段卡片 + [确认执行][修改计划]        │
│ │  质量徽章   │     [追问][取消]                                         │
│ └ 画像弹窗    │  ③ CodeWorkbench：SQL│R 标签页 × CodeMirror × 版本下拉     │
│    （字段/缺失│     [保存为新版本][运行] × 未保存提示 × ExecLogPane          │
│    /重复）    │     （状态/耗时/错误行高亮，AC-22）                         │
│              │  ④ ResultsPanel：结果(表格+统计卡片)│图表│报告│验证 标签页    │
│              │     stale 产物一律显示 StaleBadge（AC-19/20）              │
└──────────────┴────────────────────────────────────────────────────────┘
```

### 10.3 视图状态机（由 `runs/current` + artifacts 推导）

`intake`（无 run，重点显示 ChatPanel）→ `awaiting_approval`（突出 PlanCard）→ `executing`（突出 ExecLog，展示阶段与耗时）→ `report_ready`（突出 ResultsPanel）｜ `error`（突出 CodeWorkbench + 错误横幅）。**任务状态驱动页面**（PRD §5.1）。

### 10.4 交互细节（强约束）

- ChatPanel 助手消息带路由徽章（`sql / statistics / r` + reason tooltip）——工具选择透明化（FR-001）。
- PlanCard 四个动作直接映射 §8.5 的端点；「修改计划」为内联表单（可改研究问题/关键变量/方法/数据处理描述），提交调 modify。
- CodeWorkbench：SQL/R 各自展示语言、版本号、代码内容、保存状态、最近执行状态（PRD §4.3 全字段）；版本下拉可查看历史；「恢复此版本」调 restore。
- 保存后若产物未失效但代码领先版本，显示提示「代码已更新（结果基于 V2）」；产物 stale 时表格/报告顶部显示橙色横幅「已过期：依赖的 SQL 产物已更新，请重跑 R」。
- 轮询：有活动 run 或 running 执行时 `refetchInterval=1500`，否则 0；`reports/current` 在任何执行完成后刷新。
- 上传：拖拽 + 点击，进度条，XLSX 多 sheet 提示生成 N 个数据集。

---

## 11. 端到端样例（Golden Path 验收脚本）

**演示数据** `seed_data/sales_data.csv`（由 `scripts/make_seed.py` 以 seed=42 生成，随 `db/seed.py` 导入演示项目）：约 600 行订单，字段 `order_id,order_date,region,channel,customer_id,category,amount,quantity`；region ∈ {华东,华北,华南,西南}，amount 含地区效应与噪声。

| 步骤 | 操作 | 预期 |
|---|---|---|
| 1 | 注册/登录，进入演示项目 | datasets 列表含 sales_data（ready），画像显示 4 地区、无缺失（或注入少量缺失用于 AC-24 演示） |
| 2 | 输入「分析不同地区的销售表现，并检验不同地区的平均销售额是否存在显著差异」 | run: routing → awaiting_approval；messages 出现路由徽章 `sql+statistics+r` 与 PlanCard（方法=单因素方差分析，含诊断项与 Kruskal-Wallis fallback） |
| 3 | 点确认 | run: executing；SQL V1 执行成功（聚合粒度 region×customer）→ R V1 执行成功（ANOVA+Shapiro+Levene+箱线图）→ evaluating → report_ready |
| 4 | 查看代码区 | SQL V1、R V1 代码完整可见（AC-13/16）；执行记录含开始/结束时间与耗时 |
| 5 | 查看结果区 | 统计卡片（F/p/η²）、诊断表、箱线图、报告 Markdown；报告数值与 result.json 一致（AC-28/30） |
| 6 | 编辑 SQL 为 `GROUP BY region`（去掉 customer_id），保存 → 运行 | SQL V2 创建（AC-14/15）；产物哈希变化；r_result 与 report 显示「已过期」（AC-19） |
| 7 | 切到 R 标签，直接点运行（旧 R 代码） | R 基于 SQL V2 产物重跑 → 新 r_result（valid）→ 自动验证与报告重生成（AC-18） |
| 8 | 恢复 SQL 历史版本 V1 → 运行 | 新版本 V3（内容=V1）；产物回滚链路照常失效（AC-21） |
| 9 | 提问「窗口函数是什么」 | 路由=knowledge_qa，直接文字回答，不执行代码、不出现计划卡（AC-04） |
| 10 | 提问「只用 R 对 amount 做描述统计」 | selected_tools=[r]，不执行 SQL（AC-06）；或按语义走 knowledge_qa 亦可，但 reason 必须体现用户约束 |
| 11 | 新建项目传入含缺失/重复的 CSV | 画像正确标注缺失列与重复行数（AC-24/25） |
| 12 | 构造无限循环 R 代码执行 | 60s 超时，进程树终止，execution=timeout 并记录原因（AC-31） |
| 13 | 写错误代码（引用不存在的列） | 错误信息含 message 与上下文/行号（尽力）（AC-22） |
| 14 | 用户 A 登录访问用户 B 的项目/产物 | 404（AC-34） |
| 15 | SQL 写 `DELETE FROM sales_data` / `COPY ... TO 'x.csv'` | 前者报只读错误，后者被 external_access 禁止（AC-33/32 SQL 面） |

---

## 12. 安全与非功能（MVP 实现口径）

| 要求 | 实现 |
|---|---|
| 用户隔离（AC-34） | JWT + 所有查询按 `user_id` 过滤；ownership 校验做成 FastAPI 依赖，未授权一律 404 |
| SQL 只读（AC-33） | §7.1：Arrow 只读视图 + `enable_external_access=false`（同时覆盖 AC-32 的 SQL 面） |
| R 沙箱（AC-31/35，认知为轻量级） | 独立工作目录、超时杀进程树、输出/输入规模上限、失败记录原因；**本地 Windows 不做 CPU/内存/文件系统硬隔离**——文档与 README 必须如实标注；生产升级路径：容器化执行器（R 镜像 + cgroups/Job Objects），接口 `RExecutor` 不变，仅换实现 |
| 数据删除 | 项目删除=级联硬删（DB+文件）；dataset 删除=R7 软删+失效；账户删除提供端点（删除其全部项目） |
| 执行日志（PRD 11.1） | executions 记录 user_id、code_version_id、status、error；run.log 截断至 200KB 后入库索引避免敏感内容外泄 |
| 超时与异步（PRD 11.2） | 执行全部异步 + 轮询；上传画像异步；超时配置化 |
| 可追溯 | 报告 meta 记录 `{plan_id, sql_code_version, r_code_version, artifact_ids}`；一键从报告跳转代码版本与执行记录 |
| 中文编码 | 文件读入一律显式编码探测；DB/JSON 全 UTF-8 |

---

## 13. 里程碑（实现顺序，强约束）

每个里程碑：完成 → 跑通其完成标准 → `git commit -m "M{n}: 摘要"` → 下一阶段。

### M0 脚手架与用户系统
- 后端骨架、config、DB 模型全部建表、seed 演示项目与数据、auth（注册/登录/me）、projects CRUD+删除级联、health；前端骨架、登录/注册、项目列表/新建/进入。
- **完成标准**：`pytest`（auth/projects/ownership 用例）绿；两个服务 `localhost:8000/3000` 可跑；用户 A 无法访问用户 B 项目（AC-34 首证）；`GET /api/health` 返回 ok。

### M1 数据上传与画像
- 上传 CSV/XLSX → 规整 parquet → profiler → 前端 DataPanel + 画像弹窗 + 分页预览。
- **完成标准**：golden path 步骤 1/11 通过（AC-23/24/25）；100MB 上限拒绝测试；多 sheet 行为测试。

### M2 SQL 执行 + 版本/产物/失效引擎
- SqlExecutor、CodeVersion 保存/恢复、executions 记录、ArtifactManager、artifact_edges、InvalidationEngine（R1–R7 单元测试全覆盖，用伪造产物测闭包失效）。
- **完成标准**：AC-13/14/15/22、AC-33 通过；失效引擎单测≥10 条（含传递闭包、R3 哈希不变不失效）；golden path 步骤 4 的 SQL 侧。

### M3 R 执行环境
- harness.R、RExecutor（超时/杀树/契约校验/行号尽力）、r_result 产物与预览、charts 展示、R 恢复版本。
- **完成标准**：AC-16/17/18/21、AC-31（timeout）、AC-28 真实计算（stub 环境下用一个固定 R 脚本产物断言）；golden path 步骤 4/5 的 R 侧（暂用手工注入的 R 代码）。

### M4 LLM 编排与确认闭环
- LLMClient（real+stub）、LangGraph 图全节点、interrupt 与 8.5 全部交互端点、messages/runs API、前端 ChatPanel/PlanCard/路由徽章/视图状态机、Evaluator、ReportGenerator 与报告页。
- **完成标准**：**stub 模式全图测试**（意图路由各分支、确认/修改/取消/澄清）；配置真实 Key 后 golden path 步骤 2–5、9、10 全通过；AC-01~12、26/27/29/30 逐项核对。

### M5 端到端验收与打磨
- 失效 UX（stale 横幅、报告下载 md/html）、`README.md` 快速启动、`.env.example`、golden path 完整脚本（`tests/test_golden_path.py`，stub 模式）、35 项 AC 总核对（结果记录进 `docs/ACCEPTANCE.md`，AI 自填）。
- **完成标准**：§11 全部 15 步通过；`pytest` 全绿；从零 clone → 按 README 三条命令可运行。

---

## 14. 验收标准映射（PRD 35 项 AC → 实现位置）

| AC | 场景 | 实现位置 | 里程碑 |
|---|---|---|---|
| AC-01/02/03 | 工具路由三种组合 | §8.4 intent_router + few-shot | M4 |
| AC-04/05 | 概念问答不走代码 | knowledge_qa 分支 | M4 |
| AC-06 | 用户限定只用 R | intent_router 约束 + reason | M4 |
| AC-07 | 计划卡片完整 | 附录 A 契约 | M4 |
| AC-08 | 确认后才执行 | approve→Command(resume) | M4 |
| AC-09 | 修改计划重确认 | modify→v+1→re-interrupt | M4 |
| AC-10 | 取消停止执行 | cancel 端点 + run cancelled | M4 |
| AC-11 | 缺信息主动问 | clarify_user interrupt | M4 |
| AC-12 | 执行中变方法重确认 | modify on approved plan + R6 | M4 |
| AC-13~15 | SQL 查看/改版本/重跑 | CodeWorkbench + execute | M2 |
| AC-16~18 | R 查看/改版本/重跑 | CodeWorkbench + RExecutor | M3 |
| AC-19 | SQL 变更→R 结果过期 | 失效规则 R2 | M2（引擎）/M5（UX） |
| AC-20 | R 修改→报告过期 | 失效规则 R4 | M2/M5 |
| AC-21 | 恢复历史版本 | restore 端点 | M2(SQL)/M3(R) |
| AC-22 | 错误信息可定位 | harness 错误捕获 + ExecLogPane | M2(SQL)/M3(R) |
| AC-23~25 | 上传/缺失/重复 | DatasetProfiler | M1 |
| AC-26/27 | SQL 数据集生成与交接 | SqlExecutor + parquet 交接 | M2 |
| AC-28 | 真实计算非虚构 | result.json 强制来自执行 | M3 |
| AC-29 | 假设不满足给替代 | stat_method fallback + Evaluator | M4 |
| AC-30 | 报告数值一致 | ReportGenerator + Evaluator 数值回溯检查 | M4 |
| AC-31 | 无限循环终止 | 超时杀进程树 | M3 |
| AC-32 | 越权文件访问拒绝 | DuckDB external_access 禁用（SQL 面）；R 面为软约束，见 §12 | M2 |
| AC-33 | SQL 只读 | Arrow 只读视图 | M2 |
| AC-34 | 跨用户拒绝 | ownership 依赖 | M0 |
| AC-35 | 超资源终止并记录 | 规模上限 + timeout + error 记录 | M3 |

---

## 15. 工程规范

- **测试**：pytest；`tests/unit/`（服务层）、`tests/graph/`（stub LLM 全图）、`tests/api/`（httpx + 临时库或事务回滚）。LLM 相关测试**必须** stub 化；真实 Key 冒烟测试标记 `@pytest.mark.llm_real`，CI 默认跳过。
- **配置**：全部经 `pydantic-settings` `.env`；列表见 §17 与 `.env.example`；不提交任何真实 Key。
- **日志**：标准 logging，JSON 行格式写 `logs/app.log` + 控制台；每个请求带 request_id；敏感数据（密码、完整数据内容）不进日志。
- **错误码**：`AUTH_INVALID / AUTH_FORBIDDEN / NOT_FOUND / VALIDATION / UPLOAD_TOO_LARGE / PLAN_NOT_CONFIRMABLE / EXEC_TIMEOUT / EXEC_FAILED / DEPS_STALE / RUN_CONFLICT`。
- **风格**：Python ruff（line 100）；TS strict；组件函数式。注释密度适中，公共函数 docstring 一行中文。
- **README**（M5）：环境要求、三条启动命令（后端 venv+uvicorn、前端 npm、可选 seed）、golden path 演示步骤截图说明、已知限制（§12 R 沙箱）。

---

## 16. 对 PRD 的澄清与偏差记录（本文档已做的决定）

| # | PRD 原文 | 本文档决定 | 理由 |
|---|---|---|---|
| 1 | 技术方案「未确认」（DuckDB/R/Quarto/pgvector） | 落定为 §3 技术栈；Quarto→Markdown+HTML；pgvector 推迟（知识问答直答） | 产品负责人已确认 |
| 2 | AC-20「修改 R → 报告过期」 vs §4.3「R 重新执行 → 报告过期」 | 取并集：保存即失效（R4），重跑再生成 | 满足 AC 字面且不违背 4.3 |
| 3 | PRD §8.2 状态机含 CodeEditing | CodeEditing 由 REST 路径承载，不进 LangGraph（D1） | 确定性流程无需 LLM |
| 4 | 「工具手动限制入口」待产品确认 | 不做 UI 开关；自然语言约束即可（AC-06 覆盖） | MVP 范围裁决 |
| 5 | Learn/Practice/Growth 模块 | 仅预留（2.3 范围外），数据库不建其表 | 已确认 MVP 只做闭环 |
| 6 | 指标体系（12.1） | 不做埋点；在 executions/artifacts 上预留可统计字段 | MVP 验收靠 AC 而非指标 |
| 7 | 「执行环境隔离宿主机资源」 | Windows 本地=CPU/内存/文件系统软隔离，如实标注+容器升级路径 | 本地单用户开发机场景 |

---

## 17. 依赖清单（不得超出）

**backend/requirements.txt**

```
fastapi
uvicorn[standard]
sqlalchemy>=2.0
psycopg[binary]
pydantic>=2
pydantic-settings
python-multipart
passlib[bcrypt]
pyjwt
pandas
pyarrow
duckdb
openpyxl
charset-normalizer
langgraph>=0.2
langgraph-checkpoint-postgres
langchain-openai
jinja2
psutil
pytest
httpx
```

**frontend（npm）**：`next react react-dom typescript tailwindcss @tanstack/react-query @tanstack/react-table @uiw/react-codemirror @codemirror/lang-sql @codemirror/legacy-modes react-markdown remark-gfm react-dropzone zustand lucide-react` + shadcn/ui（`npx shadcn@latest init` 及所需组件）。

**R**：`tidyverse arrow car jsonlite broom`（由宿主机安装，见《开发准备清单》）。

---

## 附录 A：计划卡片 PlanCard JSON（plan.content 契约）

```json
{
  "task_understanding": "比较四个地区销售额表现并检验均值差异",
  "research_question": "不同地区的平均销售额是否存在显著差异？",
  "data_sources": [
    {"dataset_id": "uuid", "name": "sales_data", "usage": "全量订单数据，约 600 行"}
  ],
  "key_variables": [
    {"name": "amount", "role": "dependent", "type": "numeric", "description": "订单金额"},
    {"name": "region", "role": "grouping",  "type": "categorical", "levels": ["华东","华北","华南","西南"]}
  ],
  "data_processing": "SQL 按地区与客户聚合得到分析粒度（region × customer_id 的总销售额），作为 R 的输入",
  "tool_routing": {
    "sql": "数据聚合与粒度整理",
    "r": "方差分析、前提诊断与可视化",
    "reason": "原始数据为订单级，需要先聚合为客户级；组间均值比较属于统计推断"
  },
  "statistical_method": {
    "name": "单因素方差分析",
    "why": "1 个分组变量（4 水平）× 1 个连续因变量，比较组间均值",
    "applicability": ["观测独立", "各组残差近似正态", "方差齐性"],
    "diagnostics": ["Shapiro-Wilk 残差正态性检验", "Levene 方差齐性检验"],
    "fallback": "若正态性不满足，改用 Kruskal-Wallis 检验"
  },
  "expected_outputs": ["地区描述统计表", "ANOVA 结果与效应量", "分组箱线图", "分析报告"],
  "missing_info": []
}
```

（`missing_info` 非空 → 走 clarify_user；modify 端点的 `changes` 为本对象任意字段的子集。）

## 附录 B：result.json（R 契约）必填字段

- `method`（字符串，与 plan.statistical_method.name 一致）
- `inputs`：{dependent, group 或自变量清单, n, groups?}
- `statistics`：主检验统计量字典（键因方法而异，数值必须是真实计算结果）
- `diagnostics`：[{name, statistic?, p_value?, passed}]（AC-29 的数据源）
- `narrative`：结果解读（中文）
- `charts`：[文件名]（保存在 outputs/ 与 artifact 目录）
- 可选：`posthoc[]`、`tables[]`、`effect_size`
