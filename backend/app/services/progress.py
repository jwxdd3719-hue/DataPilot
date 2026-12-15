"""步骤讲解进度：讲到某步即该步及之前都算讲到，指针永远停在第一个还没讲到的步骤。"""
import re

_space = re.compile(r"\s+")


def key(step) -> str:
    """步骤文本去空白后作稳定标识，骨架重述不会分裂成两条记录。"""
    return _space.sub("", str(step or ""))


def covered(problem) -> set:
    """已讲到的步骤集合；旧会话只有 step_index 或检查点掌握记录时一起读回，不让进度回退。"""
    steps = problem.get("steps", [])
    known = {key(step) for step in problem.get("covered", []) if key(step)}
    known |= {key(step) for step in steps[:problem.get("step_index", 0)] if key(step)}
    known |= {key(step) for step in problem.get("mastered", []) if key(step)}
    known |= {key(item["step"]) for item in problem.get("checks", []) if item.get("result") == "passed"}
    return {value for value in known if value}


def frontier(steps, known) -> int:
    """第一个还没讲到的步骤下标；全部讲到时等于步数。"""
    return next((index for index, step in enumerate(steps) if key(step) not in known), len(steps))


def apply(problem) -> int:
    """把讲到集合写回问题骨架并按缺口重算指针，返回新的 step_index。"""
    steps = problem.get("steps", [])
    known = covered(problem)
    problem["covered"] = [step for step in steps if key(step) in known]
    pointer = frontier(steps, known)
    problem["step_index"] = pointer
    if steps:problem["stage"] = steps[pointer] if pointer < len(steps) else "全部步骤已讲到"
    return pointer


def teach(problem, step) -> int:
    """老师自述讲到某一步：该步及之前的步骤都算讲到，之后单独追问某一步只补记那一步。"""
    steps = problem.get("steps", [])
    position = next((index for index, value in enumerate(steps) if key(value) == key(step)), None)
    if position is not None:
        reached = {key(value) for value in steps[:position + 1]} | covered(problem)
        problem["covered"] = [value for value in steps if key(value) in reached]
    return apply(problem)
