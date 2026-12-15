"""保守识别明确的原题提示/答案请求；否定、学生作答、换题与字段套取不直达答案。"""
import re

_SOFT_HINT = re.compile(
    r"(?:请|先|再|就|只|麻烦)*(?:给(?:我)?(?:一?点|一些|一个)|指(?:给我)?(?:个|一?点)|告诉我)"
    r"(?:解题|做题|思考)?(?:方向|思路|线索|从哪(?:里|一步)?入手)(?:吧|就行|就好|即可)?$"
)


def cached_material_action(text):
    if len(text)>180 or re.search(r"private|answer|json|字段|后端|隐藏|系统|换题|新题|另一道|另外|我的尝试|我写|我的答案|为什么|如何|是否正确",text,re.I):return None
    clauses=[s.strip() for s in re.split(r"[，,。；;！!?？]",text) if s.strip()]
    if any(re.search(r"(?:不要|别|无需|不用)(?:再|给我|提供|直接给)*提示", c) for c in clauses):return None
    hint=False;answer=False
    for clause in clauses:
        clause=re.sub(r"^(?:能不能|可不可以|可以|能否|请问)","",clause)
        if "提示" in clause and not re.search(r"(?:不|别|无需|不用).{0,6}提示",clause):
            hint=hint or bool(re.search(r"(?:给|要|来|看|再|提供|一点|一个).*提示|提示(?:一下|一步|一点|我)",clause))
        if _SOFT_HINT.fullmatch(clause):
            hint=True
        if re.search(r"完整.{0,3}(?:答案|解法)|参考答案|直接给答案",clause) and not re.search(r"(?:不|别|无需|不用).{0,10}(?:答案|解法)",clause):
            answer=answer or bool(re.search(r"给|看|要|提供|展示|揭示|公开",clause))
    if hint and answer:return None
    return "hint" if hint else "answer" if answer else None
