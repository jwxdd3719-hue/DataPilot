"""V1.5.0 多会话回归：会话隔离、自动命名、置顶/归档/删除、账号级串行与迁移幂等、题图随删除清零。"""
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, select, text

from app.db import models as m
from app.db.base import SessionLocal
from app.db.migrate_v15 import migrate
from tests.test_conversation import scene, wait  # noqa: F401  scene 提供 StubClient 桩与教学模式
from tests.test_learning import png


def session(client, h, title=None):
    r = client.post("/api/learning/conversations", headers=h, json={} if title is None else {"title": title})
    assert r.status_code == 201
    return r.json()["id"]


def send_in(client, cid, h, text_message="SQL 聚合怎么算", action="message", **extra):
    return client.post(
        f"/api/learning/conversations/{cid}/turns",
        headers=h,
        json={"client_id": str(uuid.uuid4()), "text": text_message, "action": action, **extra},
    )


def wait_in(client, cid, h):
    until = time.monotonic() + 12
    while time.monotonic() < until:
        s = client.get(f"/api/learning/conversations/{cid}", headers=h).json()
        if s["turns"] and s["turns"][-1]["status"] != "processing":
            return s
        time.sleep(0.03)
    raise AssertionError("会话回复超时")


def titles(client, h):
    return {item["id"]: item["title"] for item in client.get("/api/learning/conversations", headers=h).json()["items"]}


def order(client, h):
    return [item["id"] for item in client.get("/api/learning/conversations", headers=h).json()["items"]]


def clear_processing():
    """释放账号内的在途轮次：launch 被换成空实现后，桩不会自己收尾。"""
    with SessionLocal() as db:
        for turn in db.scalars(select(m.LearningTurn).where(m.LearningTurn.status == "processing")):
            turn.status = "completed"
        db.commit()


def test_two_conversations_keep_their_own_memory(client, scene):
    h, _, _ = scene
    a, b = session(client, h), session(client, h)
    assert a != b
    send_in(client, a, h, "SQL 练习", action="practice")
    first = wait_in(client, a, h)
    send_in(client, b, h, "统计回归要不要先标准化")
    second = wait_in(client, b, h)
    assert [t["id"] for t in first["turns"]] != [t["id"] for t in second["turns"]]
    assert first["turns"][-1]["text"] == "SQL 练习" and second["turns"][-1]["text"] == "统计回归要不要先标准化"
    assert first["state"]["active_problem_id"] != second["state"]["active_problem_id"]
    # 甲会话生成的练习与当前练习指针不能渗到乙会话。
    assert len(first["materials"]) == 1 and second["materials"] == []
    assert first["state"].get("active_material_id") and not second["state"].get("active_material_id")
    assert all(m_["turn_id"] in {t["id"] for t in first["turns"]} for m_ in first["materials"])
    with SessionLocal() as db:
        for conversation_id in (a, b):
            conversation = db.get(m.LearningConversation, conversation_id)
            turns = db.scalars(select(m.LearningTurn).where(m.LearningTurn.project_id == conversation.project_id)).all()
            assert len(turns) == 1


def test_title_is_named_from_the_first_message_only(client, scene):
    h, _, _ = scene
    draft = session(client, h)
    assert titles(client, h)[draft] == "新会话"
    named = "R 里 mutate 新增一列的时候怎么引用前面刚算好的列？"
    send_in(client, draft, h, named)
    wait_in(client, draft, h)
    assert titles(client, h)[draft] == named[:24] + "…"
    send_in(client, draft, h, "再加一个 group_by 呢")
    wait_in(client, draft, h)
    assert titles(client, h)[draft] == named[:24] + "…"
    explicit = session(client, h, "第三章复习")
    send_in(client, explicit, h, "SQL 分组")
    wait_in(client, explicit, h)
    assert titles(client, h)[explicit] == "第三章复习"
    image_only = session(client, h)
    image = client.post(
        f"/api/learning/conversations/{image_only}/images", headers=h, files={"file": ("q.png", png(), "image/png")}
    ).json()
    assert send_in(client, image_only, h, "", image_ids=[image["id"]]).status_code == 202
    wait_in(client, image_only, h)
    assert titles(client, h)[image_only] == "图片提问"


def test_rename_pin_and_order(client, scene):
    h, _, _ = scene
    old = session(client, h, "旧讨论")
    send_in(client, old, h, "SQL 聚合")
    wait_in(client, old, h)
    new = session(client, h, "新讨论")
    assert order(client, h).index(new) < order(client, h).index(old)
    assert client.patch(f"/api/learning/conversations/{old}", json={}, headers=h).status_code == 400
    assert client.patch(f"/api/learning/conversations/{old}", json={"title": "   "}, headers=h).status_code == 400
    assert client.patch(f"/api/learning/conversations/{old}", json={"pinned": True}, headers=h).json()["pinned"] is True
    assert order(client, h)[0] == old
    renamed = client.patch(f"/api/learning/conversations/{old}", json={"title": "第三章 · 分组聚合"}, headers=h).json()
    assert renamed["title"] == "第三章 · 分组聚合" and renamed["pinned"] is True
    assert client.patch(f"/api/learning/conversations/{old}", json={"pinned": False}, headers=h).json()["pinned"] is False


def test_archive_makes_a_session_read_only_and_restore_reopens_it(client, scene):
    h, _, _ = scene
    a = session(client, h, "练习会话")
    send_in(client, a, h, "SQL 练习", action="practice")
    state = wait_in(client, a, h)
    material = state["materials"][-1]
    assert client.post(f"/api/learning/conversations/{a}/archive", headers=h).status_code == 200
    assert a not in titles(client, h)
    assert send_in(client, a, h, "继续问").status_code == 410
    assert client.post(f"/api/learning/materials/{material['id']}/hint", headers=h).status_code == 410
    assert client.post(f"/api/learning/materials/{material['id']}/check", json={"dismiss": True}, headers=h).status_code == 410
    assert client.get(f"/api/learning/conversations/{a}", headers=h).status_code == 200  # 归档仍可查阅
    assert client.post(f"/api/learning/conversations/{a}/restore", headers=h).status_code == 200
    assert a in titles(client, h)
    assert send_in(client, a, h, "恢复后继续").status_code == 202
    wait_in(client, a, h)


def test_delete_purges_content_and_keeps_only_a_tombstone(client, scene):
    h, bob, _ = scene
    a = session(client, h, "要删除的会话")
    image = client.post(
        f"/api/learning/conversations/{a}/images", headers=h, files={"file": ("q.png", png(), "image/png")}
    ).json()
    send_in(client, a, h, "SQL 练习", action="practice", image_ids=[image["id"]])
    state = wait_in(client, a, h)
    turn_id, material_id = state["turns"][-1]["id"], state["materials"][-1]["id"]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(m.LearningAgentCall).where(m.LearningAgentCall.turn_id == turn_id)) > 0
    with SessionLocal() as db:
        project_id = db.get(m.LearningConversation, a).project_id
    assert client.delete(f"/api/learning/conversations/{a}", headers=bob).status_code == 404
    assert client.delete(f"/api/learning/conversations/{a}", headers=h).status_code == 204
    assert a not in titles(client, h)
    for request in (
        client.get(f"/api/learning/conversations/{a}", headers=h),
        client.patch(f"/api/learning/conversations/{a}", json={"pinned": True}, headers=h),
        client.post(f"/api/learning/conversations/{a}/archive", headers=h),
        client.delete(f"/api/learning/conversations/{a}", headers=h),
        send_in(client, a, h, "还能发吗"),
    ):
        assert request.status_code == 404
    assert client.post(f"/api/learning/turns/{turn_id}/retry", headers=h).status_code == 404
    assert client.post(f"/api/learning/materials/{material_id}/hint", headers=h).status_code == 404
    assert client.get(f"/api/learning/images/{image['id']}", headers=h).status_code == 404
    with SessionLocal() as db:
        conversation = db.get(m.LearningConversation, a)
        assert conversation.deleted_at is not None and conversation.title == "" and conversation.state == {}
        for model in (m.LearningTurn, m.LearningMaterial, m.LearningImage):
            assert db.scalars(select(model).where(model.project_id == project_id)).all() == []
        assert db.scalars(select(m.LearningAgentCall).where(m.LearningAgentCall.turn_id == turn_id)).all() == []
        assert db.get(m.Project, project_id).status == "deleted"


def test_delete_is_blocked_while_a_turn_is_running(client, scene, monkeypatch):
    from app.api import learning

    h, _, _ = scene
    a = session(client, h, "生成中的会话")
    monkeypatch.setattr(learning, "launch", lambda tid: None)
    assert send_in(client, a, h, "SQL 聚合").status_code == 202
    assert client.delete(f"/api/learning/conversations/{a}", headers=h).status_code == 409
    clear_processing()


def test_one_turn_per_account_across_conversations(client, scene, monkeypatch):
    from app.api import learning

    h, _, _ = scene
    a, b = session(client, h, "甲"), session(client, h, "乙")
    monkeypatch.setattr(learning, "launch", lambda tid: None)
    assert send_in(client, a, h, "SQL 聚合").status_code == 202
    assert send_in(client, b, h, "统计回归").status_code == 409
    assert send_in(client, a, h, "同一会话也不行").status_code == 409
    clear_processing()
    assert send_in(client, b, h, "空出来之后就能发").status_code == 202
    clear_processing()


def test_list_reports_pending_and_practice_and_archived_filter(client, scene, monkeypatch):
    from app.api import learning

    h, _, _ = scene
    a = session(client, h, "练习会话")
    monkeypatch.setattr(learning, "launch", lambda tid: None)
    assert send_in(client, a, h, "SQL 练习", action="practice").status_code == 202
    row = next(item for item in client.get("/api/learning/conversations", headers=h).json()["items"] if item["id"] == a)
    assert row == {**row, "pending": 1, "practice": 1, "turn_count": 1, "pinned": False, "archived_at": None}
    assert client.get("/api/learning/conversations?archived=true", headers=h).json()["items"] == []
    clear_processing()
    row = next(item for item in client.get("/api/learning/conversations", headers=h).json()["items"] if item["id"] == a)
    assert row["pending"] == 0 and row["practice"] == 1
    assert client.post(f"/api/learning/conversations/{a}/archive", headers=h).status_code == 200
    assert a not in [item["id"] for item in client.get("/api/learning/conversations", headers=h).json()["items"]]
    archived = client.get("/api/learning/conversations?archived=true", headers=h).json()["items"]
    assert [item["id"] for item in archived] == [a] and archived[0]["archived_at"]
    assert client.post(f"/api/learning/conversations/{a}/restore", headers=h).status_code == 200
    assert [item["id"] for item in client.get("/api/learning/conversations", headers=h).json()["items"]].count(a) == 1


def test_compat_endpoint_follows_the_active_session_and_archiving_starts_a_new_one(client, scene):
    h, _, _ = scene
    first = client.post("/api/learning/conversation", headers=h).json()["id"]
    assert client.post("/api/learning/conversation", headers=h).json()["id"] == first
    assert client.post(f"/api/learning/conversations/{first}/archive", headers=h).status_code == 200
    second = client.post("/api/learning/conversation", headers=h).json()["id"]
    assert second != first
    assert titles(client, h)[second] == "新会话"
    assert first not in titles(client, h)


def test_restart_migration_keeps_draft_sessions_draft_named(client, scene):
    """migrate() 每次启动都跑：它只该把升级前的旧行命名为“默认会话”，不能把刚新建的草稿改名。"""
    h, _, _ = scene
    draft = session(client, h)
    assert titles(client, h)[draft] == "新会话"
    migrate()
    assert titles(client, h)[draft] == "新会话"
    with SessionLocal() as db:
        assert db.get(m.LearningConversation, draft).title == "新会话"  # 入库的是可读标题，不是迁移标记用的空串
    assert "默认会话" in [item["title"] for item in client.get("/api/learning/conversations", headers=h).json()["items"]]


def test_migration_is_idempotent_and_leaves_user_id_non_unique(client, scene):
    migrate()
    migrate()
    with SessionLocal() as db:
        unique_on_user = db.execute(text(
            "SELECT con.conname FROM pg_constraint con "
            "JOIN pg_attribute a ON a.attrelid=con.conrelid AND a.attnum = ANY(con.conkey) "
            "WHERE con.conrelid='learning_conversations'::regclass AND con.contype='u' AND a.attname='user_id'"
        )).all()
        assert unique_on_user == []
        indexes = {row[0] for row in db.execute(text(
            "SELECT indexdef FROM pg_indexes WHERE tablename='learning_conversations'"))}
        assert any("user_id" in definition and "UNIQUE" not in definition.upper() for definition in indexes)
        columns = {row[0] for row in db.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name='learning_conversations'"))}
        assert {"title", "pinned", "archived_at", "deleted_at"} <= columns


# ---------------- 删除会话后的题图残留 ----------------

def upload(client, h, cid, name="q.png"):
    r = client.post(f"/api/learning/conversations/{cid}/images", headers=h, files={"file": (name, png(), "image/png")})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def images(db, project_id):
    return db.scalars(select(m.LearningImage).where(m.LearningImage.project_id == project_id)
                      .order_by(m.LearningImage.created_at, m.LearningImage.id)).all()


def project_of(db, cid):
    return db.get(m.LearningConversation, cid).project_id


def tombstoned(cid):
    with SessionLocal() as db:
        return db.get(m.LearningConversation, cid).deleted_at is not None


def wait_until(check, timeout=8.0, step=0.02):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if check():
            return True
        time.sleep(step)
    return False


def delete_is_waiting_on_a_session_row_lock():
    """删除请求此刻正卡在某条会话行的 SELECT ... FOR UPDATE 上——上传与删除共用一把锁的直接证据。"""
    with SessionLocal() as db:
        return db.scalar(text(
            "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' "
            "AND query ILIKE '%learning_conversations%' AND query ILIKE '%FOR UPDATE%' AND pid <> pg_backend_pid()"
        )) > 0


def test_delete_purges_images_that_were_never_sent(client, scene):
    """未发送的题图只挂在 project 上（turn_id 为空），删轮次带不走它：必须按 project_id 清干净。"""
    h, bob, _ = scene
    a = session(client, h, "有未发送题图的会话")
    sent, unsent = upload(client, h, a, "sent.png"), upload(client, h, a, "unsent.png")
    send_in(client, a, h, "看这张图", image_ids=[sent])
    wait_in(client, a, h)
    with SessionLocal() as db:
        project_id = project_of(db, a)
        assert [row.id for row in images(db, project_id)] == [sent, unsent]
    assert client.get(f"/api/learning/images/{unsent}", headers=h).status_code == 200  # 删除前本人读得到
    assert client.delete(f"/api/learning/conversations/{a}", headers=h).status_code == 204
    for aid in (sent, unsent):
        assert client.get(f"/api/learning/images/{aid}", headers=h).status_code == 404
        assert client.get(f"/api/learning/images/{aid}", headers=bob).status_code == 404
    with SessionLocal() as db:
        assert images(db, project_id) == []


def test_deleting_one_session_leaves_another_sessions_images(client, scene):
    h, _, _ = scene
    keep, gone = session(client, h, "保留"), session(client, h, "删除")
    keep_sent, keep_unsent = upload(client, h, keep, "k1.png"), upload(client, h, keep, "k2.png")
    send_in(client, keep, h, "这张留着", image_ids=[keep_sent])
    wait_in(client, keep, h)
    gone_sent, gone_unsent = upload(client, h, gone, "g1.png"), upload(client, h, gone, "g2.png")
    send_in(client, gone, h, "这张删掉", image_ids=[gone_sent])
    wait_in(client, gone, h)
    assert client.delete(f"/api/learning/conversations/{gone}", headers=h).status_code == 204
    for aid in (keep_sent, keep_unsent):
        assert client.get(f"/api/learning/images/{aid}", headers=h).status_code == 200
    for aid in (gone_sent, gone_unsent):
        assert client.get(f"/api/learning/images/{aid}", headers=h).status_code == 404
    with SessionLocal() as db:
        assert [row.id for row in images(db, project_of(db, keep))] == [keep_sent, keep_unsent]
        assert images(db, project_of(db, gone)) == []
    # 留下的会话不只图还在，那张未发送的图照样可以之后补发。
    assert send_in(client, keep, h, "补发刚才那张没发的图", image_ids=[keep_unsent]).status_code == 202
    wait_in(client, keep, h)
    with SessionLocal() as db:
        assert [row.id for row in images(db, project_of(db, keep))] == [keep_sent, keep_unsent]


def test_upload_crossing_a_committed_delete_is_refused(client, scene, monkeypatch):
    """上传在校验通过后、真正写入前被删除赶上：写入前的重新检查必须把它挡下来（404），不许留下孤图。

    暂停点停在写入闸**之前**——此刻上传还没拿任何锁，删除能先落库；
    放行后闸要读到删除后的那一行状态，而不是依赖层早先放进 identity map 的旧状态。
    暂停落在 async 端点里会冻住该 TestClient 的事件循环，所以上传单独用一个 client。
    """
    from fastapi.testclient import TestClient

    from app.api import learning
    from app.main import app

    h, _, _ = scene
    a = session(client, h, "删除与上传交错")
    paused, resume = threading.Event(), threading.Event()
    real_gate = learning.require_writable

    def slow_gate(db, project_id):
        paused.set()
        assert resume.wait(30), "上传一直停在写入闸之前"
        return real_gate(db, project_id)

    monkeypatch.setattr(learning, "require_writable", slow_gate)
    with TestClient(app) as uploader:
        with ThreadPoolExecutor(max_workers=1) as pool:
            posted = pool.submit(lambda: uploader.post(
                f"/api/learning/conversations/{a}/images", headers=h, files={"file": ("race.png", png(), "image/png")}))
            assert paused.wait(30), "上传没走到写入前的检查点"
            assert client.delete(f"/api/learning/conversations/{a}", headers=h).status_code == 204
            assert tombstoned(a), "删除没有先落库"
            resume.set()
            up = posted.result(40)
    assert up.status_code == 404
    with SessionLocal() as db:
        assert images(db, project_of(db, a)) == []


def test_upload_holds_the_session_lock_the_delete_needs(client, scene, monkeypatch):
    """反方向：删除要等这次在途写入，等完再由 project_id 把图清零——两边共用同一把会话行锁。"""
    from fastapi.testclient import TestClient

    from app.api import learning
    from app.main import app

    h, _, _ = scene
    a = session(client, h, "在途上传")
    paused, resume = threading.Event(), threading.Event()
    real_gate = learning.require_writable

    def gated_write(db, project_id):
        real_gate(db, project_id)  # 已经拿到这条会话的行锁
        paused.set()
        assert resume.wait(30), "上传没有等到放行"

    monkeypatch.setattr(learning, "require_writable", gated_write)
    with TestClient(app) as uploader:
        with ThreadPoolExecutor(max_workers=2) as pool:  # 上传占着一个 worker，删除必须排得进去
            posted = pool.submit(lambda: uploader.post(
                f"/api/learning/conversations/{a}/images", headers=h,
                files={"file": ("inflight.png", png(), "image/png")}))
            assert paused.wait(30), "上传没有走到持有会话行锁的检查点"
            deleted = pool.submit(lambda: client.delete(f"/api/learning/conversations/{a}", headers=h))
            assert wait_until(delete_is_waiting_on_a_session_row_lock), "删除没有阻塞在上传持有的那把会话行锁上"
            assert tombstoned(a) is False  # 上传还扣着锁，删除进不来
            resume.set()
            up, gone = posted.result(40), deleted.result(40)
    assert (up.status_code, gone.status_code) == (201, 204)
    assert up.json()["id"]
    assert tombstoned(a) is True
    with SessionLocal() as db:
        assert images(db, project_of(db, a)) == []
