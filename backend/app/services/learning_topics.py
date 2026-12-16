"""历史教学文本的保守分类。只返回词表内的标签，不保存原文片段。"""
import re

_PATTERNS = {
    "SQL 窗口函数": r"窗口函数|row_number|dense_rank|\bover\s*\(|partition by",
    "SQL 表连接": r"\bjoin\b|表连接|多表联|连接键|左连接|内连接",
    "SQL 分组聚合": r"group\s+by|\bhaving\b|分组聚合|聚合函数|SQL.{0,8}(分组|聚合)",
    "SQL 子查询": r"子查询|\bexists\b|公用表表达式|\bCTE\b",
    "SQL 空值": r"is\s+(not\s+)?null|coalesce|SQL.{0,8}空值",
    "SQL 日期处理": r"date_trunc|datediff|SQL.{0,6}日期",
    "SQL 筛选": r"\bwhere\b|SQL.{0,8}筛选",
    "SQL 排序": r"order\s+by|SQL.{0,8}排序",
    "R 分组汇总": r"group_by|summari[sz]e|R.{0,6}分组",
    "R 数据清洗": r"mutate|dplyr|tidyr|R.{0,6}清洗",
    "R 索引": r"R.{0,6}索引|向量索引|下标取值",
    "R 数据类型": r"数据框|因子类型|R.{0,6}(类型|向量)|as\.numeric",
    "R 函数": r"R.{0,6}函数|function\s*\(",
    "R 可视化": r"ggplot|R.{0,6}绘图",
    "R 模型公式": r"R.{0,6}公式|\bglm?\s*\(|\blm\s*\(",
    "逻辑回归": r"逻辑回归|logistic|logit|二分类回归",
    "线性回归": r"线性回归|最小二乘",
    "模型诊断": r"残差|共线性|异方差|模型诊断",
    "相关与因果": r"相关.{0,6}因果|因果.{0,6}相关",
    "假设检验": r"假设检验|原假设|零假设|p\s*值|p-value|t检验|卡方检验",
    "置信区间": r"置信区间",
    "概率分布": r"概率分布|正态分布|二项分布",
    "抽样": r"抽样|采样偏差",
    "统计单位": r"统计单位|观察单位|分析单位|观测单位",
    "变量类型": r"变量类型|分类变量|连续变量|定量变量",
    "缺失值处理": r"缺失值|缺失机制|is\.na|na\.rm|na\.omit",
    "描述统计": r"描述统计|中位数|标准差|四分位|均值|方差",
}


_BUSINESS = {
    "sql": {
        "SQL 活跃用户去重": r"日活|月活|周活|活跃用户去重|(?<![a-z])(?:dau|wau|mau|uv)(?![a-z])",
        "SQL 留存分析": r"留存(?:率|分析|用户)?|cohort",
        "SQL 转化漏斗": r"转化漏斗|漏斗转化|漏斗分析|曝光.{0,8}点击.{0,8}(?:下单|支付)",
        "SQL 复购分析": r"复购|再次购买",
    },
    "r": {
        "R 数据关联": r"数据关联|(?:left|right|inner|full|anti|semi)_join\s*\(|merge\s*\(",
        "R 长宽表转换": r"长宽表|宽表转长|长表转宽|pivot_(?:longer|wider)",
        "R 用户分层": r"用户分层|客群划分|RFM",
        "R 指标异动拆解": r"(?:指标|成交额|GMV|转化率).{0,6}(?:异动|拆解|贡献度)",
    },
    "statistics": {
        "指标口径": r"指标口径|(?:点击率|转化率|CTR|GMV|DAU).{0,8}(?:口径|分子|分母)",
        "A/B 实验设计": r"A\s*/?\s*B\s*(?:实验|测试|test)|随机分流|护栏指标",
        "样本量与检验功效": r"样本量(?:估算|计算|与检验功效)|检验功效|统计功效|最小可检测|(?<![a-z])MDE(?![a-z])",
        "分群与辛普森悖论": r"辛普森(?:悖论|佯谬)|simpson.s paradox",
    },
}


def business_skill(text, domain):
    sql = re.search(r"sql|select\s+.+\s+from|count\s*\(\s*distinct", text, re.I)
    r = re.search(r"(?<![a-z0-9_])r(?![a-z0-9_])|dplyr|tidyr|_join\s*\(|pivot_(longer|wider)|merge\s*\(", text, re.I)
    if sql and r:
        return None
    area = "sql" if sql else "r" if r else domain or "statistics"
    matches = [label for label, pattern in _BUSINESS.get(area, {}).items() if re.search(pattern, text, re.I)]
    # 实验是场景时，优先记录明确提出的检验功效等具体问题。
    if len(matches) > 1 and "A/B 实验设计" in matches:
        matches.remove("A/B 实验设计")
    return matches[0] if len(matches) == 1 else None


def classify(*texts, domain=None):
    for text in texts:
        if isinstance(text, str):
            skill = business_skill(text[:500], domain)
            if skill:
                return skill
    for text in texts:
        if not isinstance(text, str):
            continue
        matches = [key for key, pattern in _PATTERNS.items() if re.search(pattern, text[:500], re.I)]
        if len(matches) == 1:
            return matches[0]
    combined = " ".join(t[:500] for t in texts if isinstance(t, str))
    if domain == "sql" and "筛选" in combined:
        return "SQL 筛选"
    if domain == "r":
        if re.search(r"\bNA\b|缺失", combined):
            return "缺失值处理"
        if "分组" in combined:
            return "R 分组汇总"
        if re.search(r"\bfilter\b", combined):
            return "R 数据清洗"
    return None


def verdict(reply):
    # 仅识别开头直接评价整份作答的句子，避免把讲解中的“正确写法”当作答对。
    first = re.split(r"[。！!\n]", (reply or "").replace("*", "").strip(), maxsplit=1)[0]
    if "?" in first or "？" in first:
        return None
    if re.match(r"^(?:你(?:的)?(?:这道题|这题|这次|的)?(?:答案|作答|解法|回答|代码|SQL|写得|做得|答得)?|这道题|这题|答案|回答|解法|代码|SQL)?(?:是|完全|都|基本)?(?:部分正确|不完全正确|只对了一部分)", first):
        return "部分正确"
    if re.match(r"^(?:你(?:的)?(?:答案|作答|解法|回答|代码|SQL)?|这题|答案|回答|解法|代码|SQL)?(?:是|还)?(?:不正确|不对|错误|有误|错了|答错了|写错了)", first):
        return "错误"
    if re.fullmatch(r"(?:你(?:的)?(?:答案|作答|解法|回答|代码|SQL|写得|做得|答得)?|这道题|这题|答案|回答|解法|代码|SQL)?(?:是)?(?:完全|都)?(?:答对了|正确的?|对的|对了|没错)[！!👍✅ ]*", first):
        return "正确"
    return None
