"""内置小例题（人工检查），按主题标签匹配；不接入教材/RAG。"""
EXAMPLES = [
 {"id":"sql-group","tags":["group", "聚合", "窗口"], "topic":"聚合与行粒度", "question":"订单表 orders(region, amount)，如何比较按地区聚合与保留明细的窗口求和？", "explanation":"GROUP BY region 将每个地区合并为一行；SUM(amount) OVER(PARTITION BY region) 在保留订单行的同时附上地区合计。", "code":"SELECT region, SUM(amount) AS total FROM orders GROUP BY region;\n-- 保留每条订单\nSELECT region, amount, SUM(amount) OVER(PARTITION BY region) AS total FROM orders;"},
 {"id":"sql-join","tags":["join","连接","重复"],"topic":"连接与重复行","question":"customers(id) 与 orders(customer_id) 做 LEFT JOIN，为什么客户会出现多行？","explanation":"连接匹配的是记录对。一个客户多笔订单会产生多行；先判断需要客户级还是订单级结果，不能直接用 DISTINCT 掩盖粒度问题。","code":"SELECT c.id, COUNT(o.customer_id) AS order_count FROM customers c LEFT JOIN orders o ON c.id = o.customer_id GROUP BY c.id;"},
 {"id":"sql-filter","tags":["where","having","筛选"],"topic":"筛选发生在哪一步","question":"如何找出平均成绩超过 80 分的班级？","explanation":"WHERE 筛选原始记录，HAVING 筛选分组后的统计结果。","code":"SELECT class, AVG(score) AS mean_score FROM scores GROUP BY class HAVING AVG(score) > 80;"},
 {"id":"r-filter","tags":["r ","dplyr","filter","mutate","报错","object"],"topic":"R 数据处理与列名","question":"数据框 df 有 amount 列，为什么 mean(amout) 会报错？","explanation":"先检查对象与拼写，再确认列的类型和缺失值。列引用与对象查找是不同层级。","code":"names(df)\nstr(df$amount)\nmean(df$amount, na.rm = TRUE)"},
 {"id":"missing","tags":["缺失","异常","清理","na"],"topic":"清理决策","question":"问卷收入有缺失值，能否全部填 0？","explanation":"0 是实际数值，缺失表示未知；先区分未填写、不适用与真实零收入，再评估缺失机制及处理对结论的影响。","code":""},
 {"id":"regression","tags":["回归","预测","成绩","影响","变量"],"topic":"目标与回归模型","question":"研究学习时间与考试表现，应选择什么模型？","explanation":"先确认结果是连续成绩还是及格/不及格，再区分关联解释、预测与因果目标。连续结果可考虑线性回归，二分类可考虑逻辑回归。","code":""},
 {"id":"diagnostics","tags":["假设","诊断","共线","残差","线性"],"topic":"回归诊断","question":"线性回归的高 R² 能否证明模型可靠？","explanation":"不能。还需检查研究设计、残差模式、异常影响点、共线性与样本外验证；预测表现和因果解释是不同目标。","code":""},
 {"id":"significance","tags":["p值","p 值","显著","效应","相关"],"topic":"统计解释","question":"p<0.05 是否意味着效果很大？","explanation":"p 值衡量数据与零假设的相容程度；实际重要性还需效应量、区间和情境判断，不能仅按显著性下结论。","code":""},
]
EXAMPLE_DOMAINS = {
    "sql-group":{"sql"}, "sql-join":{"sql"}, "sql-filter":{"sql"},
    "r-filter":{"r"}, "missing":{"r","statistics"},
    "regression":{"statistics"}, "diagnostics":{"statistics"}, "significance":{"statistics"},
}

def select_example(text,domain=None):
    lowered=text.lower()
    return next((x for x in EXAMPLES
                 if (domain is None or domain in EXAMPLE_DOMAINS.get(x["id"],set()))
                 and any(tag in lowered for tag in x["tags"])), None)
