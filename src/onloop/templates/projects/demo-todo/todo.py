"""A tiny to-do list kept in memory (onloop's demo project)."""

_tasks: list[dict] = []


def add(title: str) -> int:
    """Add a task; return its id."""
    task_id = len(_tasks) + 1
    _tasks.append({"id": task_id, "title": title, "done": False})
    return task_id


def list_tasks() -> list[dict]:
    """Every task, oldest first."""
    return [dict(t) for t in _tasks]


def complete(task_id: int) -> None:
    """Mark the task with this id done; raise KeyError if no such task."""
    for t in _tasks:
        if t["id"] == task_id:
            t["done"] = True
            return
    raise KeyError(task_id)


def reset() -> None:
    _tasks.clear()
