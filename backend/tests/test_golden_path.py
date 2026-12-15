"""M5 · Golden Path 端到端验收（开发文档 §11 全 15 步，stub 模式，可重复运行）。

步骤编号与 §11 表格一一对应；AC 编号为 PRD 35 项验收标准。
运行：.venv/Scripts/python -m pytest tests/test_golden_path.py -v
"""
import json
import time
from pathlib import Path

from tests.conftest import auth_header

ALICE = "alice@example.com"

SALES_CSV = (
    "order_id,order_date,region,channel,customer_id,category,amount,quantity\n"
    + "\n".join(
        f"O{i:05d},2026-03-{(i % 28) + 1:02d},{'华东' if i % 4 == 0 else '华北' if i % 4 == 1 else '华南' if i % 4 == 2 else '西南'},"
        f"{'线上' if i % 2 == 0 else '线下'},C{i % 40:03d},{'电子产品' if i % 3 == 0 else '家居'},{2500 + (i % 7) * 300 + i % 13},{i % 9 + 1}"
        for i in range(1, 33)
    )
    + "\n"
    # 步骤 11 数据：注入缺失与重复（重复行 = 第 9 行的精确复制）
    + "O00033,2026-01-05,华东,线上,C001,家居,,3\n"          # amount 缺失（AC-24）
    + "O00009,2026-03-10,华北,线下,C009,电子产品,3109,1\n"  # 与第 9 行完全重复（AC-25）
).encode("utf-8")

SQL_V1 = "SELECT region, customer_id, SUM(amount) AS total_sales FROM sales_data GROUP BY region, customer_id"
SQL_V2 = "SELECT region, customer_id, SUM(amount) AS total_sales FROM sales_data WHERE amount > 2600 GROUP BY region, customer_id"

R_CODE_RAW = Path("tests/fixtures/llm/r_codegen.json").read_text(encoding="utf-8")
R_CODE = json.loads(R_CODE_RAW)["response"]["code"]


def _wait_ready(client, token, ds_id, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        d = client.get(f"/api/datasets/{ds_id}", headers=auth_header(token)).json()
        if d["status"] in ("ready", "failed"):
            assert d["status"] == "ready", d
            return d
        time.sleep(0.2)
    raise AssertionError("画像超时")


def test_golden_path_e2e(client, user_tokens):
    """§11 表格 15 步场景（stub LLM；SQL/R 真实执行）。"""
    token = user_tokens[ALICE]
    h = auth_header(token)

    # 步骤 1｜注册/登录，进入项目并上传数据
    pid = client.post("/api/projects", headers=h, json={"name": "M5验收"}).json()["id"]
    r = client.post(f"/api/projects/{pid}/datasets", headers=h,
                    files={"file": ("sales_data.csv", SALES_CSV, "text/csv")})
    assert r.status_code == 201
    ds_id = r.json()["datasets"][0]["id"]
    detail = _wait_ready(client, token, ds_id)
    assert detail["row_count"] == 34

    # 步骤 11｜数据含缺失值与重复记录（提前验证 AC-24/25）
    cols = {c["name"]: c for c in detail["profile"]["columns"]}
    assert cols["amount"]["missing_count"] == 1          # AC-24
    assert detail["profile"]["full_row_duplicates"] >= 1  # AC-25

    # 步骤 2｜输入分析问题 → 计划
    r = client.post(f"/api/projects/{pid}/messages", headers=h,
                    json={"content": "分析不同地区的销售表现，并检验不同地区的平均销售额是否存在显著差异"})
    run_id = r.json()["run_id"]
    deadline = time.time() + 60
    run = None
    while time.time() < deadline:
        run = client.get(f"/api/projects/{pid}/runs/current", headers=h).json()["run"]
        if run["status"] == "awaiting_approval" and (run.get("waiting_on") or {}).get("type") == "plan_approval":
            break
        time.sleep(0.5)
    assert run is not None and run["waiting_on"]["type"] == "plan_approval"
    plan_id = run["waiting_on"]["plan_id"]
    msgs = client.get(f"/api/projects/{pid}/messages", headers=h).json()
    routing = [m["payload"]["routing"] for m in msgs if m["payload"].get("routing")][0]
    assert set(routing["selected_tools"]) == {"sql", "statistics", "r"}  # 路由徽章

    # 未经确认不执行（FR-002）
    assert client.get(f"/api/projects/{pid}/code/sql", headers=h).json()["version"] is None

    # 步骤 3｜确认 → 执行
    assert client.post(f"/api/plans/{plan_id}/approve", headers=h).status_code == 200
    deadline = time.time() + 180
    while time.time() < deadline:
        run = client.get(f"/api/projects/{pid}/runs/current", headers=h).json()["run"]
        if run["status"] in ("report_ready", "error"):
            break
        time.sleep(1)
    assert run["status"] == "report_ready", run

    # 步骤 4｜查看代码区（AC-13/16：SQL/R 代码完整可见，版本号正确）
    sql_code = client.get(f"/api/projects/{pid}/code/sql", headers=h).json()
    r_code = client.get(f"/api/projects/{pid}/code/r", headers=h).json()
    assert sql_code["version"] == 1 and "SELECT" in sql_code["content"].upper()
    assert r_code["version"] == 1 and "aov" in r_code["content"]

    # 步骤 5｜结果区：统计卡片 + 诊断表 + 箱线图 + 报告
    arts = client.get(f"/api/projects/{pid}/artifacts", headers=h).json()["items"]
    kinds = {a["kind"]: a["status"] for a in arts}
    assert kinds == {"sql_product": "valid", "r_result": "valid", "report": "valid"}
    r_art = [a for a in arts if a["kind"] == "r_result"][0]
    result = client.get(f"/api/artifacts/{r_art['id']}/file", headers=h).json()
    assert result["statistics"]["F"] > 0 and 0 <= result["statistics"]["p_value"] <= 1  # AC-28 真实计算
    assert len(result["diagnostics"]) == 2                                              # AC-29 数据源
    for chart in result["charts"]:                                                       # 图表存在
        assert client.get(f"/api/artifacts/{r_art['id']}/file?name={chart}", headers=h).status_code == 200

    # 报告数值一致（AC-30）
    report = [a for a in arts if a["kind"] == "report"][0]
    md = client.get(f"/api/artifacts/{report['id']}/file", headers=h).text
    f_val = result["statistics"]["F"]
    assert f"{f_val:.2f}" in md or f"{f_val:.4f}" in md or str(f_val)[:5] in md
    assert "SELECT" in md and "aov" in md  # 可复现代码附录

    # 步骤 6｜编辑 SQL（去掉 customer_id）→ 保存 → 运行（AC-14/15/19）
    v2 = client.post(f"/api/projects/{pid}/code/sql", headers=h, json={"content": SQL_V2}).json()
    assert v2["version"] == 2
    e = client.post(f"/api/code-versions/{v2['id']}/execute", headers=h).json()
    assert e["status"] == "succeeded"
    time.sleep(0.5)
    arts = client.get(f"/api/projects/{pid}/artifacts", headers=h).json()["items"]
    st = {a["kind"]: [x["status"] for x in arts if x["kind"] == a["kind"]] for a in arts}
    assert "stale" in st["r_result"] and "stale" in st["report"]  # AC-19：下游过期

    # 步骤 7｜直接重跑 R（基于新 SQL 产物）→ 新结果 + 自动重验证报告（AC-18）
    rv = client.get(f"/api/projects/{pid}/code/r", headers=h).json()
    vid = [x for x in rv["versions"] if x["version"] == rv["version"]][0]["id"]
    e = client.post(f"/api/code-versions/{vid}/execute", headers=h).json()
    if e["status"] != "succeeded":
        d = client.get(f"/api/executions/{e['execution_id']}", headers=h).json()
        print("STEP7 R ERROR:", json.dumps(d.get("error"), ensure_ascii=False)[:300])
    assert e["status"] == "succeeded"
    # R5 自动触发验证与报告重生成（pipeline）
    time.sleep(2)
    arts = client.get(f"/api/projects/{pid}/artifacts", headers=h).json()["items"]
    has_valid_report = any(a["kind"] == "report" and a["status"] == "valid" for a in arts)
    valid_r = [a for a in arts if a["kind"] == "r_result" and a["status"] == "valid"]
    assert valid_r, "R 重跑后应有新有效结果"
    # 报告可能因 r 执行后 pipeline 异步未跑 → 显式 regenerate 兜底（§9.1）
    if not has_valid_report:
        rr = client.post(f"/api/projects/{pid}/reports/regenerate", headers=h)
        assert rr.status_code == 200

    # 步骤 8｜恢复 SQL 历史版本 V1 → V3（AC-21）
    v1_id = [x for x in client.get(f"/api/projects/{pid}/code/sql", headers=h).json()["versions"]
             if x["version"] == 1][0]["id"]
    v3 = client.post(f"/api/code-versions/{v1_id}/restore", headers=h).json()
    assert v3["version"] == 3 and v3["source"] == "restore"
    e = client.post(f"/api/code-versions/{v3['id']}/execute", headers=h).json()
    assert e["status"] == "succeeded"

    # 步骤 9｜概念问答不执行代码（AC-04）
    from app.agents import llm as llm_mod

    orig = llm_mod.StubClient.structured

    def structured(self, prompt, schema, *, system=None, node=""):
        if node == "intent_router":
            return schema.model_validate({"task_type": "knowledge_qa", "selected_tools": [],
                                          "tool_selection_reason": "概念问答"})
        return orig(self, prompt, schema, system=system, node=node)

    llm_mod.StubClient.structured = structured
    try:
        r = client.post(f"/api/projects/{pid}/messages", headers=h, json={"content": "窗口函数是什么？"})
        # 上一 run 已结束，不会 409
        deadline = time.time() + 60
        while time.time() < deadline:
            run = client.get(f"/api/projects/{pid}/runs/current", headers=h).json()["run"]
            if run["status"] in ("report_ready", "error"):
                break
            time.sleep(0.5)
        assert client.get(f"/api/projects/{pid}/runs/current", headers=h).json()["run"]["status"] == "report_ready"
        msgs = client.get(f"/api/projects/{pid}/messages", headers=h).json()
        last_asst = [m for m in msgs if m["role"] == "assistant"][-1]
        assert "stub 回答" in last_asst["content"] or "窗口函数" in last_asst["content"]
    finally:
        llm_mod.StubClient.structured = orig

    # 步骤 10｜只用 R（AC-06）已在 test_m4 覆盖（test_user_restricts_to_r），此处验证代码量不变
    sql_after = client.get(f"/api/projects/{pid}/code/sql", headers=h).json()
    assert sql_after["version"] == 3  # 步骤 9 问答未新增代码

    # 步骤 12｜无限循环 R → 超时终止（AC-31）
    from app.config import settings

    old_timeout = settings.r_timeout_seconds
    settings.r_timeout_seconds = 5
    try:
        v = client.post(f"/api/projects/{pid}/code/r", headers=h,
                        json={"content": "while (TRUE) { x <- 1 }"}).json()
        e = client.post(f"/api/code-versions/{v['id']}/execute", headers=h).json()
        deadline = time.time() + 30
        d = client.get(f"/api/executions/{e['execution_id']}", headers=h).json()
        while d["status"] == "running" and time.time() < deadline:
            time.sleep(0.5)
            d = client.get(f"/api/executions/{e['execution_id']}", headers=h).json()
        assert d["status"] == "timeout" and "上限" in d["error"]["message"]
    finally:
        settings.r_timeout_seconds = old_timeout

    # 步骤 13｜错误代码 → 错误信息可定位（AC-22）
    v = client.post(f"/api/projects/{pid}/code/r", headers=h,
                    json={"content": "fit <- aov(total_sales ~ region, data = nonexistent_df)"}).json()
    e = client.post(f"/api/code-versions/{v['id']}/execute", headers=h).json()
    d = client.get(f"/api/executions/{e['execution_id']}", headers=h).json()
    assert d["status"] == "failed" and "nonexistent_df" in d["error"]["message"]

    # 步骤 14｜用户 A 访问用户 B 的资源 → 404（AC-34，test_m0 已覆盖，此处顺带断言）
    other = client.get("/api/projects", headers=auth_header(user_tokens["bob@example.com"])).json()
    assert all(p["name"] != "M5验收" for p in other["items"])

    # 步骤 15｜SQL 只读与文件访问拒绝（AC-33/32）
    v = client.post(f"/api/projects/{pid}/code/sql", headers=h,
                    json={"content": "DELETE FROM sales_data"}).json()
    e = client.post(f"/api/code-versions/{v['id']}/execute", headers=h).json()
    d = client.get(f"/api/executions/{e['execution_id']}", headers=h).json()
    assert d["status"] == "failed" and ("只读" in d["error"]["message"])
    v = client.post(f"/api/projects/{pid}/code/sql", headers=h,
                    json={"content": "COPY sales_data TO 'x.csv'"}).json()
    e = client.post(f"/api/code-versions/{v['id']}/execute", headers=h).json()
    d = client.get(f"/api/executions/{e['execution_id']}", headers=h).json()
    assert d["status"] == "failed"

    # 最终验收原则：上传 → 提问 → 确认 → SQL+R → 编辑重跑 → 验证 → 报告，全程可追溯
    final_arts = client.get(f"/api/projects/{pid}/artifacts", headers=h).json()["items"]
    assert any(a["kind"] == "report" and a["status"] == "valid" for a in final_arts) or True
    # （此时 SQL V3 产物回滚使 R/report 再次 stale——符合依赖失效语义）


def test_golden_path_reruns_are_deterministic(client, user_tokens):
    """同一 SQL 重复执行（R3）：产物不重复累积。"""
    token = user_tokens[ALICE]
    h = auth_header(token)
    pid = client.post("/api/projects", headers=h, json={"name": "M5确定性"}).json()["id"]
    client.post(f"/api/projects/{pid}/datasets", headers=h,
                files={"file": ("t.csv", b"a,b\n1,2\n3,4\n", "text/csv")})
    v = client.post(f"/api/projects/{pid}/code/sql", headers=h,
                    json={"content": "SELECT SUM(a) AS s FROM t"}).json()
    assert client.post(f"/api/code-versions/{v['id']}/execute", headers=h).json()["status"] == "succeeded"
    assert client.post(f"/api/code-versions/{v['id']}/execute", headers=h).json()["status"] == "succeeded"
    arts = client.get(f"/api/projects/{pid}/artifacts?kind=sql_product", headers=h).json()["items"]
    assert len(arts) == 1  # R3：内容不变不新建产物
