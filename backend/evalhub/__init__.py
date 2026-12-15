"""DataPilot 评测中台（evalhub）。

分层与职责：
- registry  用例注册表（backend/evals/cases/*.json，留在 git 里可读可 diff）；
- checks    程序判定的独立检查项，判定结果是乘积语义，任一项不过即不过；
- store     六张评测表的写入与聚合，花费按 model_profile 的表定单价折算；
- importers 旧跑批 results.json 的适配器，用于把历史证据迁进表里并校验口径不漂移；
- runner/report/judge/online 在 P1/P2/P4/P5 分期补齐。

纪律来自 docs/单多Agent对照维护.md 与 docs/教学回答契约与JSON可靠性.md：
协议先于花费冻结、逐格独立会话、失败与中止另存不删、小样本只做方向性结论。
"""
