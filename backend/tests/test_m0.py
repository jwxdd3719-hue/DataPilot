"""M0 测试：认证 / 项目 CRUD / ownership（AC-34）/ health / seed。"""
from datetime import datetime

from sqlalchemy import text

from tests.conftest import auth_header

ALICE = "alice@example.com"
BOB = "bob@example.com"


# ---------- 认证 ----------
def test_register_login_me(client):
    r = client.post(
        "/api/auth/register", json={"email": "carol@example.com", "password": "password123"}
    )
    assert r.status_code == 201, r.text
    token = r.json()["token"]
    assert r.json()["user"]["email"] == "carol@example.com"

    r = client.post("/api/auth/login", json={"email": "carol@example.com", "password": "password123"})
    assert r.status_code == 200 and r.json()["token"]

    r = client.get("/api/auth/me", headers=auth_header(token))
    assert r.status_code == 200 and r.json()["email"] == "carol@example.com"


def test_register_duplicate_email(client):
    client.post("/api/auth/register", json={"email": "dup@example.com", "password": "password123"})
    r = client.post("/api/auth/register", json={"email": "dup@example.com", "password": "password123"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "VALIDATION"


def test_register_short_password(client):
    r = client.post("/api/auth/register", json={"email": "short@example.com", "password": "123"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "VALIDATION"


def test_login_wrong_password(client):
    client.post("/api/auth/register", json={"email": "wrongpw@example.com", "password": "password123"})
    r = client.post("/api/auth/login", json={"email": "wrongpw@example.com", "password": "wrongwrong"})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "AUTH_INVALID"


def test_me_without_token(client):
    r = client.get("/api/auth/me")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "AUTH_INVALID"


# ---------- 项目 CRUD ----------
def test_project_create_list_detail_update(client, user_tokens):
    h = auth_header(user_tokens[ALICE])
    r = client.post("/api/projects", headers=h, json={"name": "我的分析", "description": "测试用"})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    assert r.json()["name"] == "我的分析"

    r = client.get("/api/projects", headers=h)
    assert r.status_code == 200
    assert any(p["id"] == pid for p in r.json()["items"])
    assert all(k in r.json()["items"][0] for k in ("created_at", "updated_at"))

    r = client.get(f"/api/projects/{pid}", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["current_run"] is None  # 尚无 run
    assert isinstance(body["datasets"], list)
    assert isinstance(body["artifacts"], list)
    assert datetime.fromisoformat(body["updated_at"]) >= datetime.fromisoformat(body["created_at"])


def test_project_delete_cascades(client, user_tokens, db):
    h = auth_header(user_tokens[ALICE])
    pid = client.post("/api/projects", headers=h, json={"name": "待删除"}).json()["id"]
    r = client.delete(f"/api/projects/{pid}", headers=h)
    assert r.status_code == 204
    r = client.get(f"/api/projects/{pid}", headers=h)
    assert r.status_code == 404
    # DB 级联验证：projects 无残留
    assert db.execute(text("SELECT count(*) FROM projects WHERE id=:i"), {"i": pid}).scalar() == 0


def test_project_validation_error_format(client, user_tokens):
    """D-011：422 → 400 统一 {error:{code,message}}。"""
    h = auth_header(user_tokens[ALICE])
    r = client.post("/api/projects", headers=h, json={"description": "无名"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "VALIDATION"


# ---------- AC-34：跨用户访问 ----------
def test_ac34_cross_user_access_denied(client, user_tokens):
    """用户 B 访问用户 A 的项目 → 404（不泄露存在性）。"""
    ha = auth_header(user_tokens[ALICE])
    hb = auth_header(user_tokens[BOB])
    pid = client.post("/api/projects", headers=ha, json={"name": "A的私有项目"}).json()["id"]

    assert client.get(f"/api/projects/{pid}", headers=hb).status_code == 404
    assert client.delete(f"/api/projects/{pid}", headers=hb).status_code == 404
    # 属主正常
    assert client.get(f"/api/projects/{pid}", headers=ha).status_code == 200
    # 不存在的项目同样 404（掩蔽）
    assert client.get("/api/projects/00000000-0000-0000-0000-000000000000", headers=hb).status_code == 404


def test_project_list_isolated_between_users(client, user_tokens):
    ha = auth_header(user_tokens[ALICE])
    hb = auth_header(user_tokens[BOB])
    client.post("/api/projects", headers=ha, json={"name": "只在A列表"})
    r = client.get("/api/projects", headers=hb)
    assert r.status_code == 200
    assert all(p["name"] != "只在A列表" for p in r.json()["items"])


# ---------- health / seed ----------
def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["db"] == "ok" and body["llm_mode"] == "stub"


def test_seed_demo_data_present(client):
    """D-003：演示账号可登录，演示项目含 sales_data 数据集。"""
    r = client.post(
        "/api/auth/login",
        json={"email": "demo@datapilot.local", "password": "demo123456"},
    )
    assert r.status_code == 200, r.text
    h = auth_header(r.json()["token"])
    r = client.get("/api/projects", headers=h)
    names = [p["name"] for p in r.json()["items"]]
    assert "销售数据演示项目" in names
    pid = [p["id"] for p in r.json()["items"] if p["name"] == "销售数据演示项目"][0]
    detail = client.get(f"/api/projects/{pid}", headers=h).json()
    ds = [d for d in detail["datasets"] if d["name"] == "sales_data"]
    # M1 起 seed 立即补画像（同步调用 _profile_in_background），登录即 ready
    assert len(ds) == 1
    assert ds[0]["status"] in ("ready", "processing")
    if ds[0]["status"] == "ready":
        assert ds[0]["row_count"] == 600
