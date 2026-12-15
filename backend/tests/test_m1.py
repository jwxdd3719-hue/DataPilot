"""M1 测试：上传/画像/预览/删除（AC-23/24/25、编码、多 sheet、大小限制、R7 软删）。"""
import io
import time

import pandas as pd

from tests.conftest import auth_header

ALICE = "alice@example.com"
BOB = "bob@example.com"


def _make_project(client, token: str) -> str:
    return client.post(
        "/api/projects", headers=auth_header(token), json={"name": "M1测试"}
    ).json()["id"]


def _upload(client, token: str, pid: str, content: bytes, filename: str):
    return client.post(
        f"/api/projects/{pid}/datasets",
        headers=auth_header(token),
        files={"file": (filename, content, "text/csv" if filename.endswith("csv") else
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )


def _wait_ready(client, token: str, pid: str, ds_id: str, timeout_s: float = 20.0) -> dict:
    """轮询直到画像完成（后台线程），返回数据集详情。"""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        r = client.get(f"/api/datasets/{ds_id}", headers=auth_header(token))
        assert r.status_code == 200, r.text
        if r.json()["status"] in ("ready", "failed"):
            return r.json()
        time.sleep(0.2)
    raise AssertionError("画像超时未完成")


# ---------- AC-23：上传 CSV 正确解析 + 预览 ----------
def test_ac23_upload_csv_preview(client, user_tokens):
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    csv_data = (
        "order_id,region,amount\n"
        "O1,华东,100.5\n"
        "O2,华北,200\n"
        "O3,华南,\n"
    ).encode("utf-8")
    r = _upload(client, token, pid, csv_data, "orders.csv")
    assert r.status_code == 201, r.text
    ds = r.json()["datasets"][0]
    assert ds["name"] == "orders"
    assert ds["status"] == "processing"

    detail = _wait_ready(client, token, pid, ds["id"])
    assert detail["status"] == "ready", detail
    assert detail["row_count"] == 3
    assert detail["format"] == "csv"
    assert detail["columns"]["names"] == ["order_id", "region", "amount"]

    # 预览分页
    r = client.get(
        f"/api/datasets/{ds['id']}/preview?page=1&page_size=2", headers=auth_header(token)
    )
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 3 and len(body["rows"]) == 2 and body["columns"] == [
        "order_id", "region", "amount"
    ]
    # AC-24 数据：amount 第三行为 null
    r = client.get(
        f"/api/datasets/{ds['id']}/preview?page=2&page_size=2", headers=auth_header(token)
    )
    assert r.json()["rows"][0]["amount"] is None
    assert r.json()["rows"][0]["order_id"] == "O3"


# ---------- AC-24：缺失值识别 ----------
def test_ac24_missing_values_detected(client, user_tokens):
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    csv_data = (
        "a,b,c\n1,,x\n2,5,\n3,6,y\n,7,z\n"
    ).encode("utf-8")
    ds = _upload(client, token, pid, csv_data, "missing.csv").json()["datasets"][0]
    detail = _wait_ready(client, token, pid, ds["id"])
    assert detail["status"] == "ready"
    cols = {c["name"]: c for c in detail["profile"]["columns"]}
    assert cols["a"]["missing_count"] == 1
    assert cols["b"]["missing_count"] == 1
    assert cols["c"]["missing_count"] == 1
    assert abs(cols["b"]["missing_rate"] - 0.25) < 1e-6
    # 本数据集缺失率均 <50%，不应出现缺失率警告
    assert not any("缺失率" in w for w in detail["profile"]["warnings"])


# ---------- AC-25：重复行识别 ----------
def test_ac25_full_row_duplicates_detected(client, user_tokens):
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    csv_data = (
        "id,city,sales\n1,北京,10\n1,北京,10\n1,北京,10\n2,上海,20\n"
    ).encode("utf-8")
    ds = _upload(client, token, pid, csv_data, "dup.csv").json()["datasets"][0]
    detail = _wait_ready(client, token, pid, ds["id"])
    assert detail["status"] == "ready"
    assert detail["profile"]["full_row_duplicates"] == 2
    assert any("完全重复" in w for w in detail["profile"]["warnings"])
    assert len(detail["profile"]["duplicate_example_row_ids"]) >= 1


# ---------- 编码：UTF-8 BOM 与 GBK ----------
def test_upload_gbk_encoded_csv(client, user_tokens):
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    csv_data = "地区,销售额\n华东,100\n华北,200\n".encode("gbk")
    ds = _upload(client, token, pid, csv_data, "gbk.csv").json()["datasets"][0]
    detail = _wait_ready(client, token, pid, ds["id"])
    assert detail["status"] == "ready"
    assert detail["columns"]["names"] == ["地区", "销售额"]
    r = client.get(f"/api/datasets/{ds['id']}/preview", headers=auth_header(token))
    assert r.json()["rows"][0]["地区"] == "华东"


def test_upload_bom_csv(client, user_tokens):
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    csv_data = "col,val\nx,1\n".encode("utf-8-sig")
    ds = _upload(client, token, pid, csv_data, "bom.csv").json()["datasets"][0]
    detail = _wait_ready(client, token, pid, ds["id"])
    assert detail["columns"]["names"] == ["col", "val"]


# ---------- XLSX 多 sheet ----------
def test_upload_xlsx_multi_sheet(client, user_tokens):
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf) as w:
        pd.DataFrame({"a": [1, 2]}).to_excel(w, sheet_name="Sheet1", index=False)
        pd.DataFrame({"b": ["x"]}).to_excel(w, sheet_name="数据表2", index=False)
        pd.DataFrame({}).to_excel(w, sheet_name="空表", index=False)  # 应跳过
    r = _upload(client, token, pid, buf.getvalue(), "multi.xlsx")
    assert r.status_code == 201, r.text
    body = r.json()
    names = sorted(d["name"] for d in body["datasets"])
    assert names == ["multi_Sheet1", "multi_数据表2"]
    assert body["skipped_sheets"] == ["空表"]
    for d in body["datasets"]:
        detail = _wait_ready(client, token, pid, d["id"])
        assert detail["status"] == "ready"
        assert detail["format"] == "xlsx"


# ---------- 大小限制（§7.3：MAX_UPLOAD_MB）----------
def test_upload_too_large(client, user_tokens, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "max_upload_mb", 0.001)
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    r = _upload(client, token, pid, b"a,b\n1,2\n" * 300, "big.csv")
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "UPLOAD_TOO_LARGE"


def test_upload_bad_extension(client, user_tokens):
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    r = _upload(client, token, pid, b"hello", "note.txt")
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "VALIDATION"


# ---------- 预览未就绪 ----------
def test_preview_before_ready(client, user_tokens):
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    csv_data = b"a\n1\n"
    ds = _upload(client, token, pid, csv_data, "small.csv").json()["datasets"][0]
    r = client.get(f"/api/datasets/{ds['id']}/preview", headers=auth_header(token))
    # 可能已完成（小文件），只验证两种合法状态
    assert r.status_code in (200, 400)


# ---------- 删除（R7 预留）----------
def test_delete_dataset_soft(client, user_tokens):
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    ds = _upload(client, token, pid, b"a,b\n1,2\n", "del.csv").json()["datasets"][0]
    _wait_ready(client, token, pid, ds["id"])
    r = client.delete(f"/api/datasets/{ds['id']}", headers=auth_header(token))
    assert r.status_code == 204
    detail = client.get(f"/api/datasets/{ds['id']}", headers=auth_header(token)).json()
    assert detail["status"] == "deleted"


# ---------- 跨用户（AC-34 延伸）----------
def test_dataset_cross_user_denied(client, user_tokens):
    ta = user_tokens[ALICE]
    tb = user_tokens[BOB]
    pid = _make_project(client, ta)
    ds = _upload(client, ta, pid, b"a,b\n1,2\n", "mine.csv").json()["datasets"][0]
    assert client.get(f"/api/datasets/{ds['id']}", headers=auth_header(tb)).status_code == 404
    assert (
        client.delete(f"/api/datasets/{ds['id']}", headers=auth_header(tb)).status_code == 404
    )


# ---------- 类型推断（profiler 单元级）----------
def test_type_inference_and_parquet_roundtrip(client, user_tokens):
    token = user_tokens[ALICE]
    pid = _make_project(client, token)
    csv_data = (
        "id,date,score,flag\n"
        "1,2026-01-01,89.5,是\n"
        "2,2026-01-02,90,否\n"
        "3,2026-01-03,78.5,是\n"
    ).encode("utf-8")
    ds = _upload(client, token, pid, csv_data, "types.csv").json()["datasets"][0]
    detail = _wait_ready(client, token, pid, ds["id"])
    cols = {c["name"]: c for c in detail["profile"]["columns"]}
    assert cols["id"]["type"] == "numeric"
    assert cols["date"]["type"] == "date"
    assert cols["score"]["type"] == "numeric"
    assert cols["flag"]["type"] == "boolean"
    assert cols["score"]["mean"] is not None
    # 数值统计
    assert abs(cols["score"]["mean"] - (89.5 + 90 + 78.5) / 3) < 1e-6
    assert cols["score"]["min"] == 78.5
