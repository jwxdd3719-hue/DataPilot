# 基础教学知识库维护

当前为本地文本检索RAG（标识lexical），不是向量检索；没有embedding调用或pgvector依赖。公共片段保存在PostgreSQL knowledge_chunks，SQL/R/应用统计通过domains字段强制隔离。

## 启动时自动加载的教材笔记

默认共 50 条，含 14 条内置教学笔记和 [36 条原创中文学习笔记](textbooks/chunks.json)。每本 12 条，按专业隔离。重复启动按稳定 ID 更新。内置来源 `builtin-teaching` 保留给应用。

| 专业与来源 ID | 配套教材 | 检索示例 |
| --- | --- | --- |
| SQL · mysql-cookbook4 | Sveta Smirnova、Alkin Tezuysal，[MySQL Cookbook 第 4 版](https://www.oreilly.com/library/view/mysql-cookbook-4th/9781492093152/) | 联合索引最左前缀、反连接、稳定分页 |
| R · r4ds2 | Hadley Wickham、Mine Çetinkaya-Rundel、Garrett Grolemund，[R 数据科学 第 2 版](https://r4ds.hadley.nz/) | pivot_longer 宽转长、因子排序、隐式缺失 |
| 应用统计 · mass4 | W. N. Venables、B. D. Ripley，[Modern Applied Statistics with S 第 4 版](https://www.stats.ox.ac.uk/pub/MASS4/) | 随机截距、Cox 比例风险、半变异函数 |

章节号用于定位延伸阅读。知识库仅收录 DataPilot 独立编写的讲解和示例，不含教材全文、译文、原书例题或插图。原书权利归各自权利人所有，R4DS 网站标注 [CC BY-NC-ND 3.0](https://creativecommons.org/licenses/by-nc-nd/3.0/)。检索无需联网。

## 可选的 SQL 基础教材

用户确认默认 MySQL 8.0/8.4。经筛选的 Wikibooks《MySQL》中文校订导读与自编补充共16条，来源、授权、版本、发布命令见 [mysql8/README.md](mysql8/README.md)。该资料包需显式发布。SQL教学方言与应用的PostgreSQL存储相互独立。

## 可选的 R 与应用统计基础教材

- R：The Carpentries公开课程中文选编13条＋自编补充3条，仅R专业；来源、固定版本、CC BY4.0与发布命令见[r_foundations/README.md](r_foundations/README.md)。
- 应用统计：《OpenIntro Statistics》第4版中文选编15条＋自编清理思路1条，仅统计专业；原作与CC BY-SA3.0、改编命名、来源清单及发布命令见[statistics_foundations/README.md](statistics_foundations/README.md)。
- 三套资料包均需通过现有CLI显式发布；合计48条外部教材导读/自编补充，连同默认50条共98条有效资料（全部发布后）。R/统计包分别是完整来源版本，不会覆盖SQL包。
- R参考R4.x与dplyr1.x基础写法，不升级/安装R或包。文档来源列表保存固定Git修订、章节定位与上游文件SHA256；教材案例不作为用户事实。没有新增Agent、执行、绘图或学生教材上传。

## 后续补充教材

由维护者离线提取并校核教材，将完整知识点/例题整理为JSON数组。不要切断代码和解释。当前仅提供后台JSON发布，不增加学生上传或管理页面。

在backend目录执行：

```powershell
.venv/Scripts/python -m app.services.knowledge knowledge/example.json
```

示例结构见example.json。将title改成真实资料名称，section填写可核对的章节/页码；version填写资料版本。id应稳定，domains只接受sql/r/statistics；kind只接受concept/example/pitfall/method，body最长6000字。未审核内容不要发布。

**一个文件须包含其中每个source_id本次完整的片段集合。** 同来源未出现在新文件的旧片段会失效，不物理删除。新版本同ID更新内容及哈希；不允许借用其他来源的片段ID。整个发布事务失败时不提交部分数据。

此入口发布的是所有学生可检索的公共教学资料。学生对话、图片、私有练习答案和提示仍在原教学表，不进入此库。

检索只查询active=true且domains包含当前专业的片段，以关键词、代码标识符与中文二元词片段进行文本相关性排序；当前话语单独评分，专业任务/主题以0.25权重补充，避免长任务盖过当前问题，短追问仍可使用上下文。最多3条。不做语义向量近邻检索、不训练模型；小库可以工作，同义改写、OCR模糊词和资料规模扩大时需要后续评估embedding/索引升级。

每个子Agent成功调用会保存本次检索快照。引用ID必须来自本次返回片段，主Agent汇总只能引用子Agent已使用的来源；旧对话展示当时的引用摘要与哈希，不受之后资料更新影响。检索命中不等于每个结论均有证据，仍需人工评估引用是否支持讲解。

RAG_ENABLED=false可关闭检索。已有提示/答案缓存不再检索；失败重试复用已成功专业节点及其知识快照。未命中时明确说明为一般知识讲解。没有新Agent、SQL/R执行、绘图、数据文件上传或Agent自动联网搜集教材；维护者在开发阶段核验开放来源后离线发布。
