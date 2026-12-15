# MySQL 8.0/8.4 教学资料包

本包是经过选择的入门材料，不是完整教材镜像。共16片段：11条 Wikibooks《MySQL》中文改编导读，5条 DataPilot 自编补充笔记；仅 `domains=["sql"]`。适用于 MySQL 8.0/8.4；不是应用存储数据库的迁移。

## 教材与署名

- 原作：Wikibooks contributors, **MySQL / Language / Queries**。
- 固定版本：https://en.wikibooks.org/w/index.php?title=MySQL/Language/Queries&oldid=3678607 （页面最后编辑2020-04-16；2026-11-14查阅）。
- 作者及修改历史：https://en.wikibooks.org/w/index.php?title=MySQL/Language/Queries&action=history
- 授权：[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)，完整文本见本目录 CC-BY-SA-4.0.txt。原网站可能有其他条款，见原页面。Wikibooks及作者不为本改编背书。
- 改编：DataPilot，2026-11-14。选择11个查询小节的简短原文摘录，增加中文解释、替换教学场景并校订 MySQL 8.x 写法。不是官方译文。`chunks.json` 中的改编和自编教学正文均以 CC BY-SA 4.0 发布；此资料授权不改变应用代码本身的许可。
- 原文片段来自 List of fields、WHERE、GROUP BY、HAVING、ORDER BY、LIMIT、DISTINCT、UNION and UNION All、Inner Join、Left Join / Left Outer Join、Subqueries。每条正文保存原文定位、作者历史、授权及改编声明，前端引用摘要也可访问链接。

## 版本校订与选材边界

补齐原教材部分例题缺少的FROM；使用严格分组写法；删除依赖GROUP BY隐式排序及GROUP BY ASC/DESC的旧写法；LIMIT采用offset,row_count语义；不收录SQL_CACHE、SQL_CALC_FOUND_ROWS调优建议、NATURAL JOIN性能断言、笼统的HAVING索引断言或子查询位置/列数限制。没有导入管理运维、写入执行流程或整本抓取器。

5条自编笔记覆盖 ONLY_FULL_GROUP_BY、/与DIV、NULL/COUNT、CTE、窗口函数。其正文与场景是自编，MySQL手册仅为事实核对和进一步阅读链接，不导入Oracle手册原文。核对链接在每条正文内同时列出8.0/8.4；手册的[使用条款](https://dev.mysql.com/doc/refman/8.4/en/preface.html)与本开放教材不同。

## 发布与更新

在backend目录执行（发布到当前DATABASE_URL，不要误用生产/测试库）：

```powershell
.venv/Scripts/python -m app.services.knowledge knowledge/mysql8/chunks.json
```

沿用既有后台发布入口，无新依赖、学生教材上传或SQL执行。全量提交本文件的两个source_id；重复发布幂等，同来源移除片段时旧片段仅失效，历史引用快照不变。新部署需显式执行此命令；启动自动种入的仍是14条内置笔记。今后增补教材须先查授权、固定版本、人工校核并补充中文检索词。R与应用统计材料不受此包影响。
