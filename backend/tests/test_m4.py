"""M4 测试：LLM 编排与确认闭环（stub 模式全图跑通，AC-01~12）。

stub fitness 注入：不同用例 monkeypatch StubClient 应答，覆盖路由各分支。
"""
import json
import time
from pathlib import Path

import pytest

from tests.conftest import auth_header

ALICE = "alice@example.com"

SALES_CSV = (
    "region,customer_id,amount\n"
    "华东,C1,25\n华东,C2,28\n华东,C3,24\n华东,C4,30\n华东,C5,27\n"
    "华北,C1,20\n华北,C2,22\n华北,C3,19\n华北,C4,21\n华北,C5,23\n"
    "华南,C1,35\n华南,C2,32\n华南,C3,36\n华南,C4,33\n华南,C5,31\n"
).encode("utf-8")

# golden path 计划卡（stub 默认）
PLAN_GOLDEN = {
    "task_understanding": "比较各地区销售额并检验均值差异",
    "research_question": "不同地区的平均销售额是否存在显著差异？",
    "data_sources": [{"dataset_id": "stub", "name": "sales_data", "usage": "全量订单"}],
    "key_variables": [
        {"name": "total_sales", "role": "dependent", "type": "numeric", "description": "总销售额"},
        {"name": "region", "role": "grouping", "type": "categorical", "description": "地区"},
    ],
    "data_processing": "SQL 按 region×customer_id 聚合",
    "tool_routing": {"sql": "聚合", "r": "方差分析与图", "reason": "先整理后推断"},
    "statistical_method": {
        "name": "单因素方差分析", "why": "多水平均值比较",
        "applicability": ["观测独立", "残差正态", "方差齐性"],
        "diagnostics": ["Shapiro-Wilk", "Levene"], "fallback": "Kruskal-Wallis",
    },
    "expected_outputs": ["ANOVA 表", "箱线图"],
    "missing_info": [],
}

R_GOLDEN = Path("tests/fixtures/llm/r_codegen.json").read_text(encoding="utf-8")
R_CODE = json.loads(R_GOLDEN)["response"]["code"]
SQL_CODE = json.loads(Path("tests/fixtures/llm/sql_codegen.json").read_text(encoding="utf-8"))["response"]["code"]


def _setup_project(client, token) -> str:
    pid = client.post("/api/projects", headers=auth_header(token), json={"name": "M4"}).json()["id"]
    r = client.post(f"/api/projects/{pid}/datasets", headers=auth_header(token),
                    files={"file": ("sales_data.csv", SALES_CSV, "text/csv")})
    ds_id = r.json()["datasets"][0]["id"]
    deadline = time.time() + 20
    while time.time() < deadline:
        d = client.get(f"/api/datasets/{ds_id}", headers=auth_header(token)).json()
        if d["status"] in ("ready", "failed"):
            assert d["status"] == "ready"
            break
        time.sleep(0.2)
    return pid


def _send(client, token, pid, content) -> dict:
    r = client.post(f"/api/projects/{pid}/messages", headers=auth_header(token),
                    json={"content": content})
    assert r.status_code == 201, r.text
    return r.json()


def _wait_run(client, token, pid, statuses, timeout=180):
    """轮询 runs/current 与 messages 直到 run 进入指定状态。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = client.get(f"/api/projects/{pid}/runs/current", headers=auth_header(token)).json()
        st = (r.get("run") or {}).get("status")
        if st in statuses:
            return r["run"]
        time.sleep(0.5)
    raise AssertionError(f"run 未进入 {statuses}（当前 {st}）")


def _messages(client, token, pid) -> list[dict]:
    return client.get(f"/api/projects/{pid}/messages", headers=auth_header(token)).json()


# ---------- AC-07/08：计划生成 + 确认后执行 ----------
def test_plan_flow_and_approve(client, user_tokens, monkeypatch):
    token = user_tokens[ALICE]
    pid = _setup_project(client, token)

    out = _send(client, token, pid, "分析不同地区的销售表现，检验平均销售额是否存在显著差异")
    run_id = out["run_id"]

    run = _wait_run(client, token, pid, {"awaiting_approval"}, timeout=60)
    assert run["waiting_on"]["type"] == "plan_approval"
    plan_id = run["waiting_on"]["plan_id"]

    # 消息流包含路由徽章与计划卡引用（§9.2）
    msgs = _messages(client, token, pid)
    assert any(m["role"] == "assistant" and m["payload"].get("plan_id") == plan_id for m in msgs)
    routing = [m["payload"]["routing"] for m in msgs if m["payload"].get("routing")][0]
    assert routing["task_type"] == "data_analysis"
    assert set(routing["selected_tools"]) == {"sql", "statistics", "r"}  # AC-03

    # 未经确认不执行（FR-002）：此刻无代码版本
    code = client.get(f"/api/projects/{pid}/code/sql", headers=auth_header(token)).json()
    assert code["version"] is None

    # AC-08：确认 → 执行 → report_ready
    r = client.post(f"/api/plans/{plan_id}/approve", headers=auth_header(token))
    assert r.status_code == 200, r.text
    run = _wait_run(client, token, pid, {"report_ready", "error"}, timeout=180)
    assert run["status"] == "report_ready", run

    from app.agents.graph import build_graph
    graph = build_graph()
    deadline = time.time() + 20
    while time.time() < deadline:
        snapshot = graph.get_state({"configurable": {"thread_id": run_id}})
        if not snapshot.next:
            break
        time.sleep(0.1)
    assert not snapshot.next
    assert snapshot.values["evaluation"]["passed"]
    assert snapshot.values["result_status"] == "valid"
    assert not any(task.error for task in snapshot.tasks)

    # 产物链：sql_product + r_result + report
    arts = client.get(f"/api/projects/{pid}/artifacts", headers=auth_header(token)).json()["items"]
    kinds = {a["kind"] for a in arts}
    assert kinds == {"sql_product", "r_result", "report"}, kinds
    report = [a for a in arts if a["kind"] == "report"][0]
    assert report["status"] == "valid"

    # 报告数值与 result.json 一致（AC-30 皮层：报告可获取且含方法名）
    resp = client.get(f"/api/artifacts/{report['id']}/file", headers=auth_header(token))
    md = resp.text
    assert "one-way ANOVA" in md or "方差分析" in md  # 方法（R 产物 method 或计划卡）
    assert "研究问题" in md
    assert "不同地区" in md  # 计划卡研究问题（中文渲染验证）
    assert "SELECT region" in md  # SQL 代码附录
    assert "aov" in md  # R 代码附录
    assert "Shapiro-Wilk" in md  # 诊断表


# ---------- AC-09：修改计划重新确认 ----------
def test_modify_plan_requires_reapproval(client, user_tokens, monkeypatch):
    token = user_tokens[ALICE]
    pid = _setup_project(client, token)
    _send(client, token, pid, "检验各地区平均销售额差异")
    run = _wait_run(client, token, pid, {"awaiting_approval"}, timeout=60)
    plan_id = run["waiting_on"]["plan_id"]

    r = client.post(f"/api/plans/{plan_id}/modify", headers=auth_header(token),
                    json={"changes": {"research_question": "各地区销售额分布是否不同？"}})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "awaiting_approval" and body["version"] == 2  # AC-09：v+1

    # 新计划待确认；旧计划 superseded
    plans = client.get(f"/api/projects/{pid}/plans", headers=auth_header(token)).json()
    by_v = {p["version"]: p["status"] for p in plans}
    assert by_v[1] == "superseded" and by_v[2] == "awaiting_approval"


# ---------- AC-10：取消 ----------
def test_cancel_plan_stops_execution(client, user_tokens, monkeypatch):
    token = user_tokens[ALICE]
    pid = _setup_project(client, token)
    _send(client, token, pid, "检验各地区销售额差异")
    run = _wait_run(client, token, pid, {"awaiting_approval"}, timeout=60)
    plan_id = run["waiting_on"]["plan_id"]

    r = client.post(f"/api/plans/{plan_id}/cancel", headers=auth_header(token))
    assert r.status_code == 200 and r.json()["status"] == "cancelled"

    time.sleep(1)
    r2 = client.get(f"/api/projects/{pid}/runs/current", headers=auth_header(token)).json()
    assert r2["run"]["status"] == "cancelled"  # AC-10：不继续执行
    # 无代码产生（未确认就取消）
    code = client.get(f"/api/projects/{pid}/code/sql", headers=auth_header(token)).json()
    assert code["version"] is None


# ---------- AC-04/05：知识问答不执行代码 ----------
def test_knowledge_qa_no_code(client, user_tokens, monkeypatch):
    from app.agents import llm as llm_mod

    # 意图路由 stub：知识问答
    orig_structured = llm_mod.StubClient.structured

    def structured(self, prompt, schema, *, system=None, node=""):
        if node == "intent_router":
            return schema.model_validate({"task_type": "knowledge_qa", "selected_tools": [],
                                          "tool_selection_reason": "概念问答"})
        return orig_structured(self, prompt, schema, system=system, node=node)

    llm_mod.StubClient.structured = structured
    try:
        token = user_tokens[ALICE]
        pid = _setup_project(client, token)
        out = _send(client, token, pid, "窗口函数是什么？")
        run = _wait_run(client, token, pid, {"report_ready"}, timeout=60)
        msgs = _messages(client, token, pid)
        asst = [m for m in msgs if m["role"] == "assistant"]
        assert len(asst) == 1
        assert "窗口函数" in asst[0]["content"]  # 直接文字回答
        # 不出现计划卡（AC-04）
        assert not any(m["payload"].get("plan_id") for m in msgs)
        # 不执行代码
        for lang in ("sql", "r"):
            code = client.get(f"/api/projects/{pid}/code/{lang}", headers=auth_header(token)).json()
            assert code["version"] is None
    finally:
        llm_mod.StubClient.structured = orig_structured


# ---------- AC-06：用户限定只用 R ----------
def test_user_restricts_to_r(client, user_tokens, monkeypatch, tmp_path):
    from app.agents import llm as llm_mod

    orig_structured = llm_mod.StubClient.structured
    orig_chat = llm_mod.StubClient.chat

    r_only_code = R_CODE.replace('DEP <- "total_sales"', 'DEP <- "amount"')

    def structured(self, prompt, schema, *, system=None, node=""):
        if node == "intent_router":
            return schema.model_validate({
                "task_type": "data_analysis", "selected_tools": ["statistics", "r"],
                "tool_selection_reason": "用户限定只使用 R，不调用 SQL（AC-06）",
            })
        if node == "plan_generator":
            d = json.loads(json.dumps(PLAN_GOLDEN))
            d["data_processing"] = "直接在数据集上使用 R（不经 SQL）"
            d["key_variables"][0]["name"] = "amount"
            return schema.model_validate(d)
        if node == "sql_codegen":
            raise AssertionError("AC-06：不应调用 SQL codegen")
        if node == "r_codegen":
            return schema.model_validate({"code": r_only_code, "explanation": "只用 R"})
        return orig_structured(self, prompt, schema, system=system, node=node)

    llm_mod.StubClient.structured = structured
    try:
        token = user_tokens[ALICE]
        pid = _setup_project(client, token)
        _send(client, token, pid, "只用 R 对 amount 做各地区均值差异检验")
        run = _wait_run(client, token, pid, {"awaiting_approval"}, timeout=60)
        plan_id = run["waiting_on"]["plan_id"]

        # 路由徽章不含 sql（AC-06 + 理由记录）
        msgs = _messages(client, token, pid)
        routing = [m["payload"]["routing"] for m in msgs if m["payload"].get("routing")][0]
        assert "sql" not in routing["selected_tools"]
        assert "R" in routing["reason"] or "r" in routing["reason"].lower()

        client.post(f"/api/plans/{plan_id}/approve", headers=auth_header(token))
        run = _wait_run(client, token, pid, {"report_ready", "error"}, timeout=180)
        assert run["status"] == "report_ready", run
        # 无 SQL 代码与产物
        code = client.get(f"/api/projects/{pid}/code/sql", headers=auth_header(token)).json()
        assert code["version"] is None
        arts = client.get(f"/api/projects/{pid}/artifacts", headers=auth_header(token)).json()["items"]
        assert not any(a["kind"] == "sql_product" for a in arts)
    finally:
        llm_mod.StubClient.structured = orig_structured


# ---------- AC-11：关键信息不明主动问 ----------
def test_clarify_question_flow(client, user_tokens, monkeypatch):
    from app.agents import llm as llm_mod

    orig_structured = llm_mod.StubClient.structured
    state = {"asked": False}

    def structured(self, prompt, schema, *, system=None, node=""):
        if node == "plan_generator":
            if not state["asked"]:
                state["asked"] = True
                d = json.loads(json.dumps(PLAN_GOLDEN))
                d["missing_info"] = ["研究使用的因变量是订单金额还是客户汇总销售额？"]
                return schema.model_validate(d)
            # 回答后：完整计划
            return schema.model_validate(PLAN_GOLDEN)
        return orig_structured(self, prompt, schema, system=system, node=node)

    llm_mod.StubClient.structured = structured
    try:
        token = user_tokens[ALICE]
        pid = _setup_project(client, token)
        _send(client, token, pid, "帮我分析销售数据")
        run = _wait_run(client, token, pid, {"awaiting_approval"}, timeout=60)
        assert run["waiting_on"]["type"] == "clarify"  # AC-11：主动问询
        assert "因变量" in run["waiting_on"]["question"]

        # 用户回答 → resume → 计划
        out = _send(client, token, pid, "用客户汇总销售额")
        run = _wait_run(client, token, pid, {"awaiting_approval"}, timeout=90)
        assert run["waiting_on"]["type"] == "plan_approval"  # 重新规划完成
    finally:
        llm_mod.StubClient.structured = orig_structured


# ---------- 并发保护（§5.1：一个活跃 run） ----------
def test_run_conflict_409(client, user_tokens, monkeypatch):
    token = user_tokens[ALICE]
    pid = _setup_project(client, token)
    _send(client, token, pid, "检验各地区差异")
    _wait_run(client, token, pid, {"awaiting_approval"}, timeout=60)
    r = client.post(f"/api/projects/{pid}/messages", headers=auth_header(token),
                    json={"content": "再跑一个任务"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "RUN_CONFLICT"


# ---------- D-040：历史失败执行不拉低新 run 评估 ----------
def test_stale_failed_execution_does_not_poison_evaluation(client, user_tokens, monkeypatch):
    """背景：M4 提交前旧代码崩溃留下 error run + 一条历史 failed 执行后，
    修复产物链重新跑成功，但 evaluate 曾把最近 10 次执行都算进来 → 新 run 永远 error。

    D-040 后：评估对象 = 当前 valid 产物链对应的执行。历史失败（不在链上）不影响。
    场景顺序与真实事故一致：先有失败尝试，再有成功链。
    """
    token = user_tokens[ALICE]
    h = auth_header(token)
    pid = _setup_project(client, token)

    # 1) 先制造一条历史失败执行（坏 R 代码 → failed；不产生任何 valid 产物）
    v = client.post(f"/api/projects/{pid}/code/r", headers=h,
                    json={"content": "fit <- aov(amount ~ region, data = nonexistent_df)"}).json()
    e = client.post(f"/api/code-versions/{v['id']}/execute", headers=h).json()
    d = client.get(f"/api/executions/{e['execution_id']}", headers=h).json()
    assert d["status"] == "failed"

    # 2) 再完整跑一轮成功（产物链 valid；图的 R 代码为新版本）
    _send(client, token, pid, "检验各地区平均销售额差异")
    run = _wait_run(client, token, pid, {"awaiting_approval"}, timeout=60)
    plan_id = run["waiting_on"]["plan_id"]
    client.post(f"/api/plans/{plan_id}/approve", headers=h)
    run = _wait_run(client, token, pid, {"report_ready", "error"}, timeout=180)
    assert run["status"] == "report_ready"

    # 3) 直接检验 evaluate_execution_set：失败执行不在 valid 链上 → 评估仍通过
    from app.db.base import SessionLocal
    from app.services.pipeline import evaluate_execution_set

    with SessionLocal() as db:
        verdict = evaluate_execution_set(db, pid, plan_id)
        assert verdict.passed, [i.message for i in verdict.issues]
        assert not any("执行未成功" in i.message for i in verdict.issues)

        # 当前链上的失败仍必须拦截，不能因忽略历史失败而漏报。
        from app.db import models
        from app.services.artifacts import ArtifactManager

        current = ArtifactManager(db).current_valid(pid, "r_result")
        # 展示接口复用报告归一层，保留原始下载并处理真实 LLM 的对象 method。
        from app.core import storage

        path = storage.abspath(current.uri)
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["method"] = {"name": "单因素方差分析"}
        path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        shown = client.get(f"/api/artifacts/{current.id}/file?normalized=true", headers=h)
        assert shown.status_code == 200
        assert shown.json()["method"] == "单因素方差分析"
        assert isinstance(shown.json()["diagnostics"], list)
        original = client.get(f"/api/artifacts/{current.id}/file", headers=h).json()
        assert original["method"] == raw["method"]

        execution = db.get(models.Execution, current.produced_by_execution_id)
        execution.status = "failed"
        db.flush()
        verdict = evaluate_execution_set(db, pid, plan_id)
        assert not verdict.passed
        assert any("当前产物链" in i.message for i in verdict.issues)
        execution.status = "succeeded"
        db.flush()

        # 失效后不能回退到旧结果并宣称验证通过。
        current.status = "stale"
        db.flush()
        verdict = evaluate_execution_set(db, pid, plan_id)
        assert not verdict.passed
        assert any("没有有效的 R 分析结果" in i.message for i in verdict.issues)


# ---------- AC-12：执行中改方法 → R6 失效 ----------
def test_modify_approved_plan_invalidates(client, user_tokens, monkeypatch):
    token = user_tokens[ALICE]
    pid = _setup_project(client, token)
    # 先完整跑一轮（approve）
    _send(client, token, pid, "检验各地区平均销售额差异")
    run = _wait_run(client, token, pid, {"awaiting_approval"}, timeout=60)
    plan_id = run["waiting_on"]["plan_id"]
    client.post(f"/api/plans/{plan_id}/approve", headers=auth_header(token))
    run = _wait_run(client, token, pid, {"report_ready", "error"}, timeout=180)
    assert run["status"] == "report_ready"

    arts_before = client.get(f"/api/projects/{pid}/artifacts", headers=auth_header(token)).json()["items"]
    assert all(a["status"] == "valid" for a in arts_before)

    # AC-12：执行后修改方法 → R6
    r = client.post(f"/api/plans/{plan_id}/modify", headers=auth_header(token),
                    json={"changes": {"statistical_method": {**PLAN_GOLDEN["statistical_method"],
                                                             "name": "Kruskal-Wallis 检验"}}})
    assert r.status_code == 200
    # 旧产物全部 stale
    time.sleep(1)
    arts_after = client.get(f"/api/projects/{pid}/artifacts", headers=auth_header(token)).json()["items"]
    by_id = {a["id"]: a["status"] for a in arts_after}
    for a in arts_before:
        assert by_id[a["id"]] == "stale", f"{a['kind']} 应失效"
    # 旧 run 已是终态（report_ready）则保持，无需 superseded；新计划 v2 待确认
    r2 = client.get(f"/api/projects/{pid}/runs/current", headers=auth_header(token)).json()
    assert r2["run"]["status"] in ("superseded", "awaiting_approval", "report_ready")
    plans = client.get(f"/api/projects/{pid}/plans", headers=auth_header(token)).json()
    assert any(p["status"] == "awaiting_approval" and p["version"] == 2 for p in plans)


def test_sql_failure_stops_graph_before_r(client, user_tokens, monkeypatch):
    """SQL 失败不得继续 R、生成报告或在条件路由处崩溃。"""
    from app.agents.llm import StubClient
    from app.agents.graph import route_after_eval

    original = StubClient.structured
    visited = []
    def structured(self, prompt, schema, *, system=None, node=""):
        visited.append(node)
        if node == "sql_codegen":
            return schema(code="SELECT missing_column FROM sales_data", explanation="失败回归")
        return original(self, prompt, schema, system=system, node=node)
    monkeypatch.setattr(StubClient, "structured", structured)
    token = user_tokens[ALICE]
    h = auth_header(token)
    pid = _setup_project(client, token)
    _send(client, token, pid, "检验各地区平均销售额差异")
    run = _wait_run(client, token, pid, {"awaiting_approval"})
    assert client.post(f"/api/plans/{run['waiting_on']['plan_id']}/approve", headers=h).status_code == 200
    run = _wait_run(client, token, pid, {"error", "report_ready"})
    assert run["status"] == "error" and run["waiting_on"] is None
    assert "r_codegen" not in visited
    assert not client.get(f"/api/projects/{pid}/artifacts", headers=h).json()["items"]
    assert any("执行失败" in msg["content"] for msg in _messages(client, token, pid))
    assert route_after_eval({"execution_status": "failed", "evaluation": {"passed": True}}) == "end_or_report"
    assert route_after_eval({"evaluation": {"passed": False}}) == "end_or_report"


def test_real_nested_result_keeps_tables_and_p_value_precision():
    from app.services.pipeline import _normalize_result

    raw = {"method": "ANOVA", "inputs": {"n_obs": 600, "dependent_variable": "amount", "group_variable": "region"},
           "statistics": {"anova": {"F": 67.3817, "p_value": 0},
                          "descriptive": [{"region": "华东", "n": 83, "mean": 2592.2459}],
                          "shapiro_wilk": [{"region": "华东", "W": 0.9864, "p_value": 0.5367}]},
           "diagnostics": {"rule": "已完成诊断"}, "tables": None, "charts": []}
    result = _normalize_result(raw)
    assert result["inputs"]["n"] == 600
    assert result["inputs"]["group"] == "region"
    assert result["statistics"]["p_value"].startswith("<0.001")
    assert {t["name"] for t in result["tables"]} == {"descriptive", "shapiro_wilk"}
    assert result["tables"][0]["rows"][0] == ["华东", 83, 2592.2459]
    assert result["diagnostics"][0]["note"] == "已完成诊断"
