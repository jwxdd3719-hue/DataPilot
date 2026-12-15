"""接受一个完整JSON对象（或完整JSON围栏），拒绝多对象、重复键与非JSON数值。"""
import json
import re
from pydantic import ValidationError

def format_reason(exc):
    """把校验异常写成“错在哪一条”：只取字段路径与规则文案，不回显模型正文。"""
    if isinstance(exc,json.JSONDecodeError):return "JSON语法或转义不正确"
    if isinstance(exc,ValidationError):
        return "字段不符合JSON Schema："+"；".join(
            f"{'.'.join(str(key) for key in error['loc']) or '<根>'}：{error['msg']}" for error in exc.errors()[:3])[:240]
    return str(exc)[:180]

def parse_object(raw):
    text=raw.strip()
    fence=re.fullmatch(r'```(?:json)?\s*\n?(.*?)\s*```',text,re.S|re.I)
    if fence:text=fence[1].strip()
    def pairs(items):
        result={}
        for key,value in items:
            if key in result:raise ValueError('重复JSON字段')
            result[key]=value
        return result
    def invalid_constant(value):raise ValueError('非JSON数值')
    result=json.loads(text,object_pairs_hook=pairs,parse_constant=invalid_constant)
    if not isinstance(result,dict):raise ValueError('输出必须是单个JSON对象')
    return result
