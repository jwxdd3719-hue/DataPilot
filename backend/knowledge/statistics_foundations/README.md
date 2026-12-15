# DataPilot 统计学习资料包

16片段：15条参考开放教材《OpenIntro Statistics》第4版的中文选编导读，1条DataPilot自编清理思路。仅domains=[statistics]，不加入R/SQL检索。

## 原作、改编与授权

- 原作：David Diez、Mine Çetinkaya-Rundel、Christopher D Barr，OpenIntro Statistics，Fourth Edition，©2019，原作与资源见https://www.openintro.org/book/os/ 。教材版权页和作者页已核对。
- 固定源码修订：`fee25091fb24e89c36296fd67c48c1fcf7a93b6e`，2026-11-14查阅。章节正文为ch_intro_to_data、ch_summarizing_data、ch_foundations_for_inf、ch_inference_for_means、ch_regr_simple_linear、ch_regr_mult_and_log下的主章节文件；不是同名子节练习文件。source_manifest.json记录具体定位与上游文本SHA256（UTF-8/LF换行归一化），不捏造页码。
- 原作许可[CC BY-SA3.0](https://creativecommons.org/licenses/by-sa/3.0/)，原作者说明见[固定版LICENSE](https://github.com/OpenIntroStat/openintro-statistics/blob/fee25091fb24e89c36296fd67c48c1fcf7a93b6e/LICENSE.md)，另保存UPSTREAM-LICENSE.md与完整CC-BY-SA-3.0.txt。
- 改编标题为“DataPilot 统计学习导读”，2026-11-14中文选编与自编情境，不是原书完整翻译，也不是OpenIntro产品或背书。15条改编正文沿用CC BY-SA3.0。自编清理片段独立采用CC BY4.0（CC-BY-4.0.txt）。授权范围不改变应用代码许可。未使用原书封面、商标、图像、教师专属资源或章末解答。

## 教学边界与编辑原则

涵盖统计单位/变量、设计与抽样、描述统计、置信区间/p值、配对、基础线性/多元/逻辑回归、诊断与影响点、混杂和清理检查。不要把教材数值、学生/贷款等示例对象继承为用户事实。无数据时不生成系数、p值、R²或诊断结论。

对入门式表述作条件限定：正态性针对误差与常规小样本推断，并非全部原始变量必须正态；95%置信水平按重复构造解释；p值不是原假设为真概率；OR不是RR；观察关联不自动因果；变量选择不机械按单因素p值；不导入原书逐步筛选教程。缺失机制不能凭观测分布证实。没有增加高级建模、因果发现、时间序列、自动检验、拟合、绘图、文件上传或联网Agent。

## 发布

在backend目录执行：

```powershell
.venv/Scripts/python -m app.services.knowledge knowledge/statistics_foundations/chunks.json
```

包括openintro-statistics4-curated与datapilot-statistics-notes两个来源的完整版本。使用既有后台发布事务；重复发布幂等，旧片段软失效，历史引用快照保持。新部署需显式执行；启动仍只自动种入内置笔记。
