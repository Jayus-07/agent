"""主模型启动预热开关的离线回归。"""
import importlib
import threading

import pytest

warmup = importlib.import_module("backend.app.startup_warmup")


@pytest.mark.parametrize("disabled_value", ["0", "false", "no", "off"])
def test_disabled_warmup_does_not_schedule_thread(monkeypatch, disabled_value):
    """关闭预热时不创建后台线程，也不会触发模型调用。"""
    scheduled = []
    monkeypatch.setenv("MAIN_LLM_WARMUP_ENABLED", disabled_value)

    def fail_if_scheduled(*args, **kwargs):
        scheduled.append((args, kwargs))
        raise AssertionError("关闭预热时不应创建主模型预热线程")

    monkeypatch.setattr(threading, "Thread", fail_if_scheduled)

    warmup.schedule_main_llm_warmup()

    assert scheduled == []


def test_default_warmup_still_schedules_without_running_model(monkeypatch):
    """未配置开关时保留现有预热调度，测试不执行线程目标。"""
    scheduled = []
    monkeypatch.delenv("MAIN_LLM_WARMUP_ENABLED", raising=False)

    class DeferredThread:
        def __init__(self, *, target, name, daemon):
            self.target = target
            self.name = name
            self.daemon = daemon

        def start(self):
            scheduled.append(self)

    monkeypatch.setattr(threading, "Thread", DeferredThread)

    warmup.schedule_main_llm_warmup()

    assert len(scheduled) == 1
    assert callable(scheduled[0].target)
    assert scheduled[0].name == "llm-warmup"
    assert scheduled[0].daemon is True
