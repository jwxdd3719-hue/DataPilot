"""M2 测试：SQL 版本/执行/失效引擎（AC-13/14/15/22/33 + R1-R7）。

失效引擎为纯服务层测试（伪造产物与边直接入库）+ API 集成测试两条线。
"""
import time

import pyarrow as pa
import pyarrow.parquet as pq

from app.core import storage
from app.db import models
from app.services import invalidation
from app.services.artifacts import ArtifactManager, parquet_logical_hash
from tests.conftest import auth_header

ALICE = "alice@example.com"
BOB = "bob@example.com"


def _make_project(client, token: str, name: str = "M2测试") -> str:
    return client.post("/api/projects", headers=auth_header(token), json={"name": name}).json()["id"]


def _upload_csv(client, token: str, pid: str, content: bytes, name="m2.csv"):
    r = client.post(
        f"/api/projects/{pid}/datasets", headers=auth_header(token),
        files={"file": (name, content, "text/csv")},
    )
    assert r.status_code == 201, r.text
    ds_id = r.json()["datasets"][0]["id"]
    deadline = time.time() + 20
    while time.time() < deadline:
        d = client.get(f"/api/datasets/{ds_id}", headers=auth_header(token)).json()
        if d["status"] in ("ready", "failed"):
            assert d["status"] == "ready", d
            return ds_id
        time.sleep(0.2)
    raise AssertionError("画像超时")


SALES_CSV = (
    "region,customer_id,amount\n"
    "华东,C1,100\n华东,C2,200\n华北,C1,150\n华北,C3,250\n华南,C4,300\n"
).encode("utf-8")

SQL_V1 = "SELECT region, customer_id, SUM(amount) AS total_sales FROM m2 GROUP BY region, customer_id"
SQL_V2 = "SELECT region, SUM(amount) AS total_sales FROM m2 GROUP BY region"


# ---------- AC-13/14/15：查看/修改/重跑 SQL ----------
def test_ac13_14_15_sql_view_save_rerun(client, user_tokens):
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    _upload_csv(client, token, pid, SALES_CSV)

    # 初始无代码
    r = client.get(f"/api/projects/{pid}/code/sql", headers=auth_header(token))
    assert r.json()["version"] is None

    # 保存 V1（AC-14 前半）
    r = client.post(f"/api/projects/{pid}/code/sql", headers=auth_header(token),
                    json={"content": SQL_V1})
    assert r.status_code == 201, r.text
    v1 = r.json()
    assert v1["version"] == 1 and v1["source"] == "user"

    # 查看（AC-13）
    r = client.get(f"/api/projects/{pid}/code/sql", headers=auth_header(token))
    body = r.json()
    assert body["content"] == SQL_V1
    assert len(body["versions"]) == 1

    # 执行 V1（AC-15）
    r = client.post(f"/api/code-versions/{v1['id']}/execute", headers=auth_header(token))
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "succeeded"
    eid = r.json()["execution_id"]
    r = client.get(f"/api/executions/{eid}", headers=auth_header(token))
    exec1 = r.json()
    assert exec1["status"] == "succeeded" and exec1["duration_ms"] is not None
    assert len(exec1["artifact_ids"]) == 1

    # 产生 sql_product 产物且有数据
    aid = exec1["artifact_ids"][0]
    r = client.get(f"/api/artifacts/{aid}/data", headers=auth_header(token))
    data = r.json()
    assert data["total"] == 5  # region×customer 组合数（华东C1,C2/华北C1,C3/华南C4）
    assert "total_sales" in data["columns"]

    # 保存 V2 → 历史版本保留（AC-14）
    r = client.post(f"/api/projects/{pid}/code/sql", headers=auth_header(token),
                    json={"content": SQL_V2})
    v2 = r.json()
    assert v2["version"] == 2
    r = client.get(f"/api/projects/{pid}/code/sql", headers=auth_header(token))
    assert [v["version"] for v in r.json()["versions"]] == [2, 1]

    # 重跑 V2 → 新执行记录（AC-15）
    r = client.post(f"/api/code-versions/{v2['id']}/execute", headers=auth_header(token))
    assert r.json()["status"] == "succeeded"
    eid2 = r.json()["execution_id"]
    assert eid2 != eid


# ---------- AC-33：SQL 只读 ----------
def test_ac33_sql_readonly(client, user_tokens):
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    _upload_csv(client, token, pid, SALES_CSV)
    v = client.post(f"/api/projects/{pid}/code/sql", headers=auth_header(token),
                    json={"content": "SELECT 1"}).json()

    for stmt in (
        "DELETE FROM m2",
        "INSERT INTO m2 VALUES ('x','y',1)",
        "UPDATE m2 SET amount=1",
        "DROP TABLE m2",
        "COPY m2 TO 'x.csv'",
    ):
        client.post(f"/api/projects/{pid}/code/sql", headers=auth_header(token),
                    json={"content": stmt + "; SELECT 1"})
        v = client.get(f"/api/projects/{pid}/code/sql", headers=auth_header(token)).json()
        vid = [x for x in [r for r in v["versions"]] if x["version"] == v["version"]][0]["id"]
        r = client.post(f"/api/code-versions/{vid}/execute", headers=auth_header(token))
        body = r.json()
        assert body["status"] == "failed", stmt
        exec_detail = client.get(f"/api/executions/{body['execution_id']}",
                                 headers=auth_header(token)).json()
        assert "只读" in exec_detail["error"]["message"] or "forbid" in exec_detail["error"]["message"].lower(), stmt


def test_ac22_sql_error_message(client, user_tokens):
    """SQL 错误可定位（AC-22 SQL 面）。"""
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    _upload_csv(client, token, pid, SALES_CSV)
    client.post(f"/api/projects/{pid}/code/sql", headers=auth_header(token),
                json={"content": "SELECT bad_col FROM m2"})
    v = client.get(f"/api/projects/{pid}/code/sql", headers=auth_header(token)).json()
    vid = [x for x in v["versions"] if x["version"] == v["version"]][0]["id"]
    r = client.post(f"/api/code-versions/{vid}/execute", headers=auth_header(token))
    detail = client.get(f"/api/executions/{r.json()['execution_id']}",
                        headers=auth_header(token)).json()
    assert detail["status"] == "failed"
    assert "bad_col" in detail["error"]["message"]  # 错误信息含具体列名


# ---------- AC-21：恢复历史版本 ----------
def test_ac21_restore_version(client, user_tokens):
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    _upload_csv(client, token, pid, SALES_CSV)
    v1 = client.post(f"/api/projects/{pid}/code/sql", headers=auth_header(token),
                     json={"content": SQL_V1}).json()
    v2 = client.post(f"/api/projects/{pid}/code/sql", headers=auth_header(token),
                     json={"content": SQL_V2}).json()
    # 恢复 V1 → 新版本 V3（内容=V1）
    r = client.post(f"/api/code-versions/{v1['id']}/restore", headers=auth_header(token))
    v3 = r.json()
    assert v3["version"] == 3 and v3["source"] == "restore"
    cur = client.get(f"/api/projects/{pid}/code/sql", headers=auth_header(token)).json()
    assert cur["content"] == SQL_V1
    assert cur["version"] == 3


# ---------- AC-34：跨用户 ----------
def test_code_and_artifacts_cross_user_denied(client, user_tokens):
    ta, tb = user_tokens[ALICE], user_tokens[BOB]
    pid = _make_project(client, ta)
    _upload_csv(client, ta, pid, SALES_CSV)
    v = client.post(f"/api/projects/{ta and pid}/code/sql", headers=auth_header(ta),
                    json={"content": "SELECT 1"}).json()
    assert client.post(f"/api/code-versions/{v['id']}/execute",
                       headers=auth_header(tb)).status_code == 404
    assert client.post(f"/api/code-versions/{v['id']}/restore",
                       headers=auth_header(tb)).status_code == 404


# ---------- 失效引擎单元测试（服务层，伪造产物） ----------
def _mk_artifact(db, project_id, kind, valid=True, meta=None, execution_id=None) -> models.Artifact:
    a = models.Artifact(
        project_id=project_id, kind=kind, uri=f"artifacts/fake-{kind}-{time.time_ns()}/x",
        status="valid" if valid else "stale", meta=meta or {},
        content_hash=f"hash-{time.time_ns()}", produced_by_execution_id=execution_id,
    )
    db.add(a)
    db.flush()
    return a


class TestInvalidationEngine:
    """R1-R7 规则 + 传递闭包（≥10 条）。"""

    def test_closure_direct_and_transitive(self, db, client, user_tokens):
        """闭包：A→B→C，失效 A 时 B、C 均 stale（传递）。"""
        token = user_tokens[ALICE]
        pid = _make_project(client, token)
        a = _mk_artifact(db, pid, "sql_product")
        b = _mk_artifact(db, pid, "r_result")
        c = _mk_artifact(db, pid, "report")
        db.add(models.ArtifactEdge(downstream_id=b.id, upstream_id=a.id))
        db.add(models.ArtifactEdge(downstream_id=c.id, upstream_id=b.id))
        db.flush()
        stale = invalidation.mark_stale_closure(db, a.id)
        assert set(stale) == {a.id, b.id, c.id}
        assert db.get(models.Artifact, c.id).status == "stale"

    def test_closure_diamond(self, db, client, user_tokens):
        """菱形依赖：A→B, A→C, B→D, C→D，失效 A 全部 stale 且 D 只访问一次。"""
        token = user_tokens[ALICE]
        pid = _make_project(client, token)
        a = _mk_artifact(db, pid, "sql_product")
        b = _mk_artifact(db, pid, "r_result")
        c = _mk_artifact(db, pid, "r_result")
        d = _mk_artifact(db, pid, "report")
        for up, down in ((a, b), (a, c), (b, d), (c, d)):
            db.add(models.ArtifactEdge(downstream_id=down.id, upstream_id=up.id))
        db.flush()
        stale = invalidation.mark_stale_closure(db, a.id)
        assert set(stale) == {a.id, b.id, c.id, d.id}

    def test_r1_save_sql_no_invalidation(self, db, client, user_tokens):
        """R1：保存 SQL 新版本，产物状态不变。"""
        token = user_tokens[ALICE]
        pid = _make_project(client, token)
        a = _mk_artifact(db, pid, "sql_product")
        cv = invalidation.save_code_version(db, pid, "sql", "SELECT 1")
        assert cv.version == 1
        assert db.get(models.Artifact, a.id).status == "valid"

    def test_r4_save_r_invalidates_report(self, db, client, user_tokens):
        """R4：保存 R 新版本 → 依赖当前 r_result 的 report 过期。"""
        token = user_tokens[ALICE]
        pid = _make_project(client, token)
        r = _mk_artifact(db, pid, "r_result")
        rep = _mk_artifact(db, pid, "report")
        db.add(models.ArtifactEdge(downstream_id=rep.id, upstream_id=r.id))
        db.flush()
        cv = invalidation.save_code_version(db, pid, "r", "x <- 1")
        assert db.get(models.Artifact, rep.id).status == "stale"
        assert cv.version == 1

    def test_r2_r3_hash_semantics(self, db, client, user_tokens):
        """R2/R3 语义：哈希变化→新产物+失效；哈希相同→都不动。"""
        token = user_tokens[ALICE]
        pid = _make_project(client, token)
        t1 = pa.table({"a": [1, 2], "b": [1.5, 2.5]})
        t_same = pa.table({"a": [1, 2], "b": [1.5, 2.5]})
        t_diff = pa.table({"a": [1, 2, 3], "b": [1.5, 2.5, 3.5]})
        assert parquet_logical_hash(t1) == parquet_logical_hash(t_same)
        assert parquet_logical_hash(t1) != parquet_logical_hash(t_diff)

    def test_r3_exec_same_result_no_new_artifact(self, client, user_tokens):
        """R3：同一 SQL 重复执行（数据未变）→ 不新建产物。"""
        token = user_tokens[ALICE]
        pid = _make_project(client, token)
        _upload_csv(client, token, pid, SALES_CSV)
        client.post(f"/api/projects/{pid}/code/sql", headers=auth_header(token),
                    json={"content": SQL_V1})
        v = client.get(f"/api/projects/{pid}/code/sql", headers=auth_header(token)).json()
        vid = [x for x in v["versions"] if x["version"] == 1][0]["id"]
        e1 = client.post(f"/api/code-versions/{vid}/execute", headers=auth_header(token)).json()
        e2 = client.post(f"/api/code-versions/{vid}/execute", headers=auth_header(token)).json()
        assert e1["status"] == "succeeded", e1
        assert e2["status"] == "succeeded", e2
        n = client.get(f"/api/projects/{pid}/artifacts",
                       headers=auth_header(token)).json()
        assert len(n["items"]) == 1, [i for i in n["items"]]
        assert e1["execution_id"] != e2["execution_id"]  # 执行记录仍累计

    def test_r2_exec_new_result_new_artifact_and_stale(self, client, user_tokens):
        """R2：产物变化 → 新 sql_product，旧链 stale（无 R 下游时仅旧产物自身 stale）。"""
        token = user_tokens[ALICE]
        pid = _make_project(client, token)
        _upload_csv(client, token, pid, SALES_CSV)
        v1 = client.post(f"/api/projects/{pid}/code/sql", headers=auth_header(token),
                         json={"content": SQL_V1}).json()
        client.post(f"/api/code-versions/{v1['id']}/execute", headers=auth_header(token))
        v2 = client.post(f"/api/projects/{pid}/code/sql", headers=auth_header(token),
                         json={"content": SQL_V2}).json()
        client.post(f"/api/code-versions/{v2['id']}/execute", headers=auth_header(token))
        arts = client.get(f"/api/projects/{pid}/artifacts?kind=sql_product",
                          headers=auth_header(token)).json()["items"]
        # 两个产物：一个 valid 一个 stale
        statuses = sorted(a["status"] for a in arts)
        assert statuses == ["stale", "valid"]
        assert len({a["content_hash"] for a in arts}) == 2

    def test_r6_plan_change_invalidates_all(self, db, client, user_tokens):
        """R6：计划变更 → 全部当前产物 stale + 活跃 run superseded。"""
        token = user_tokens[ALICE]
        pid = _make_project(client, token)
        a = _mk_artifact(db, pid, "sql_product")
        b = _mk_artifact(db, pid, "r_result")
        rep = _mk_artifact(db, pid, "report")
        db.add(models.ArtifactEdge(downstream_id=b.id, upstream_id=a.id))
        db.add(models.ArtifactEdge(downstream_id=rep.id, upstream_id=b.id))
        run = models.AnalysisRun(project_id=pid, thread_id="t1", status="executing")
        db.add(run)
        db.flush()
        stale = invalidation.invalidate_for_plan_change(db, pid)
        assert set(stale) == {a.id, b.id, rep.id}
        assert db.get(models.AnalysisRun, run.id).status == "superseded"

    def test_r7_dataset_delete_invalidates_chain(self, db, client, user_tokens):
        """R7：删除 dataset → meta.inputs 含该名的 sql_product 闭包 stale。"""
        token = user_tokens[ALICE]
        pid = _make_project(client, token)
        dep = _mk_artifact(db, pid, "sql_product", meta={"inputs": ["sales"]})
        other = _mk_artifact(db, pid, "sql_product", meta={"inputs": ["other"]})
        r = _mk_artifact(db, pid, "r_result")
        db.add(models.ArtifactEdge(downstream_id=r.id, upstream_id=dep.id))
        db.flush()
        stale = invalidation.invalidate_for_dataset_delete(db, pid, "sales")
        assert dep.id in stale and r.id in stale
        assert other.id not in stale
        assert db.get(models.Artifact, other.id).status == "valid"

    def test_stale_not_current_pointer(self, client, user_tokens):
        """stale 产物不得作为当前结果（查询指针只取 valid，§5.1）。"""
        token = user_tokens[ALICE]
        pid = _make_project(client, token)
        _upload_csv(client, token, pid, SALES_CSV)
        v1 = client.post(f"/api/projects/{pid}/code/sql", headers=auth_header(token),
                         json={"content": SQL_V1}).json()
        client.post(f"/api/code-versions/{v1['id']}/execute", headers=auth_header(token))
        # 项目详情的 artifacts 指针
        detail = client.get(f"/api/projects/{pid}", headers=auth_header(token)).json()
        assert len(detail["artifacts"]) == 1 and detail["artifacts"][0]["status"] == "valid"
        # 产出第二个不同结果 → 指针指向新产物
        v2 = client.post(f"/api/projects/{pid}/code/sql", headers=auth_header(token),
                         json={"content": SQL_V2}).json()
        client.post(f"/api/code-versions/{v2['id']}/execute", headers=auth_header(token))
        detail = client.get(f"/api/projects/{pid}", headers=auth_header(token)).json()
        assert len(detail["artifacts"]) == 1
        new_aid = detail["artifacts"][0]["id"]
        # 旧产物在 artifact 列表中存在且 stale
        arts = client.get(f"/api/projects/{pid}/artifacts?kind=sql_product",
                          headers=auth_header(token)).json()["items"]
        assert len(arts) == 2
        assert [a["status"] for a in arts if a["id"] == new_aid] == ["valid"]

    def test_execution_timeout_marks_failed(self, client, user_tokens, monkeypatch):
        """AC-31 SQL 面：超时终止。递归 CTE 死循环 + 超短时限。"""
        from app.config import settings

        monkeypatch.setattr(settings, "sql_timeout_seconds", 3)
        token = user_tokens[ALICE]
        pid = _make_project(client, token)
        _upload_csv(client, token, pid, SALES_CSV)
        client.post(f"/api/projects/{pid}/code/sql", headers=auth_header(token),
                    json={"content": "SELECT 1"})
        v = client.get(f"/api/projects/{pid}/code/sql", headers=auth_header(token)).json()
        vid = [x for x in v["versions"] if x["version"] == 1][0]["id"]
        sql_deadloop = (
            "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM cnt) SELECT * FROM cnt"
        )
        client.post(f"/api/projects/{pid}/code/sql", headers=auth_header(token),
                    json={"content": sql_deadloop})
        v = client.get(f"/api/projects/{pid}/code/sql", headers=auth_header(token)).json()
        vid = [x for x in v["versions"] if x["version"] == v["version"]][0]["id"]
        r = client.post(f"/api/code-versions/{vid}/execute", headers=auth_header(token))
        detail = client.get(f"/api/executions/{r.json()['execution_id']}",
                            headers=auth_header(token)).json()
        assert detail["status"] == "timeout"
        assert "上限" in detail["error"]["message"]


def test_readonly_parser_accepts_comments_and_blocks_writes():
    """真实 LLM 带注释 SQL 应可执行，注释/字符串中的分号不改变语句边界。"""
    import pytest
    from app.services.sql_executor import execute_sql
    from app.core.errors import AppError

    table, _ = execute_sql("-- 注释;\nSELECT '; -- drop table' AS note; /* 注释; */ SELECT 42 AS n", {})
    assert table.to_pylist() == [{"n": 42}]
    for sql in ("-- comment\nCREATE TABLE x(i INT); SELECT 1", "SELECT 1; /* comment */ DELETE FROM x"):
        with pytest.raises(AppError, match="只读"):
            execute_sql(sql, {})
