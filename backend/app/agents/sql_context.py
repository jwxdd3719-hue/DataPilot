"""Keep explicitly stated SQL dialect and version with the current problem."""
import re


_ENGINE = re.compile(r'(?<!\w)(mysql|postgresql|postgres|sqlite|sql\s*server|duckdb|mariadb)(?![a-z])', re.I | re.ASCII)
_VERSION = re.compile(r'^\s*(?:版本\s*)?[vV]?(\d+(?:\.\d+){0,2})(?![\d.])')
_CHANGE = re.compile(r'(?:换成|换到|切换到|改成|改用|升级到|降到|切到)\s*[vV]?(\d+\.\d+(?:\.\d+)?)(?![\d.])')
_MYSQL_FEATURE = re.compile(r'\bOVER\s*\(|\bWITH\s+(?:RECURSIVE\s+)?[\w`".]+\s+AS\s*\(', re.I)


def _engine_name(match):
    return {'mysql':'MySQL','postgresql':'PostgreSQL','postgres':'PostgreSQL',
            'sqlite':'SQLite','sqlserver':'SQL Server','duckdb':'DuckDB','mariadb':'MariaDB'}[re.sub(r'\s+', '', match[1].lower())]


def resolve(text, problem_context=None):
    """Use only literal user input and settings saved for this problem."""
    prior = problem_context or {}
    matches = list(_ENGINE.finditer(text))
    if len({_engine_name(m) for m in matches}) > 1:
        return None
    if matches:
        m = matches[-1]
        version = _VERSION.match(text[m.end():])
        engine = _engine_name(m)
        return {'engine':engine, 'version':version[1] if version else prior.get('version') if prior.get('engine')==engine else None}
    change = _CHANGE.search(text)
    if change and prior.get('engine') and prior['engine'] in ('MySQL','MariaDB'):
        return {'engine':prior['engine'], 'version':change[1]}
    return prior or None


def mysql57(context):
    return bool(context and context.get('engine')=='MySQL' and re.match(r'^5\.7(?:\.|$)', context.get('version') or ''))


def instruction(context):
    if not context:
        return ''
    engine = context['engine']
    version = context.get('version') or ''
    return (f'本题已明确的SQL环境：{engine} {version}。适用范围是当前题目；续问保持，用户明确切换时才改。任何任务说明或参考资料若冲突，以此环境为准。'
            + ('MySQL 5.7不支持窗口函数和WITH CTE。普通排序用ORDER BY搭配唯一的并列排序键。按金额降序模拟RANK时数同组严格更大的行再+1，DENSE_RANK则数不同的严格更大金额再+1，不能改成>=。提到8.0写法时必须明确5.7不可用。' if mysql57(context) else ''))


def incompatible_code(text):
    for match in re.finditer(r'```(?:sql|mysql)?[ \t]*\r?\n(.*?)```', text, re.I | re.S):
        query = re.sub(r"--[^\n]*|/\*.*?\*/|'(?:''|[^'])*'", ' ', match[1], flags=re.S)
        if _MYSQL_FEATURE.search(query):
            return True
    return False
