"""demo-project: 最小 Todo 命令行工具（合成示例，非真实业务）。"""


def add(todos, text):
    """新增一条 todo，返回新列表（不修改入参）。"""
    return todos + [{"text": text, "done": False}]


def complete(todos, index):
    """按序号完成 todo；越界抛出 IndexError。"""
    if index < 0 or index >= len(todos):
        raise IndexError("todo index out of range")
    updated = [dict(t) for t in todos]
    updated[index]["done"] = True
    return updated


def summary(todos):
    """返回 (总数, 未完成数)。"""
    return len(todos), sum(1 for t in todos if not t["done"])
