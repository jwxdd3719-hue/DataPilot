"""全局配置（pydantic-settings，读取 backend/.env；字段即 .env.example）。"""
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    teaching_r_few_shot_enabled: bool = False
    teaching_json_mode: bool = True
    teaching_max_tokens: int = 16384  # off 档输出预算：本轮契约上限 20000 字符，8192 token 写不完讲透一步所需的代码
    agent_architecture: Literal["multi", "single"] = "single"
    cache_metrics_enabled: bool = True
    knowledge_cache_enabled: bool = True
    rag_enabled: bool = True
    teaching_mode: bool = True
    learning_image_mb: int = 10
    learning_max_images: int = 3

    # 数据库
    database_url: str = "postgresql+psycopg://datapilot:datapilot@localhost:5432/datapilot"

    # 安全
    secret_key: str = "change-me"
    jwt_expire_days: int = 7  # D-009

    # 存储
    storage_dir: Path = Path("./storage")

    # LLM（OpenAI 兼容三件套 + 模式开关，见开发文档 §8.1）
    llm_mode: Literal["real", "stub"] = "stub"  # stub | real
    llm_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    llm_api_key: str = ""
    llm_model: str = "deepseek-v4.1-flash"  # 必须命中 app.agents.model_profile 白名单
    llm_reasoning_effort: Literal["off", "low", "medium", "high"] = "medium"  # medium 等价于 provider 默认（思考开启 + high），见 DECISIONS D-V1.5.0-04

    # 执行限制（M2/M3 生效）
    sql_timeout_seconds: int = 30
    max_sql_rows: int = 1_000_000
    r_timeout_seconds: int = 60
    max_r_input_rows: int = 1_000_000
    max_upload_mb: int = 100


settings = Settings()
