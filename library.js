// Generated from backend/app/services/knowledge.py :: builtin_chunks()
const library = [
  {
    "id": "builtin-sql-group",
    "source_id": "builtin-teaching",
    "title": "DataPilot 内置教学笔记",
    "section": "聚合与行粒度",
    "version": "1.3",
    "domains": [
      "sql"
    ],
    "kind": "example",
    "body": "订单表 orders(region, amount)，如何比较按地区聚合与保留明细的窗口求和？\nGROUP BY region 将每个地区合并为一行；SUM(amount) OVER(PARTITION BY region) 在保留订单行的同时附上地区合计。\nSELECT region, SUM(amount) AS total FROM orders GROUP BY region;\n-- 保留每条订单\nSELECT region, amount, SUM(amount) OVER(PARTITION BY region) AS total FROM orders;",
    "keywords": [
      "group",
      "聚合",
      "窗口"
    ]
  },
  {
    "id": "builtin-sql-join",
    "source_id": "builtin-teaching",
    "title": "DataPilot 内置教学笔记",
    "section": "连接与重复行",
    "version": "1.3",
    "domains": [
      "sql"
    ],
    "kind": "example",
    "body": "customers(id) 与 orders(customer_id) 做 LEFT JOIN，为什么客户会出现多行？\n连接匹配的是记录对。一个客户多笔订单会产生多行；先判断需要客户级还是订单级结果，不能直接用 DISTINCT 掩盖粒度问题。\nSELECT c.id, COUNT(o.customer_id) AS order_count FROM customers c LEFT JOIN orders o ON c.id = o.customer_id GROUP BY c.id;",
    "keywords": [
      "join",
      "连接",
      "重复"
    ]
  },
  {
    "id": "builtin-sql-filter",
    "source_id": "builtin-teaching",
    "title": "DataPilot 内置教学笔记",
    "section": "筛选发生在哪一步",
    "version": "1.3",
    "domains": [
      "sql"
    ],
    "kind": "example",
    "body": "如何找出平均成绩超过 80 分的班级？\nWHERE 筛选原始记录，HAVING 筛选分组后的统计结果。\nSELECT class, AVG(score) AS mean_score FROM scores GROUP BY class HAVING AVG(score) > 80;",
    "keywords": [
      "where",
      "having",
      "筛选"
    ]
  },
  {
    "id": "builtin-r-filter",
    "source_id": "builtin-teaching",
    "title": "DataPilot 内置教学笔记",
    "section": "R 数据处理与列名",
    "version": "1.3",
    "domains": [
      "r"
    ],
    "kind": "example",
    "body": "数据框 df 有 amount 列，为什么 mean(amout) 会报错？\n先检查对象与拼写，再确认列的类型和缺失值。列引用与对象查找是不同层级。\nnames(df)\nstr(df$amount)\nmean(df$amount, na.rm = TRUE)",
    "keywords": [
      "r ",
      "dplyr",
      "filter",
      "mutate",
      "报错",
      "object"
    ]
  },
  {
    "id": "builtin-missing",
    "source_id": "builtin-teaching",
    "title": "DataPilot 内置教学笔记",
    "section": "清理决策",
    "version": "1.3",
    "domains": [
      "r",
      "statistics"
    ],
    "kind": "example",
    "body": "问卷收入有缺失值，能否全部填 0？\n0 是实际数值，缺失表示未知；先区分未填写、不适用与真实零收入，再评估缺失机制及处理对结论的影响。\n",
    "keywords": [
      "缺失",
      "异常",
      "清理",
      "na"
    ]
  },
  {
    "id": "builtin-regression",
    "source_id": "builtin-teaching",
    "title": "DataPilot 内置教学笔记",
    "section": "目标与回归模型",
    "version": "1.3",
    "domains": [
      "statistics"
    ],
    "kind": "example",
    "body": "研究学习时间与考试表现，应选择什么模型？\n先确认结果是连续成绩还是及格/不及格，再区分关联解释、预测与因果目标。连续结果可考虑线性回归，二分类可考虑逻辑回归。\n",
    "keywords": [
      "回归",
      "预测",
      "成绩",
      "影响",
      "变量"
    ]
  },
  {
    "id": "builtin-diagnostics",
    "source_id": "builtin-teaching",
    "title": "DataPilot 内置教学笔记",
    "section": "回归诊断",
    "version": "1.3",
    "domains": [
      "statistics"
    ],
    "kind": "example",
    "body": "线性回归的高 R² 能否证明模型可靠？\n不能。还需检查研究设计、残差模式、异常影响点、共线性与样本外验证；预测表现和因果解释是不同目标。\n",
    "keywords": [
      "假设",
      "诊断",
      "共线",
      "残差",
      "线性"
    ]
  },
  {
    "id": "builtin-significance",
    "source_id": "builtin-teaching",
    "title": "DataPilot 内置教学笔记",
    "section": "统计解释",
    "version": "1.3",
    "domains": [
      "statistics"
    ],
    "kind": "example",
    "body": "p<0.05 是否意味着效果很大？\np 值衡量数据与零假设的相容程度；实际重要性还需效应量、区间和情境判断，不能仅按显著性下结论。\n",
    "keywords": [
      "p值",
      "p 值",
      "显著",
      "效应",
      "相关"
    ]
  },
  {
    "id": "builtin-sql-null",
    "source_id": "builtin-teaching",
    "title": "DataPilot 内置教学笔记",
    "section": "NULL 与计数",
    "version": "1.3",
    "domains": [
      "sql"
    ],
    "kind": "concept",
    "body": "NULL表示未知，不等于0或空字符串。筛选空值用IS NULL而非= NULL。COUNT(*)统计行数；COUNT(column)只统计该列非NULL值。聚合后仍需明确每行代表什么。",
    "keywords": [
      "null",
      "count",
      "空值",
      "计数"
    ]
  },
  {
    "id": "builtin-r-na",
    "source_id": "builtin-teaching",
    "title": "DataPilot 内置教学笔记",
    "section": "NA 与逐元素判断",
    "version": "1.3",
    "domains": [
      "r"
    ],
    "kind": "concept",
    "body": "R中NA表示缺失；is.na(x)逐元素返回与x等长的逻辑向量。x == NA不是判断缺失的正确方式。mean(x)默认不移除NA；mean(x, na.rm=TRUE)在这次计算中移除缺失值，不修改原向量。全为NA时移除后没有有效观测，不能把所得NaN当成平均值0。",
    "keywords": [
      "is.na",
      "na.rm",
      "mean",
      "缺失值",
      "na"
    ]
  },
  {
    "id": "builtin-r-formula",
    "source_id": "builtin-teaching",
    "title": "DataPilot 内置教学笔记",
    "section": "lm 模型公式",
    "version": "1.3",
    "domains": [
      "r"
    ],
    "kind": "concept",
    "body": "lm(y ~ x1 + x2, data=df)中，~左侧是响应变量，右侧是模型项；+表示将两项纳入并相互调整，不把两列数值相加。截距默认存在。x1*x2展开为x1+x2+x1:x2，包含交互项；I(x1+x2)才把数值和当作一个项。这些是写法解释，不代表模型已执行。",
    "keywords": [
      "lm(",
      "公式",
      "formula",
      "加号",
      "回归"
    ]
  },
  {
    "id": "builtin-r-group",
    "source_id": "builtin-teaching",
    "title": "DataPilot 内置教学笔记",
    "section": "dplyr 分组与汇总",
    "version": "1.3",
    "domains": [
      "r"
    ],
    "kind": "concept",
    "body": "dplyr中group_by设置后续操作的分组语义，本身不压缩明细行。summarise适合生成组级汇总；mutate通常保留原有行数并追加或修改列。比较每组一行和每条记录一行后再选择方法，注意结果是否仍保留分组。",
    "keywords": [
      "group_by",
      "summarise",
      "summarize",
      "mutate",
      "分组"
    ]
  },
  {
    "id": "builtin-stats-unit",
    "source_id": "builtin-teaching",
    "title": "DataPilot 内置教学笔记",
    "section": "统计单位与变量角色",
    "version": "1.3",
    "domains": [
      "statistics"
    ],
    "kind": "concept",
    "body": "先明确每行代表学生、订单还是一次测量，再区分结果变量、主要解释变量与协变量。同一人多次测量或学生嵌套班级可能带来相关性，不能直接默认观测独立。是否调整变量应结合研究目标与设计，不能按显著性机械筛选。",
    "keywords": [
      "统计单位",
      "分析单位",
      "重复测量",
      "混杂",
      "变量"
    ]
  },
  {
    "id": "builtin-stats-binary",
    "source_id": "builtin-teaching",
    "title": "DataPilot 内置教学笔记",
    "section": "连续与二分类结局",
    "version": "1.3",
    "domains": [
      "statistics"
    ],
    "kind": "concept",
    "body": "研究连续结局与自变量的条件均值关联可考虑线性回归；研究二分类结局发生概率可考虑逻辑回归。结果变量的类型及研究目标共同决定候选方法。把连续成绩切成及格/不及格会改变研究问题并丢失信息。观察数据中的调整后关联不能自动解释为因果。",
    "keywords": [
      "逻辑回归",
      "logistic",
      "线性回归",
      "二分类",
      "连续"
    ]
  }
]
