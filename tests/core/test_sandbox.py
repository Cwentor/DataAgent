"""沙箱引擎单测：AST 守卫 / 限权运行时 / 工作区隔离 / 产物协议 / 超时。

覆盖（对应企业级 Data Agent 需求 §3.2 代码沙箱安全）：
- AST：forbidden imports / calls / dunder 逃逸 / 相对导入 / 语法错误；
- 运行时：模块白名单 import、受限 open 越界拒绝、正常分析脚本跑通；
- 协议：summary.json 必需、协议外键拒绝、>100 行聚合矩阵拒绝；
- 后端：子进程超时强杀、limits 标注诚实性。
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from core.sandbox.api import prepare_workspace, run_code
from core.sandbox.ast_guard import static_check
from core.sandbox.backends import (
    DEFAULT_TIMEOUT_SECONDS,
    BackendResult,
    SandboxBackend,
)

GOOD = """
df = read_input("sales")
gmv = float(df["amount"].sum())
save_summary(
    title="GMV 汇总",
    metrics={"gmv": gmv},
    table={"columns": ["region", "gmv"], "rows": [["all", gmv]]},
    findings=["GMV 合计 " + str(gmv)],
)
"""


def _make_workspace(tmp_path: Path) -> Path:
    ws = prepare_workspace(tmp_path / "ws")
    frame = pd.DataFrame({"region": ["华东", "华北", "华东"], "amount": [100.0, 200.0, 50.0]})
    frame.to_parquet(ws / "inputs" / "sales.parquet")
    return ws


# --------------------------------------------------------------------------- #
# AST 静态守卫
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "code",
    [
        "import os",
        "import sys\nprint(sys.path)",
        "from subprocess import run",
        "import socket",
        "import pty",
        "import ctypes",
        "from pathlib import Path",
        "eval('1+1')",
        "exec('x=1')",
        "compile('1','<s>','eval')",
        "__import__('os')",
        "globals()",
        "locals()",
        "open('x.txt')",
        "obj.__class__",
        "cls.__subclasses__()",
        "from . import secret",
        "getattr(obj, '__globals__')",
    ],
)
def test_static_check_blocks(code):
    report = static_check(code)
    assert not report.ok
    assert report.violations


def test_static_check_allows_safe_code():
    report = static_check(GOOD)
    assert report.ok, report.summary()


def test_static_check_syntax_error_reported():
    report = static_check("def broken(:")
    assert not report.ok
    assert report.violations[0]["category"] == "syntax_error"


# --------------------------------------------------------------------------- #
# 限权运行时
# --------------------------------------------------------------------------- #
def test_run_code_happy_path(tmp_path):
    ws = _make_workspace(tmp_path)
    result = run_code(GOOD, ws, name="happy")
    assert result.ok, result.error
    assert result.summary["metrics"]["gmv"] == 350.0
    assert result.summary["table"]["rows"] == [["all", 350.0]]
    # Windows 子进程无法施加 rlimit/cgroups：limits_enforced 必须如实标注
    import sys

    if sys.platform == "win32":
        assert result.limits_enforced is False
    else:
        assert result.limits_enforced is True


@pytest.mark.parametrize(
    ("code", "threat"),
    [
        ("import importlib\nimportlib.import_module('os')\n", "forbidden-import"),
        ("f = open('data.txt')\n", "open-escape"),
    ],
)
def test_run_code_static_guard_blocks_at_entry(tmp_path, code, threat):
    """run_code 入口静态守卫先拦（双层防线第一层）：模块黑名单 import 与 open 逃逸两形态。"""
    ws = _make_workspace(tmp_path)
    result = run_code(code, ws, name="evil")
    assert not result.ok
    assert "静态校验" in result.error


def test_run_code_import_whitelist(tmp_path):
    ws = _make_workspace(tmp_path)
    code = "import math\nimport json\nimport collections\nsave_summary(metrics={'ok': 1})\n"
    result = run_code(code, ws, name="imports")
    assert result.ok, result.error
    assert result.summary["metrics"]["ok"] == 1


def test_run_code_missing_summary(tmp_path):
    ws = _make_workspace(tmp_path)
    result = run_code("x = 1\nprint(x)\n", ws, name="no_output")
    assert not result.ok
    assert "summary.json" in result.error


def test_run_code_rejects_oversized_table(tmp_path):
    ws = _make_workspace(tmp_path)
    rows = [[i] for i in range(101)]
    code = "save_summary(table={'columns': ['v'], 'rows': " + json.dumps(rows) + "})\n"
    result = run_code(code, ws, name="big")
    assert not result.ok
    assert "100 行上限" in result.error


class _RogueSummaryBackend(SandboxBackend):
    """假后端：向 outputs 直接写入含协议外键的 summary.json（绕过 save_summary 校验）。"""

    name = "rogue-summary"

    def is_available(self) -> bool:
        return True

    def run(
        self,
        script_path: Path,
        workspace: Path,
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> BackendResult:
        (Path(workspace) / "outputs" / "summary.json").write_text(
            json.dumps({"rogue_key": 1}), encoding="utf-8"
        )
        return BackendResult(
            returncode=0,
            stdout="",
            stderr="",
            duration_ms=0.0,
            backend=self.name,
            limits_enforced=False,
        )


def test_run_code_protocol_foreign_key(tmp_path):
    ws = _make_workspace(tmp_path)
    result = run_code("pass\n", ws, name="rogue", backend=_RogueSummaryBackend())
    assert not result.ok
    assert "协议外键" in result.error


def test_run_code_timeout_kills(tmp_path):
    ws = _make_workspace(tmp_path)
    result = run_code("while True:\n    pass\n", ws, name="loop", timeout_seconds=2)
    assert not result.ok
    assert "超时" in result.error


def test_run_code_does_not_reuse_stale_summary(tmp_path):
    """同工作区先后两步：上一步的 summary 不得被下一步当成本步产出。"""
    ws = _make_workspace(tmp_path)
    first = run_code(GOOD, ws, name="step1")
    assert first.ok, first.error
    second = run_code("x = 1\n", ws, name="step2")
    assert not second.ok
    assert "summary.json" in second.error
    assert second.summary is None


def test_run_code_does_not_reuse_stale_echarts(tmp_path):
    """上一步的 echarts_spec 不得被下一步（未画图）沿用。"""
    ws = _make_workspace(tmp_path)
    first = run_code(
        "save_summary(title='第一步')\n"
        "save_echarts_spec({'title': {'text': 't'}, 'series': [{'type': 'bar'}]})\n",
        ws,
        name="chart1",
    )
    assert first.ok and first.echarts_spec is not None
    second = run_code("save_summary(title='第二步')\n", ws, name="chart2")
    assert second.ok, second.error
    assert second.summary["title"] == "第二步"
    assert second.echarts_spec is None


def test_run_code_nonzero_exit_with_partial_summary_fails(tmp_path):
    """脚本写出 summary 后崩溃（非零退出）：必须判失败，严禁回传部分产物。"""

    class _PartialCrashBackend(SandboxBackend):
        name = "partial-crash"

        def is_available(self) -> bool:
            return True

        def run(
            self,
            script_path: Path,
            workspace: Path,
            *,
            timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        ) -> BackendResult:
            (Path(workspace) / "outputs" / "summary.json").write_text(
                json.dumps({"title": "半成品"}), encoding="utf-8"
            )
            return BackendResult(
                returncode=1,
                stdout="",
                stderr="Traceback...\nRuntimeError: boom",
                duration_ms=1.0,
                backend=self.name,
                limits_enforced=False,
            )

    ws = _make_workspace(tmp_path)
    result = run_code("pass\n", ws, name="partial", backend=_PartialCrashBackend())
    assert not result.ok
    assert result.summary is None
    assert "RuntimeError: boom" in result.error


def test_run_code_timeout_with_partial_summary_fails(tmp_path):
    """超时前写出 summary 仍必须判超时失败（不认半截产物）。"""

    class _TimeoutWriteBackend(SandboxBackend):
        name = "timeout-write"

        def is_available(self) -> bool:
            return True

        def run(
            self,
            script_path: Path,
            workspace: Path,
            *,
            timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        ) -> BackendResult:
            (Path(workspace) / "outputs" / "summary.json").write_text(
                json.dumps({"title": "半成品"}), encoding="utf-8"
            )
            return BackendResult(
                returncode=-9,
                stdout="",
                stderr="",
                duration_ms=2.0,
                backend=self.name,
                limits_enforced=False,
                timed_out=True,
            )

    ws = _make_workspace(tmp_path)
    result = run_code("pass\n", ws, name="slow", backend=_TimeoutWriteBackend())
    assert not result.ok
    assert result.summary is None
    assert "超时" in result.error


def test_run_code_rejects_bad_script_name(tmp_path):
    result = run_code("pass", tmp_path, name="../evil")
    assert not result.ok


def test_run_code_echarts_spec_roundtrip(tmp_path):
    ws = _make_workspace(tmp_path)
    code = (
        "save_summary(metrics={'gmv': 1})\n"
        "save_echarts_spec({'title': {'text': 'GMV'}, 'series': [{'type': 'bar'}]})\n"
    )
    result = run_code(code, ws, name="chart")
    assert result.ok, result.error
    assert result.echarts_spec["series"][0]["type"] == "bar"


# --------------------------------------------------------------------------- #
# 后端解析（SANDBOX_BACKEND 配置）：显式传参 > 配置；降级如实留痕
# --------------------------------------------------------------------------- #


class _RecordingBackend(SandboxBackend):
    """记录型假后端：只验证分发正确性，不写产物（下游协议校验必失败）。"""

    name = "recording"

    def __init__(self):
        self.called = False

    def is_available(self) -> bool:
        return True

    def run(
        self,
        script_path: Path,
        workspace: Path,
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> BackendResult:
        self.called = True
        return BackendResult(
            returncode=0,
            stdout="",
            stderr="",
            duration_ms=0.0,
            backend=self.name,
            limits_enforced=False,
        )


def test_run_code_explicit_backend_wins(tmp_path):
    """显式传参优先于 SANDBOX_BACKEND 配置（历史行为逐字不变）。"""
    ws = _make_workspace(tmp_path)
    recording = _RecordingBackend()
    result = run_code("x = 1", ws, backend=recording)
    assert recording.called
    assert result.backend == "recording"


def test_run_code_backend_config_auto_dispatch(monkeypatch, tmp_path):
    """SANDBOX_BACKEND=auto 分发到 default_backend() 的探测结果。"""
    from core.sandbox import api as sandbox_api

    ws = _make_workspace(tmp_path)
    recording = _RecordingBackend()
    monkeypatch.setattr("config.settings.SANDBOX_BACKEND", "auto")
    monkeypatch.setattr(sandbox_api, "default_backend", lambda: recording)
    result = run_code("x = 1", ws)
    assert recording.called
    assert result.backend == "recording"


def test_run_code_backend_config_docker_degrades(monkeypatch, tmp_path):
    """SANDBOX_BACKEND=docker 但 Docker 不可用：如实降级子进程（不静默）。"""
    from core.sandbox.backends import DockerBackend

    ws = _make_workspace(tmp_path)
    monkeypatch.setattr("config.settings.SANDBOX_BACKEND", "docker")
    monkeypatch.setattr(DockerBackend, "is_available", lambda self: False)
    result = run_code("x = 1", ws)
    assert result.backend == "subprocess"


def test_run_code_backend_config_invalid_fails_fast(monkeypatch, tmp_path):
    """非法 SANDBOX_BACKEND 配置：显式抛错（拒绝猜测，不静默回退）。"""
    monkeypatch.setattr("config.settings.SANDBOX_BACKEND", "quantum")
    ws = _make_workspace(tmp_path)
    with pytest.raises(ValueError):
        run_code("x = 1", ws)


def test_default_backend_cached_and_clearable(monkeypatch):
    """Docker 探测结果进程级缓存：多次调用仅探测一次，clear 后重新探测。"""
    from core.sandbox import backends

    calls: list[int] = []

    def _fake_available(self) -> bool:
        calls.append(1)
        return False

    monkeypatch.setattr(backends.DockerBackend, "is_available", _fake_available)
    backends.clear_default_backend_cache()
    try:
        b1 = backends.default_backend()
        b2 = backends.default_backend()
        assert b1 is b2
        assert len(calls) == 1
        backends.clear_default_backend_cache()
        backends.default_backend()
        assert len(calls) == 2
    finally:
        backends.clear_default_backend_cache()


# --------------------------------------------------------------------------- #
# save_summary 参数校验（2026-09-29 线上案例：Coder 把统计 dict 误塞 title 形参）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("code", "threat"),
    [
        # title 非 str（Coder 位置参数误用，dict 直传）
        (
            "save_summary({'week1': {'gmv': 616872.81}, 'week2': {'gmv': 410248.48}})\n",
            "dict-title",
        ),
        # title 为 repr/JSON 串形态（'{' 开头）——防 dump 上屏
        ("save_summary(\"{'total_delta_gmv': -206624.33}\")\n", "repr-like-title"),
    ],
)
def test_run_code_rejects_invalid_title_with_guidance(tmp_path, code, threat):
    """save_summary title 非法形态 => 沙箱精确报错并指引正确用法（反哺自愈）。

    锚定 _bootstrap 校验的两个 or 条件子句：非 str 类型与 '{'/'[' 前缀串。
    """
    ws = _make_workspace(tmp_path)
    result = run_code(code, ws, name="bad_title")
    assert not result.ok
    assert "title" in result.error
    assert "metrics" in result.error  # 指引把统计数据放 metrics/table


def test_run_code_str_title_still_ok(tmp_path):
    """合法中文短语 title 不受校验影响。"""
    ws = _make_workspace(tmp_path)
    code = "save_summary(title='驱动因子分解', metrics={'gmv': 350.0})\n"
    result = run_code(code, ws, name="str_title")
    assert result.ok, result.error
    assert result.summary["title"] == "驱动因子分解"
    assert result.summary["metrics"]["gmv"] == 350.0


# --------------------------------------------------------------------------- #
# 沙箱 duckdb.connect 旁路封堵（十九期 M5，spec §6.1）：取数权只在执行层
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "code",
    [
        "import duckdb\nduckdb.connect('analytics_sandbox.duckdb')",
        "import duckdb as d\nd.connect('x.duckdb')",
        "from duckdb import connect\nconnect('x.duckdb')",
        "from duckdb import connect as c\nc('x.duckdb')",
        "import duckdb\nduckdb.database('x.duckdb')",
    ],
)
def test_static_check_blocks_duckdb_connect_bypass(code):
    """duckdb 直连数仓的旁路必须被静态校验拒绝（AST 守卫拦不住 C 扩展的
    connect 调用，必须在代码层封死；别名绑定形态在导入处按被导入名拦截）。"""
    report = static_check(code)
    assert not report.ok, report.summary()
    assert any("connect" in v["detail"] or "database" in v["detail"] for v in report.violations)


def test_static_check_allows_duckdb_read_parquet():
    """合法用途不受影响：duckdb.read_parquet 模块级调用只读消费 ParquetRef
    导出，不触及 connect/database 旁路调用名（评审收口：正面放行形态锚定）。"""
    code = "import duckdb\ncon = duckdb.read_parquet('inputs/s1.parquet')\n"
    report = static_check(code)
    assert report.ok, report.summary()


def test_static_check_blocks_even_in_memory_connect():
    """connect 调用（含内存库）一律封死，防止以内存连接为跳板。"""
    code = "import duckdb\n" "con = duckdb.connect()  # 内存连接仅用于 read_parquet 消费导出\n"
    report = static_check(code)
    assert not report.ok, "connect 调用（含内存库）一律封死，防止以内存连接为跳板"


def test_static_check_allows_pandas_read_parquet():
    report = static_check("import pandas as pd\ndf = pd.read_parquet('inputs/s1.parquet')")
    assert report.ok, report.summary()
