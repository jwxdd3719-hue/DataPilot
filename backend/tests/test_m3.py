"""M3 测试：R 执行环境（AC-16/17/18/21/28/31 + 契约校验 + 行号报告）。

依赖真实 Rscript（本机已装）——测试标记为需要 R；R 不在 PATH 时跳过。
"""
import json
import shutil
import time

import pytest

from tests.conftest import auth_header

ALICE = "alice@example.com"

R_MISSING = shutil.which("Rscript") is None

pytestmark = pytest.mark.skipif(R_MISSING, reason="Rscript not on PATH")

SALES_CSV = (
    "region,customer_id,amount\n"
    "华东,C1,25\n华东,C2,28\n华东,C3,24\n华东,C4,30\n华东,C5,27\n"
    "华北,C1,20\n华北,C2,22\n华北,C3,19\n华北,C4,21\n华北,C5,23\n"
    "华南,C1,35\n华南,C2,32\n华南,C3,36\n华南,C4,33\n华南,C5,31\n"
).encode("utf-8")

# 与 §7.2 第 7 条约定一致的合法 R 脚本模板（__DEP__ 为因变量占位符）。
# 已在真实 R 4.5.2 + harness.R 下验证通过（F=46.192, p=2.3e-06）。
GOOD_R = r'''
suppressMessages({library(car); library(ggplot2)})
DEP <- "__DEP__"
result <- list()
result$method <- "one-way ANOVA"
result$inputs <- list(dependent = DEP, group = "region", n = nrow(data), groups = as.character(sort(unique(data$region))))
fit <- aov(data[[DEP]] ~ region, data = data)
s <- summary(fit)[[1]]
result$statistics <- list(F = s[[4]][1], df_between = s[[1]][1], df_within = s[[1]][2], p_value = s[[5]][1])
sw <- shapiro.test(residuals(fit))
lv <- car::leveneTest(data[[DEP]] ~ region, data = data)
result$diagnostics <- list(
  list(name = "Shapiro-Wilk 残差正态性", statistic = unname(sw$statistic), p_value = sw$p.value, passed = sw$p.value > 0.05),
  list(name = "Levene 方差齐性", statistic = lv[1, "F value"], p_value = lv[1, "Pr(>F)"], passed = lv[1, "Pr(>F)"] > 0.05)
)
result$posthoc <- list()
agg <- aggregate(data[[DEP]] ~ region, data = data, FUN = function(x) c(n = length(x), mean = mean(x), sd = sd(x)))
colnames(agg)[2] <- "vals"
result$tables <- list(list(name = "分组描述统计", columns = c("region", "n", "mean", "sd"),
  rows = lapply(seq_len(nrow(agg)), function(i) c(agg$region[i], agg$vals[i, 1], round(agg$vals[i, 2], 2), round(agg$vals[i, 3], 2)))))
result$narrative <- sprintf("ANOVA F=%.2f, p=%.4f。", s[[4]][1], s[[5]][1])
result$charts <- "chart_region_boxplot.png"
p <- ggplot(data, aes(x = region, y = .data[[DEP]], fill = region)) + geom_boxplot() + theme_minimal()
ggsave("outputs/chart_region_boxplot.png", p, width = 8, height = 5, dpi = 150)
jsonlite::write_json(result, "outputs/result.json", auto_unbox = TRUE, na = "null")
'''

GOOD_R_HANDOFF = GOOD_R.replace("__DEP__", "total_sales")  # SQL 交接产物形态（列 total_sales）
GOOD_R_DIRECT = GOOD_R.replace("__DEP__", "amount")          # 直连数据集形态（列 amount）


def _make_project(client, token):
    return client.post("/api/projects", headers=auth_header(token), json={"name": "M3测试"}).json()["id"]


def _upload(client, token, pid):
    r = client.post(f"/api/projects/{pid}/datasets", headers=auth_header(token),
                    files={"file": ("m3.csv", SALES_CSV, "text/csv")})
    ds_id = r.json()["datasets"][0]["id"]
    deadline = time.time() + 20
    while time.time() < deadline:
        d = client.get(f"/api/datasets/{ds_id}", headers=auth_header(token)).json()
        if d["status"] in ("ready", "failed"):
            return ds_id
        time.sleep(0.2)
    raise AssertionError("画像超时")


def _save_r(client, token, pid, code):
    return client.post(f"/api/projects/{pid}/code/r", headers=auth_header(token),
                       json={"content": code}).json()


def _run(client, token, vid):
    return client.post(f"/api/code-versions/{vid}/execute", headers=auth_header(token)).json()


def _latest_detail(client, token, eid):
    d = client.get(f"/api/executions/{eid}", headers=auth_header(token)).json()
    deadline = time.time() + 30
    while d["status"] == "running" and time.time() < deadline:
        time.sleep(0.3)
        d = client.get(f"/api/executions/{eid}", headers=auth_header(token)).json()
    return d


# ---------- AC-28：真实计算（非模型虚构） ----------
def test_ac28_real_r_execution(client, user_tokens):
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    _upload(client, token, pid)
    v = _save_r(client, token, pid, GOOD_R_DIRECT)
    e = _run(client, token, v["id"])
    assert e["status"] in ("succeeded", "failed"), e
    detail = _latest_detail(client, token, e["execution_id"])
    assert detail["status"] == "succeeded", detail
    # r_result 产物存在且含真实数值
    arts = client.get(f"/api/projects/{pid}/artifacts?kind=r_result",
                      headers=auth_header(token)).json()["items"]
    assert len(arts) == 1
    # 读取产物 result.json（经由 file 接口，走同一 TestClient）
    resp = client.get(f"/api/artifacts/{arts[0]['id']}/file", headers=auth_header(token))
    result = resp.json()
    assert result["method"] == "one-way ANOVA"
    stats = result["statistics"]
    assert 40 < stats["F"] < 52  # 46.19 的真实值区间（数据确定性）
    assert stats["p_value"] < 0.001
    # 诊断项完整（AC-29 数据源）
    assert len(result["diagnostics"]) == 2
    assert all("p_value" in d for d in result["diagnostics"])


# ---------- AC-16/17/18：R 查看/版本/重跑 ----------
def test_ac16_17_18_r_code_flow(client, user_tokens):
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    _upload(client, token, pid)
    v1 = _save_r(client, token, pid, GOOD_R_DIRECT)
    assert v1["version"] == 1
    # AC-16 查看
    cur = client.get(f"/api/projects/{pid}/code/r", headers=auth_header(token)).json()
    assert cur["content"] == GOOD_R_DIRECT
    # AC-18 执行成功
    e = _run(client, token, v1["id"])
    assert e["status"] == "succeeded", e
    # AC-17 修改 → 新版本；AC-28 重跑 → 新 r_result
    v2 = _save_r(client, token, pid, GOOD_R_DIRECT.replace('width = 8', 'width = 7'))
    assert v2["version"] == 2
    e2 = _run(client, token, v2["id"])
    assert e2["status"] == "succeeded"
    arts = client.get(f"/api/projects/{pid}/artifacts?kind=r_result",
                      headers=auth_header(token)).json()["items"]
    assert len(arts) == 2
    assert sorted(a["status"] for a in arts) == ["stale", "valid"]  # 旧报告链失效（R5）


# ---------- AC-22 R 面：错误信息 + 行号 ----------
def test_r_runtime_error_message(client, user_tokens):
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    _upload(client, token, pid)
    bad = GOOD_R_DIRECT.replace(
        "fit <- aov(data[[DEP]] ~ region, data = data)",
        "fit <- aov(nonexistent_col ~ region, data = data)",
    )
    v = _save_r(client, token, pid, bad)
    e = _run(client, token, v["id"])
    detail = _latest_detail(client, token, e["execution_id"])
    assert detail["status"] == "failed"
    assert "nonexistent_col" in detail["error"]["message"]


def test_r_syntax_error_line_number(client, user_tokens):
    """语法错误应报告行号（parse 阶段）。"""
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    _upload(client, token, pid)
    bad = "x <- 1\ny <- function( {"  # 第 2 行语法错误
    v = _save_r(client, token, pid, bad)
    e = _run(client, token, v["id"])
    detail = _latest_detail(client, token, e["execution_id"])
    assert detail["status"] == "failed"
    assert detail["error"]["stage"] == "parse"
    assert detail["error"]["line"] is not None
    assert 1 <= detail["error"]["line"] <= 3


# ---------- 契约校验失败 ----------
def test_r_contract_violation(client, user_tokens):
    """脚本成功执行但未写 result.json → contract 错误指引。"""
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    _upload(client, token, pid)
    v = _save_r(client, token, pid, "x <- 1 + 1\n")
    e = _run(client, token, v["id"])
    detail = _latest_detail(client, token, e["execution_id"])
    assert detail["status"] == "failed"
    assert detail["error"]["stage"] == "contract"
    assert "result.json" in detail["error"]["message"]


# ---------- AC-31 R 面：无限循环超时 ----------
def test_ac31_r_timeout_kills_tree(client, user_tokens, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "r_timeout_seconds", 6)
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    _upload(client, token, pid)
    v = _save_r(client, token, pid, "while (TRUE) { x <- 1 }\n")
    e = _run(client, token, v["id"])
    detail = _latest_detail(client, token, e["execution_id"])
    assert detail["status"] == "timeout", detail
    assert "上限" in detail["error"]["message"]
    # 旧产物不受影响（R5 失败路径语义）


# ---------- SQL→R 交接（AC-27 R 面） ----------
def test_sql_to_r_handoff(client, user_tokens):
    """先执行 SQL 产出 sql_product，R 以交接产物为输入（meta.inputs 记录来源）。"""
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    _upload(client, token, pid)
    # SQL V1：聚合
    sql_v = client.post(f"/api/projects/{pid}/code/sql", headers=auth_header(token),
                        json={"content": "SELECT region, customer_id, SUM(amount) AS total_sales FROM m3 GROUP BY region, customer_id"}).json()
    assert _run(client, token, sql_v["id"])["status"] == "succeeded"
    # R 基于交接产物（total_sales 列来自 SQL 聚合）
    v = _save_r(client, token, pid, GOOD_R_HANDOFF)
    e = _run(client, token, v["id"])
    detail = _latest_detail(client, token, e["execution_id"])
    assert detail["status"] == "succeeded", detail
    arts = client.get(f"/api/projects/{pid}/artifacts?kind=r_result",
                      headers=auth_header(token)).json()["items"]
    r_art = [a for a in arts if a["status"] == "valid"][0]
    assert str(r_art["meta"].get("inputs", [""])[0]).startswith("sql_product:")


# ---------- AC-21 R 面：恢复版本 ----------
def test_ac21_r_restore(client, user_tokens):
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    _upload(client, token, pid)
    v1 = _save_r(client, token, pid, GOOD_R_DIRECT)
    v2 = _save_r(client, token, pid, "x <- 2\n")
    r = client.post(f"/api/code-versions/{v1['id']}/restore", headers=auth_header(token))
    v3 = r.json()
    assert v3["version"] == 3 and v3["source"] == "restore"
    e = _run(client, token, v3["id"])
    assert e["status"] == "succeeded"
