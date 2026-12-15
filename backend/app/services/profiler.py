"""DatasetProfiler（开发文档 §7.3）：

- CSV：charset-normalizer 探测编码（UTF-8 BOM / GBK 等）+ 分隔符嗅探 → pandas 读取
- XLSX：每个 sheet 一个 dataset（由 API 层切分，本模块按单表处理）
- 规整：类型推断（数值/日期/布尔/字符串）→ clean.parquet
- profile JSON：row/column 概要、缺失、唯一、常量列、整行重复、IQR 离群、warnings
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

logger = logging.getLogger(__name__)

# 类型推断：非空值中可解析比例达到阈值则判为该类型
PARSE_RATIO = 0.95


_CN_ENCODINGS = ("gbk", "gb18030", "big5")


def _decode_ok(raw: bytes, enc: str) -> bool:
    """能用该编码完整解码且无替换符（U+FFFD）。"""
    try:
        text = raw.decode(enc)
    except (UnicodeDecodeError, LookupError):
        return False
    return "\ufffd" not in text


def detect_encoding(path: Path) -> str:
    """优先 UTF-8（含 BOM）；失败按中文常用编码顺序验证；最后才用 charset-normalizer 兜底。"""
    raw = path.read_bytes()[:64 * 1024]
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if _decode_ok(raw, "utf-8"):
        return "utf-8"
    for enc in _CN_ENCODINGS:
        if _decode_ok(raw, enc):
            return enc
    from charset_normalizer import from_bytes

    best = from_bytes(raw).best()
    return best.encoding if best else "gbk"


def sniff_csv_dialect(path: Path, encoding: str) -> str:
    """嗅探分隔符（限制在常见候选，逗号缺省）。"""
    with path.open("r", encoding=encoding, errors="replace", newline="") as f:
        head = [f.readline() for _ in range(3)]
    candidates = [",", "\t", ";", "|"]
    header = head[0] if head else ""
    best, best_count = ",", header.count(",")
    for c in candidates[1:]:
        if header.count(c) > best_count:
            best, best_count = c, header.count(c)
    return best


def _infer_series_type(s: pd.Series) -> str:
    """列类型推断：numeric | date | boolean | string（§7.3 规则）。"""
    nonna = s.dropna()
    if nonna.empty:
        return "string"
    if str(nonna.dtype).startswith(("int", "float")):
        # 数值列但值全是 0/1 → 仍视为数值（语义可能是布尔，交由上层判断）
        return "numeric"
    text = nonna.astype(str).str.strip()
    bool_like = text.str.lower().isin({"true", "false", "是", "否", "yes", "no"})
    if bool_like.all():
        return "boolean"
    if pd.api.types.is_datetime64_any_dtype(nonna):
        return "date"
    as_num = pd.to_numeric(text, errors="coerce")
    if as_num.notna().mean() >= PARSE_RATIO:
        return "numeric"
    as_date = pd.to_datetime(text, errors="coerce", format="mixed")
    if as_date.notna().mean() >= PARSE_RATIO:
        return "date"
    return "string"


def _regularize_column(s: pd.Series, ctype: str) -> pd.Series:
    """按推断类型规整为可存 parquet 的类型（日期统一 date，布尔统一 bool，数值 float64/int64）。"""
    if ctype == "numeric":
        num = pd.to_numeric(s, errors="coerce")
        # 全整数且无缺失溢出风险 → int64；否则 float64
        if num.dropna().mod(1).eq(0).all() and num.notna().any():
            return num.astype("int64") if num.notna().all() else num
        return num
    if ctype == "date":
        return pd.to_datetime(s, errors="coerce", format="mixed").dt.date
    if ctype == "boolean":
        return s.astype(str).str.strip().str.lower().isin({"true", "是", "yes", "1"})
    return s.astype("string").fillna(pd.NA).replace("", pd.NA)


def _q(x: pd.Series, p: float) -> float | None:
    v = x.quantile(p)
    return None if pd.isna(v) else float(v)


def _profile_column(name: str, s: pd.Series, ctype: str, row_count: int, warnings: list[str]) -> dict:
    out = {
        "name": name,
        "type": ctype,
        "missing_count": int(s.isna().sum()),
        "missing_rate": round(float(s.isna().mean()), 4) if row_count else 0.0,
        "unique_count": int(s.nunique(dropna=True)),
        "is_constant": bool(s.nunique(dropna=True) <= 1),
        "duplicated_in_key": False,
        "p5": None, "p50": None, "p95": None, "mean": None, "min": None, "max": None,
        "outlier_count": None,
    }
    if out["is_constant"] and out["missing_count"] == 0 and row_count > 0:
        warnings.append(f"列 {name} 为常量列（全部取值相同），分析价值有限")
    if out["missing_rate"] > 0.5:
        warnings.append(f"列 {name} 缺失率超过 50%")
    if ctype == "numeric":
        num = pd.to_numeric(s, errors="coerce").dropna()
        if len(num):
            out.update(
                p5=_q(num, 0.05), p50=_q(num, 0.5), p95=_q(num, 0.95),
                mean=round(float(num.mean()), 4), min=float(num.min()), max=float(num.max()),
            )
            q1, q3 = num.quantile(0.25), num.quantile(0.75)
            iqr = q3 - q1
            if iqr > 0:
                out["outlier_count"] = int(((num < q1 - 1.5 * iqr) | (num > q3 + 1.5 * iqr)).sum())
            else:
                out["outlier_count"] = 0
        elif out["missing_count"]:
            warnings.append(f"数值列 {name} 无法解析出任何有效数值")
    return out


def profile_dataframe(df: pd.DataFrame, dataset_name: str) -> tuple[pd.DataFrame, dict]:
    """输入原始 df，返回（规整后 df，profile dict）。幂等、纯函数（不落盘）。"""
    warnings: list[str] = []
    df = df.copy()
    df.columns = [str(c).strip() for c in df.columns]
    # 去除全空行（pandas 读 CSV 常见尾部空行）
    df = df.dropna(how="all")

    # 列名去重：重名列加后缀 _2/_3（parquet 不允许重名列）
    seen: dict[str, int] = {}
    cols = []
    for c in df.columns:
        if c in seen:
            seen[c] += 1
            cols.append(f"{c}_{seen[c] + 1}")
            warnings.append(f"检测到重复列名 {c}，已重命名为 {cols[-1]}")
        else:
            seen[c] = 1
            cols.append(c)
    df.columns = cols

    col_types = {c: _infer_series_type(df[c]) for c in df.columns}
    for c, t in col_types.items():
        df[c] = _regularize_column(df[c], t)

    row_count = len(df)
    # 整行重复（§7.3 full_row_duplicates）
    full_dup_mask = df.duplicated(keep=False)
    full_row_duplicates = int(df.duplicated(keep="first").sum())
    duplicate_example_row_ids = [
        int(i) for i in df.index[full_dup_mask][:5]
    ]
    if full_row_duplicates:
        warnings.append(f"存在 {full_row_duplicates} 行完全重复的记录")

    columns_profile = [
        _profile_column(c, df[c], col_types[c], row_count, warnings) for c in df.columns
    ]

    profile = {
        "row_count": row_count,
        "column_count": int(df.shape[1]),
        "columns": columns_profile,
        "full_row_duplicates": full_row_duplicates,
        "duplicate_example_row_ids": duplicate_example_row_ids,
        "warnings": warnings,
    }
    # 数据集级说明（golden path 数据概览用）
    profile["dataset_summary"] = (
        f"数据集 {dataset_name}：{row_count} 行 × {df.shape[1]} 列；"
        f"缺失值 {'无' if sum(c['missing_count'] for c in columns_profile) == 0 else '存在'}，"
        f"重复行 {full_row_duplicates} 行"
    )
    return df, profile


def _clean_value(v):
    """parquet→JSON 序列化安全的标量。"""
    if v is None or v is pd.NA:
        return None
    if isinstance(v, (pd.Timestamp, datetime)):
        return v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float) and pd.isna(v):
        return None
    if hasattr(pd, "NA") and v is pd.NA:
        return None
    return v


def df_to_arrow(df: pd.DataFrame) -> pa.Table:
    return pa.Table.from_pandas(df, preserve_index=False)


def write_parquet(df: pd.DataFrame, path: Path) -> None:
    pq.write_table(df_to_arrow(df), path)


def read_parquet_rows(path: Path, page: int, page_size: int) -> tuple[list[dict], list[str], int]:
    """分页读取 clean.parquet（预览用）：返回 (rows, columns, total)。None 统一为 JSON null。"""
    tbl = pq.read_table(path)
    total = tbl.num_rows
    start = (page - 1) * page_size
    slice_ = tbl.slice(start, page_size).to_pylist()
    rows = []
    for rec in slice_:
        rows.append({k: _clean_value(v) for k, v in rec.items()})
    return rows, tbl.column_names, total


def process_dataset_file(dataset_id: str, source: Path, fmt: str) -> tuple[pd.DataFrame, dict]:
    """读原始文件（csv/xlsx）→ 规整 + 画像。不落盘（parquet 写入由调用方决定）。"""
    if fmt == "csv":
        enc = detect_encoding(source)
        sep = sniff_csv_dialect(source, enc)
        df = pd.read_csv(source, encoding=enc, sep=sep)
    elif fmt == "xlsx":
        dfs = pd.read_excel(source, sheet_name=None)  # type: ignore[union-attr]
        # API 层保证单 sheet 文件传入；防御性取第一个
        if not dfs:
            raise ValueError("Excel 文件不含任何工作表")
        df = next(iter(dfs.values()))
    else:
        raise ValueError(f"不支持的格式：{fmt}")
    return profile_dataframe(df, dataset_id)
