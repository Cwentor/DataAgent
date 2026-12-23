# 评审报告｜缺陷修复：CI 夜跑沙箱分析偶发假失败——陈旧产物冒充成功 + 子进程 RLIMIT_AS 过紧（2026-12）

> 归档日期：2026-12-23 · 事故窗口：2026-12-23 夜跑（run `51320812093`） · 影响对象：CI `test` / `nightly` 与 `core/sandbox`
> 状态：**已闭环**（根因在 Ubuntu 26.04 Runner 上 80 次压测复现 9 次；修复后 80 次 0 复现，全量 pytest 绿）

---

## 一、一句话结论

两个独立缺陷叠加，把一次偶发的沙箱子进程崩溃放大成了「静默的错误成功」：

1. **根因 A（触发）**：`SubprocessBackend` 在 POSIX 上用 `RLIMIT_AS=1024MB` 限制子进程。`RLIMIT_AS` 计的是**虚拟地址空间**而非 RSS——pandas 3.1 + pyarrow 27 数值栈的地址空间（glibc arena / OpenBLAS / arrow 内存池预留）已贴近 1GB，`read_parquet` 懒建 I/O 线程池时 `pthread_create` 偶发 `EAGAIN`，脚本以 `pyarrow.lib.ArrowException: Failed to launch worker thread: Resource temporarily unavailable` 退出（returncode=1）。
2. **根因 B（放大为静默错答）**：`run_code` 在 `outputs/summary.json` 存在时**完全不看**子进程 `returncode` / `timed_out`，执行前也不清理上一步残留的产物；而同轮多个分析步骤共用一个 `workspace/outputs/`。于是 s3（维度信息增益下钻）崩溃后，`run_code` 读回了 s2（驱动因子分解）留下的 `summary.json`——`s3` 被当作成功，空跑出第二份「驱动因子分解」，`维度信息增益归因` 整段消失且**无任何告警**。

---

## 二、现象

### 2.1 CI 表现

2026-12-23 的 `schedule` 夜跑（run `51320812093`，commit `3f257fd`）中，两个跑全量 pytest 的 job 各挂了一条用例：

| Job | 失败用例 | 报错 |
| --- | --- | --- |
| `test` | `tests/core/test_synthesizer_rebuild.py::test_e2e_explicit_category_dimension_only_drills_category` | `StopIteration`：无「维度信息增益归因」summary |
| `nightly` | `tests/web/test_sse_contract.py::test_sse_frames_identical_across_servers[按地区定位]` | 事件序列在 index 15 少一个 `artifact_emit`（drilldown 的 echarts 未发出） |

两个失败用例的 captured log 都**只有两条查询执行 + 编排完成，零 WARNING / ERROR**——分析步骤「成功」了，但产物不对。

### 2.2 同一提交前 21 天全绿，为什么现在挂

修复前在同一 Runner（ubuntu-26.04，image `20261214.36.1`）上用分支压力脚本（`scripts/_ci_flake_diag.py`，run `51335039585`）循环 80 次诊断类 e2e：

```
FINAL checked=80 anomalies=9        # 约 11% 触发率
```

9 次异常全部是同一形态（节选）：

```
analysis_s3.py rc=1 timed_out=False
stderr: pyarrow.lib.ArrowException: Unknown error: Failed to launch worker thread:
        Resource temporarily unavailable
outputs_before={'summary.json': 1798029811367368995}
outputs_after ={'summary.json': 1798029811367368995}   # mtime 未变：s3 根本没写，读到的是 s2 的旧文件
```

本地不复现的原因：Windows 上 `SubprocessBackend` 不施加 `RLIMIT_AS`（`limits_enforced=False`），该失败只在 Linux CI 出现，且是地址空间余量抖动型偶发——同一提交每日夜跑由绿转红只是概率兑现。

---

## 三、根因与修复

### 3.1 根因 A：`RLIMIT_AS` 1GB 对当前数值栈没有余量

`core/sandbox/backends.py` 的 `SubprocessBackend.memory_limit_mb` 从 1024 调整为 2048（仅 POSIX `RLIMIT_AS`，Docker 后端的 cgroup `--memory 1024m` 不变）。`RLIMIT_AS` 是地址空间硬上限而非 RSS 计量，2048MB 仍是硬顶，对真实内存占用无放宽意图。

### 3.2 根因 B：`run_code` 允许陈旧 / 半成品产物冒充成功（「不吞错」缺口）

`core/sandbox/api.py` 的 `run_code`：

- 执行前清理 `outputs/summary.json` / `outputs/echarts_spec.json`，杜绝同工作区多步复用读到上一步产物；
- 超时 / 非零退出**先于**产物解析即判 `ok=False`（错误信息保留 stderr 末行，如 `沙箱执行失败（returncode=1）：...`），即使 `outputs/` 里已有写了一半的 `summary.json` 也不再回传；
- 新增 4 条单测：陈旧 summary 不复用、陈旧 echarts 不复用、非零退出带半成品 summary 必失败、超时带半成品 summary 必失败；`test_run_code_protocol_foreign_key` 改为经假后端直接落盘 rogue summary（不再依赖「预置旧文件」这一旧契约）。

### 3.3 附：同步修复 Pages 部署工作流

`Pages` workflow（`.github/workflows/pages.yml`）自 2026-11-01（run `41363883648`）起失败：`configure-pages` 报 `Get Pages site failed ... Not Found`——仓库从未启用 GitHub Pages。已通过 API 启用（`build_type=workflow`，站点 `https://cwentor.github.io/DataAgent/`），并 `workflow_dispatch` 验证部署成功（run `51333993494`）。

---

## 四、验证

| 项 | 结果 |
| --- | --- |
| 修复前 Linux 压力复现（run `51335039585`） | 80 次 9 异常（均为 s3 pyarrow EAGAIN + 复用旧 summary） |
| 修复后 Linux 压力验证（run `51336208127`） | **80 次 0 异常**；全量 pytest `1581 passed, 28 skipped` |
| 本地 `tests/core/test_sandbox.py` | 50 passed（含新增 4 条） |
| 本地门禁 | `black --check .` / `ruff check .` / `python scripts/check_docs_links.py` / 全量 pytest |

## 五、经验

- 沙箱子进程的「成功」判定必须认**本步进程自身的退出语义**，不能以工作区里存在某个文件为准——共享 `outputs/` 下，上一步的产物就是这一步的假阳性来源。
- `RLIMIT_AS` 不是内存用量上限：对 CPython + 数值栈这类高虚拟地址占用的运行时，1GB 上限会在建线程等非分配路径上以 `EAGAIN` 形式失败。设限应留出运行时基座余量，或改用计量 RSS 的 cgroup 手段。
