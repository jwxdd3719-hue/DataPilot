# DataPilot R 基础学习资料包

16片段：13条基于The Carpentries《R for Reproducible Scientific Analysis》的中文选编导读，3条DataPilot自编公式/拟合对象/因子补充。仅domains=[r]。

## 署名和版本

- 原作者：The Carpentries及课程作者（名单见UPSTREAM-AUTHORS.txt及[固定版本AUTHORS](https://github.com/swcarpentry/r-novice-gapminder/blob/83d7f60d5205228a20edeaada0d9c6c128265a70/AUTHORS)）。© The Carpentries；[原课程](https://swcarpentry.github.io/r-novice-gapminder/)。
- 固定修订：`83d7f60d5205228a20edeaada0d9c6c128265a70`，2026-11-14查阅。source_manifest.json记录所选正文的路径、章节定位、行号与整个上游文本（UTF-8/LF换行归一化）SHA256；行号针对该固定修订。全文源码和课程练习解答不打包入库。
- 教材文字为[CC BY4.0](https://creativecommons.org/licenses/by/4.0/)，代码另有MIT许可，原声明在UPSTREAM-LICENSE.md；完整CC许可见CC-BY-4.0.txt。DataPilot中文改编正文和自编笔记也以CC BY4.0发布，不改变应用代码的许可。没有使用商标、课程徽标或原图，原作者不为本改编背书。
- 不是官方译本。重新编写示例情境，补充逻辑掩码、NULL/NA区别、数据框形状、分组状态（每组一行时默认drop_last；单层分组汇总后无分组）、全缺失均值等边界。适用R4.x基础；`|>`只在说明中作为R>=4.1选项，不要求升级运行时。示例dplyr采用1.x通用写法，`.groups`需>=1.0，pivot_longer需tidyr>=1.0。

## 范围与校核

选入赋值、类型、索引、逻辑筛选、NA、向量化、数据框、select/filter/mutate/group_by/summarise和宽长表语义。剔除安装、文件下载/读写操作、绘图、自动报告、软件工程与课程练习答案；不导入生态学、医疗等应用结论。

公式、lm的na.action与因子编码为自编补充，官方R手册仅用于事实核对和阅读链接，不转译入库。dplyr/tidyr语义另外对照官方reference；只解释代码，不运行、不安装R包、不对学生数据做处理。统计方法选择仍归应用统计子Agent。

## 发布

在backend目录执行：

```powershell
.venv/Scripts/python -m app.services.knowledge knowledge/r_foundations/chunks.json
```

文件包含carpentries-r-novice和datapilot-r4-notes两个来源的完整当前版本。复用既有事务发布、幂等更新、旧片段软失效及历史引用快照。新部署需显式执行，启动自动种入仍仅14条内置笔记；无学生教材上传入口。
