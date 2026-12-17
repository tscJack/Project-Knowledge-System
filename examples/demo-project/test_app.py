"""demo-project 单元测试（仅使用 Python 标准库，无第三方依赖）。"""
from app import add, complete, summary


def test_add_and_summary():
    todos = add([], "buy milk")
    assert summary(todos) == (1, 1)


def test_complete_marks_done():
    todos = add(add([], "a"), "b")
    todos = complete(todos, 0)
    assert summary(todos) == (2, 1)


def test_complete_out_of_range():
    try:
        complete([], 0)
    except IndexError:
        return
    raise AssertionError("complete out-of-range must raise IndexError")
