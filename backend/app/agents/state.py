"""节点输出模型（§8.4 契约）与 AnalysisState（§8.2，映射 PRD 全部字段）。"""
from __future__ import annotations

from typing import Literal, TypedDict

from pydantic import BaseModel, Field


# ---------- 节点输出（Pydantic，Structured Output 契约） ----------
class Intent(BaseModel):
    task_type: Literal["data_analysis", "knowledge_qa"]
    selected_tools: list[Literal["sql", "statistics", "r"]]
    tool_selection_reason: str = Field(description="工具选择理由（含用户显式约束，如「只用 R」）")


class KeyVariable(BaseModel):
    name: str
    role: str  # dependent|grouping|independent|...
    type: str  # numeric|categorical|date|...
    description: str = ""


class DataSourceRef(BaseModel):
    dataset_id: str
    name: str
    usage: str


class StatisticalMethod(BaseModel):
    name: str
    why: str
    applicability: list[str]
    diagnostics: list[str]
    fallback: str


class PlanCard(BaseModel):
    """附录 A 计划卡片契约。"""

    task_understanding: str
    research_question: str
    data_sources: list[DataSourceRef]
    key_variables: list[KeyVariable]
    data_processing: str
    tool_routing: dict[str, str]  # {"sql": "...", "r": "...", "reason": "..."}
    statistical_method: StatisticalMethod
    expected_outputs: list[str]
    missing_info: list[str] = Field(default_factory=list)


class MethodProposal(BaseModel):
    method: str
    why: str
    applicability: list[str]
    diagnostics: list[str]
    fallback: str
    expected_outputs: list[str] = Field(default_factory=list)


class CodeGen(BaseModel):
    code: str
    explanation: str


class EvaluationIssue(BaseModel):
    severity: str  # error|warning
    message: str
    location: str = ""


class Evaluation(BaseModel):
    passed: bool
    issues: list[EvaluationIssue] = Field(default_factory=list)
    summary: str = ""


# ---------- AnalysisState（§8.2） ----------
class AnalysisState(TypedDict, total=False):
    # 任务与路由（PRD: task_type / selected_tools / tool_selection_reason）
    task_type: str
    selected_tools: list[str]
    tool_selection_reason: str
    # 计划（PRD: analysis_plan / plan_status / plan_version）
    plan_id: str | None
    plan_version: int
    plan_status: str  # draft|awaiting_approval|approved|cancelled|superseded
    approval_required: bool  # PRD: approval_required
    # 代码（PRD: sql_code/r_code/version）
    sql_code: str
    sql_code_version: int
    r_code: str
    r_code_version: int
    # 产物（PRD: sql_result_artifact_id / r_result_artifact_id / result_status）
    sql_result_artifact_id: str | None
    r_result_artifact_id: str | None
    result_status: str  # none|pending|valid|stale|failed
    # 执行（PRD: execution_status）
    execution_status: str
    # 编排内部字段：必须声明，LangGraph 才会跨节点持久化。
    method_proposal: dict
    resume_action: str
    evaluation: dict
    # 上下文
    run_id: str
    project_id: str
    user_id: str
    user_message: str
    dataset_profiles: list[dict]
    clarify_question: str | None  # AC-11
    error: dict | None
