"""Short, reviewed R demonstrations for the single Agent's teaching prompt."""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Example:
    id: str
    task: str
    code: str
    check: str


EXAMPLES = {
    'empty-column': Example('empty-column', '在可能为零行的字符列 code 表上，新增未知布尔标记。',
        'tag <- function(t) {\n  t$flag <- rep(NA, nrow(t))\n  t\n}',
        '零行输入仍保留 code 和逻辑型 flag 两列。直接赋一个 NA 在空表上会报错。'),
    'empty-filter': Example('empty-filter', '筛选数值列 level 大于 1 的记录，只返回原 key 列。',
        'screen <- function(t) {\n  keep <- !is.na(t$level) & t$level > 1\n  t[keep, "key", drop = FALSE]\n}',
        '若没有匹配行，结果仍是带 key 列和原列类型的零行表。'),
    'keep-empty-group': Example('keep-empty-group', '分批统计有效读数个数，全部读数缺失的批次也保留。',
        'batch_n <- function(t) {\n  keys <- unique(t$batch)\n  n <- vapply(keys, function(k) sum(is.finite(t$reading[t$batch == k])), integer(1))\n  data.frame(batch = keys, n = unname(n))\n}',
        '批次键取自原表。无有效读数的已有批次计数为 0，空输入返回零行。'),
    'missing-total': Example('missing-total', '计算一次盘点的合计。没有记录返回 0，有记录但全未知返回 NA。',
        'inventory_total <- function(x) {\n  if (length(x) == 0L) return(0)\n  if (all(is.na(x))) return(NA_real_)\n  sum(x, na.rm = TRUE)\n}',
        'numeric(0)、c(NA, NA)、c(NA, 4) 分别得到 0、NA、4，先检查长度再检查全部缺失。'),
    'trailing-window': Example('trailing-window', '给已经按时段对齐的计数向量求最近 3 个时段合计。',
        'last_three <- function(x) {\n  if (length(x) < 3L) return(numeric())\n  cs <- c(0, cumsum(x))\n  end <- seq.int(3L, length(x))\n  cs[end + 1L] - cs[end - 2L]\n}',
        '输入 c(2, 0, 5, 1) 返回 c(7, 6)，对应第 3、4 个时段。原表有重复日期或缺日时，先按天汇总并按题意对齐日历，再套窗口。'),
}

_IMPLEMENTATION = re.compile(r'完整.{0,12}(?:代码|函数|实现)|函数名|实现.{0,12}(?:函数|solve)|编程题|(?:怎么|如何|帮我|请).{0,8}(?:写函数|写代码|实现|写一个函数)', re.I)
_ROLLING = re.compile(r'滚动|滑动|rolling|移动(?:平均|总额|窗口)|(?:最近|完整|尾随).{0,10}窗口|最近.{0,8}天合计', re.I)
_EMPTY = re.compile(r'空(?:表|输入|结果|数据框)|零行|0\s*行|无有效记录|没有匹配行')
_MISSING = re.compile(r'缺失|未知|NA|NaN|is\.finite|非有限', re.I)
_GROUP = re.compile(r'分组|按组|每组|各组|所有原始.{0,8}保留|每.{0,8}一行|按.{0,6}(?:批次|小组)|每个.{0,4}(?:组|批次)')


def select_examples(question: str, *, enabled: bool, modules: list[str], action: str,
                    clarification: bool, formula_only: bool) -> tuple[Example, ...]:
    if not enabled or 'r' not in modules or action != 'message' or clarification or formula_only:
        return ()
    if not _IMPLEMENTATION.search(question):
        return ()

    ids = []
    rolling = bool(_ROLLING.search(question))
    if rolling:
        ids.append('trailing-window')
    if _MISSING.search(question):
        if not rolling and re.search(r'全(?:部)?(?:缺失|未知|为\s*NA)|没有.{0,5}(?:订单|记录|匹配)|无(?:订单|匹配)|合计|总额', question, re.I):
            ids.append('missing-total')
        if _GROUP.search(question) and re.search(r'有效|标准化|回归|保留.*组', question):
            ids.append('keep-empty-group')
    if _EMPTY.search(question):
        ids.append('empty-filter' if re.search(r'筛选|过滤|丢弃|(?:只|仅)(?:保留|取)|保留.{0,5}记录', question) else 'empty-column')
    return tuple(EXAMPLES[key] for key in ids[:2])
