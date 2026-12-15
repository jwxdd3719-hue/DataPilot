"""代码版本 / 执行 / 产物 API（§9.1）。

- GET  /api/projects/{pid}/code/{lang}            当前版本 + 最近执行状态
- GET  /api/projects/{pid}/code/{lang}/versions    历史版本列表
- POST /api/projects/{pid}/code/{lang}             保存 → 新版本（R1/R4）
- POST /api/code-versions/{vid}/restore            恢复快照 → 新版本（AC-21）
- POST /api/code-versions/{vid}/execute            执行（trigger=user）→ execution_id
- GET  /api/executions/{eid}                       状态/错误/耗时
- GET  /api/executions/{eid}/log                   run.log 文本
- GET  /api/projects/{pid}/artifacts               产物列表（kind/status 过滤）
- GET  /api/artifacts/{aid}                        产物元数据
- GET  /api/artifacts/{aid}/data                   表格产物分页
- GET  /api/artifacts/{aid}/file                   文件下载
"""
from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import storage
from app.core.errors import NOT_FOUND, VALIDATION, AppError
from app.core.security import get_current_user
from app.db import models
from app.db.base import get_db
from app.schemas.artifacts_api import (
    ArtifactListOut, ArtifactOut, CodeSaveIn, CodeVersionOut, CurrentCodeOut,
    ExecutionOut, ExecuteResult,
)
from app.services import invalidation

router = APIRouter(prefix="/api", tags=["code"])


def _owned_version(
    vid: str, user: models.User, db: Session
) -> tuple[models.CodeVersion, models.Project]:
    row = db.execute(
        select(models.CodeVersion, models.Project)
        .join(models.Project, models.CodeVersion.project_id == models.Project.id)
        .where(models.CodeVersion.id == vid)
    ).first()
    if row is None or row[1].user_id != user.id:
        raise AppError(404, NOT_FOUND, "代码版本不存在")
    return row[0], row[1]


# ---------------- 代码版本 ----------------
@router.get("/projects/{pid}/code/{lang}", response_model=CurrentCodeOut)
def get_current_code(
    pid: str, lang: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CurrentCodeOut:
    if lang not in ("sql", "r"):
        raise AppError(400, VALIDATION, "lang 必须为 sql 或 r")
    project = _own_project(db, user, pid)
    cv = db.scalar(
        select(models.CodeVersion)
        .where(models.CodeVersion.project_id == project.id, models.CodeVersion.language == lang)
        .order_by(models.CodeVersion.version.desc())
        .limit(1)
    )
    if cv is None:
        return CurrentCodeOut(language=lang, version=None, content=None, versions=[], latest_execution=None)
    versions = db.scalars(
        select(models.CodeVersion)
        .where(models.CodeVersion.project_id == project.id, models.CodeVersion.language == lang)
        .order_by(models.CodeVersion.version.desc())
    ).all()
    latest_exec = db.scalar(
        select(models.Execution)
        .where(models.Execution.code_version_id == cv.id)
        .order_by(models.Execution.started_at.desc())
        .limit(1)
    )
    return CurrentCodeOut(
        language=lang,
        version=cv.version,
        content=cv.content,
        versions=[CodeVersionOut.model_validate(v) for v in versions],
        latest_execution=ExecutionOut.model_validate(latest_exec) if latest_exec else None,
    )


@router.post("/projects/{pid}/code/{lang}", response_model=CodeVersionOut, status_code=201)
def save_code(
    pid: str, lang: str, body: CodeSaveIn,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CodeVersionOut:
    if lang not in ("sql", "r"):
        raise AppError(400, VALIDATION, "lang 必须为 sql 或 r")
    project = _own_project(db, user, pid)
    cv = invalidation.save_code_version(
        db, project.id, lang, body.content, source="user"
    )
    return CodeVersionOut.model_validate(cv)


@router.post("/code-versions/{vid}/restore", response_model=CodeVersionOut, status_code=201)
def restore_version(
    vid: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CodeVersionOut:
    """恢复历史版本 → 内容副本创建为新版本（AC-21；后续规则照常适用）。"""
    cv, project = _owned_version(vid, user, db)
    restored = invalidation.save_code_version(
        db, project.id, cv.language, cv.content,
        source="restore", plan_id=cv.plan_id, parent_version_id=cv.id,
    )
    return CodeVersionOut.model_validate(restored)


@router.post("/code-versions/{vid}/execute", response_model=ExecuteResult, status_code=202)
def execute_version(
    vid: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExecuteResult:
    """执行失败也返回 202 + execution_id（错误详情在 execution 记录中，AC-22）。"""
    cv, project = _owned_version(vid, user, db)
    from app.core.errors import AppError

    try:
        if cv.language == "sql":
            execution = invalidation.run_sql_execution(db, project.id, user.id, cv, trigger="user")
        else:
            execution = invalidation.run_r_execution(db, project.id, user.id, cv, trigger="user")
    except AppError:
        # 执行记录已落库（status=failed/timeout + error 详情）——返回给前端查询
        execution = db.scalar(
            select(models.Execution)
            .where(models.Execution.project_id == project.id,
                   models.Execution.code_version_id == cv.id)
            .order_by(models.Execution.started_at.desc())
            .limit(1)
        )
        if execution is None:
            raise
    return ExecuteResult(execution_id=execution.id, status=execution.status)


# ---------------- 执行记录 ----------------
def _owned_execution(
    eid: str, user: models.User, db: Session
) -> models.Execution:
    row = db.execute(
        select(models.Execution, models.Project)
        .join(models.Project, models.Execution.project_id == models.Project.id)
        .where(models.Execution.id == eid)
    ).first()
    if row is None or row[1].user_id != user.id:
        raise AppError(404, NOT_FOUND, "执行记录不存在")
    return row[0]


@router.get("/executions/{eid}", response_model=ExecutionOut)
def get_execution(
    eid: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExecutionOut:
    execution = _owned_execution(eid, user, db)
    artifact_ids = db.scalars(
        select(models.Artifact.id).where(models.Artifact.produced_by_execution_id == eid)
    ).all()
    out = ExecutionOut.model_validate(execution)
    out.artifact_ids = artifact_ids
    return out


@router.get("/executions/{eid}/log")
def get_execution_log(
    eid: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    execution = _owned_execution(eid, user, db)
    log_file = storage.storage_root() / (execution.workdir or "") / "run.log"
    if not log_file.exists():
        return {"log": ""}
    text = log_file.read_text(encoding="utf-8", errors="replace")
    return {"log": text[-200_000:]}


# ---------------- 产物 ----------------
def _own_project(db: Session, user: models.User, pid: str) -> models.Project:
    project = db.get(models.Project, pid)
    if project is None or project.user_id != user.id:
        raise AppError(404, NOT_FOUND, "项目不存在")
    return project


def _owned_artifact(aid: str, user: models.User, db: Session) -> models.Artifact:
    row = db.execute(
        select(models.Artifact, models.Project)
        .join(models.Project, models.Artifact.project_id == models.Project.id)
        .where(models.Artifact.id == aid)
    ).first()
    if row is None or row[1].user_id != user.id:
        raise AppError(404, NOT_FOUND, "产物不存在")
    return row[0]


@router.get("/projects/{pid}/artifacts", response_model=ArtifactListOut)
def list_artifacts(
    pid: str,
    kind: str | None = None,
    status: str | None = None,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ArtifactListOut:
    project = _own_project(db, user, pid)
    q = select(models.Artifact).where(models.Artifact.project_id == project.id)
    if kind:
        q = q.where(models.Artifact.kind == kind)
    if status:
        q = q.where(models.Artifact.status == status)
    rows = db.scalars(q.order_by(models.Artifact.created_at.desc())).all()
    return ArtifactListOut(items=[ArtifactOut.model_validate(a) for a in rows])


@router.get("/artifacts/{aid}", response_model=ArtifactOut)
def get_artifact(
    aid: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ArtifactOut:
    return ArtifactOut.model_validate(_owned_artifact(aid, user, db))


@router.get("/artifacts/{aid}/data")
def get_artifact_data(
    aid: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    artifact = _owned_artifact(aid, user, db)
    if artifact.kind != "sql_product":
        raise AppError(400, VALIDATION, "该产物不是表格数据")
    from app.services.profiler import read_parquet_rows

    rows, cols, total = read_parquet_rows(storage.abspath(artifact.uri), page, page_size)
    return {"columns": cols, "rows": rows, "total": total, "page": page, "page_size": page_size}


@router.get("/artifacts/{aid}/download")
def download_artifact(
    aid: str,
    format: str = Query("md", pattern="^(md|html)$"),
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """报告下载（§9.1)：md 原文；html 自包含（图表 base64 内嵌）。"""
    import base64
    import re

    from fastapi.responses import Response

    artifact = _owned_artifact(aid, user, db)
    path = storage.abspath(artifact.uri)
    if not path.exists():
        raise AppError(404, NOT_FOUND, "产物文件不存在")
    md = path.read_text(encoding="utf-8")
    if format == "md":
        return Response(
            content=md, media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="report.md"'},
        )

    base_dir = path.parent

    def embed(m: "re.Match[str]") -> str:
        alt, img_aid, name = m.group(1), m.group(2), m.group(3)
        # 图片位于其声明产物（通常为 r_result）的目录，跨产物按 id 定位
        img = storage.storage_root() / "artifacts" / img_aid / name
        if img.exists():
            b64 = base64.b64encode(img.read_bytes()).decode()
            return f'<img alt="{alt}" src="data:image/png;base64,{b64}" style="max-width:100%"/>'
        return f"<p>（缺少图表 {name}）</p>"

    # markdown 图片 → 内嵌 base64 <img>
    html_body = re.sub(
        r"!\[([^\]]*)\]\(api/artifacts/([0-9a-f-]+)/file\?name=([\w.]+)\)",
        embed,
        md,
    )
    # 最小 markdown → html（标题/表格/代码块/引用；正文段落）
    html_body = re.sub(r"^### (.+)$", r"<h3>\1</h3>", html_body, flags=re.M)
    html_body = re.sub(r"^## (.+)$", r"<h2>\1</h2>", html_body, flags=re.M)
    html_body = re.sub(r"^# (.+)$", r"<h1>\1</h1>", html_body, flags=re.M)
    html_body = re.sub(r"^> (.+)$", r"<blockquote>\1</blockquote>", html_body, flags=re.M)

    def table_to_html(m: "re.Match[str]") -> str:
        rows = [r for r in m.group(0).strip().splitlines() if r]
        header = [c.strip() for c in rows[0].strip("|").split("|")]
        body_rows = [r for r in rows[2:]]
        out = ['<table><thead><tr>' + "".join(f"<th>{c}</th>" for c in header) + "</tr></thead><tbody>"]
        for r in body_rows:
            cells = [c.strip() for c in r.strip("|").split("|")]
            out.append("<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
        out.append("</tbody></table>")
        return "".join(out)

    html_body = re.sub(r"(^\|.*\|\n\|[-| :]+\|\n(?:\|.*\|\n?)+)", table_to_html, html_body, flags=re.M)
    html_body = re.sub(r"```(\w*)\n(.*?)```", lambda m: f"<pre>{m.group(2)}</pre>", html_body, flags=re.S)
    html_body = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html_body)
    html_body = re.sub(r"^- (.+)$", r"<li>\1</li>", html_body, flags=re.M)

    html = (
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<title>DataPilot 分析报告</title><style>"
        "body{font-family:system-ui,'Microsoft YaHei',sans-serif;max-width:860px;margin:40px auto;"
        "padding:0 20px;line-height:1.7;color:#222}"
        "table{border-collapse:collapse;width:100%;margin:12px 0}"
        "th,td{border:1px solid #ccc;padding:6px 10px;text-align:left}th{background:#f5f5f5}"
        "pre{background:#0f172a;color:#e2e8f0;padding:14px;border-radius:8px;overflow:auto;font-size:12px}"
        "img{max-width:100%;border:1px solid #eee;border-radius:6px;margin:12px 0}"
        "blockquote{color:#666;border-left:3px solid #ddd;margin-left:0;padding-left:12px}"
        "h1{font-size:22px}h2{font-size:18px;margin-top:28px}h3{font-size:15px}"
        "</style></head><body>\n" + html_body + "\n</body></html>"
    )
    return Response(
        content=html, media_type="text/html; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="report.html"'},
    )


@router.get("/artifacts/{aid}/file")
def get_artifact_file(
    aid: str,
    normalized: bool = False,  # 展示用契约归一；原始文件下载保持不变
    name: str | None = None,  # charts 等附件：?name=chart_x.png（相对 artifact 目录）
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    artifact = _owned_artifact(aid, user, db)
    base = storage.abspath(artifact.uri).parent
    path = (base / name) if name else storage.abspath(artifact.uri)
    # 路径安全：禁止目录穿越
    if path.resolve().parent != base.resolve() and path != storage.abspath(artifact.uri):
        raise AppError(404, NOT_FOUND, "产物文件不存在")
    if not path.exists():
        raise AppError(404, NOT_FOUND, "产物文件不存在")
    if normalized and name is None and artifact.kind == "r_result":
        from app.services.pipeline import _read_result

        return _read_result(artifact)
    return FileResponse(path, filename=path.name)
