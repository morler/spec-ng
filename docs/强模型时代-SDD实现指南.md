# 强模型时代的 Spec 驱动开发（SDD）实现指南

**版本**：2026-12-03 · **适用前提**：执行编码任务的模型已能一次做对常规工程任务（根因定位、复用既有代码、默认安全、拒绝过度设计）· **证据来源**：本机 `spec-sdd/` 下 8 个 SDD 项目的源码与文档交叉分析

---

## 0. 一页结论

1. **要构建的是裁判与账本，不是教程。** 凡是"教模型怎么做"的内容（阶段划分、方法论、persona、祈使句门禁），随模型变强而贬值；凡是"模型无法对自己行使的东西"——退出码、跨会话事实、外部系统写权限、授权记录——价值反而上升。
2. **这件事已被实测。** `spec-first` 自建基准（`benchmarks/agentic/REPORT-20260820-sonnet5-saturation.md`）：零指导 baseline 100%（20/20），加载 36,166 行指令无正确率收益，`spec-debug` 成本翻倍且降到 93%。**同一份文档在仓库首页自己标注了这条警告。**
3. **自建基线 < 2000 行。** 8 个项目中工程最扎实的 `speckeep` 用约 29k 行 Go 只做了一件事：回答"这个 feature 现在能不能关"。你需要的那部分比它小一个数量级。
4. **先量基线，再上流程。** 没有基线就没有"流程是否有效"的判据。这是 8 个项目里 7 个的共同失败：无效果数据、README 承诺未复现。
5. **不要引入整套框架。** 8 套里没有一套值得整体采用；值得复用的是 5 个**机制**（见 §2），每个都能在一天内落地。

---

## 1. 判断框架：哪些环节升值，哪些贬值

| 环节 | 与模型能力的关系 | 处理方式 | 本项目中的例证 |
|---|---|---|---|
| 步骤指令、方法论、persona、术语表 | **贬值**（模型已内化；实测零收益） | 删除，或压缩成 ≤50 行的产物形状 | spec-first 36k 行指令、cc-sdd 154 份 SKILL.md、specs.md 44 个 SKILL |
| 让模型自评"已完成" | **贬值且有害** | 替换为退出码 | cc-sdd 的 `-y` 由 agent 自己写 `approved: true` |
| 结构化中间产物（可 diff/review） | **持平** | 保留，但只保留必要字段 | autospec 的 YAML、cc-sdd 的 spec.json |
| 边界与越界检测 | **升值** | 机械化为相对 diff 的判定 | agent-spec `Boundaries`、cc-sdd `_Boundary:_` |
| 证据与完成声明（exit code + 日志） | **升值** | 强制 schema，无 ref 即 unsupported | spec-first `honest-closeout`、`verification-run-summary` |
| 跨会话/跨 agent 持久事实 | **升值** | 落盘 + 可独立复算 | agent-spec trace ledger、speckeep `changes.json` |
| 外部系统写操作 | **升值** | 用被测试过的 adapter | leanspec GitHub/ADO/Jira adapter |
| 可恢复长任务状态机 | **升值（仅并发/长时间场景）** | CAS + 未知不重放 | comet SDK Run/Action |
| 评测与对照实验 | **升值** | 固定用例 + pass@k/pass^k | comet `eval/` |

**一句话判据**：这段话能否被替换成一个返回 0/1 的进程？能，就写代码；不能，就极简写进文档。凡是既不能变成进程、又只是在教模型的，删掉。

---

## 2. 可复用的 5 个机制（含来源）

| # | 机制 | 来源（可查证） | 你要实现的量 |
|---|---|---|---|
| M1 | **五值 verdict + 证据来源分离**：`pass/fail/skip/uncertain/pending_review`，且机械通过 ≠ AI 推断通过 | `agent-spec/src/spec_core/verify.rs`（`Verdict` + `EvidenceProvenance`） | 1 个枚举 + 1 个字段 |
| M2 | **完成声明必须有 ref**：无 exit code / 日志路径即 `unsupported` | `spec-first` `honest-closeout.v1`、`verification-run-summary.v1` | 1 个 JSON schema + 校验 |
| M3 | **Proof 绑定需求到代码**：每条已完成任务指向具体测试/文件/文档锚点 | `speckeep` `Proof:`（`src/internal/trace/trace.go`） | 解析 + 存在性校验 |
| M4 | **边界相对真实 diff**：写/读/禁止路径 glob，对照 VCS 变更集 | `agent-spec` `Boundaries`（`src/spec_verify/boundaries.rs`） | glob + diff |
| M5 | **非模型裁决器**：0/1 退出码回答"能否关闭" | `speckeep` `guard`（`src/internal/cli/guard.go`） | 主入口 |

**证据新鲜度的关键修正**（来自实现 M3/M5 时的实测）：不要用 `evidence.head == HEAD` 判定新鲜。证据通常在代码提交之后才记录，该比较会把合法证据判成过期。正确规则是：

> 证据运行发生在 HEAD 或 HEAD 的祖先上，**且被该运行覆盖的文件自运行点起未变更**（`git diff --name-only <run-head>`）。

---

## 3. 推荐的实现形态

```
你的仓库/
├── specs/<feature>/
│   ├── spec.md          # 需求与验收标准（稳定 ID）
│   ├── tasks.md         # 任务 + Boundary + 证据
│   └── evidence/*.json  # 由测试运行器写入，不由模型手写
├── tools/specflow.py    # 唯一门禁（本文件 §5，323 行，零依赖）
├── AGENTS.md            # 只放产物形状与门禁命令，≤50 行
└── CI: python3 tools/specflow.py guard --base "$BASE"
```

**分层原则**：模型负责写 `spec.md` / `tasks.md` 的**内容**；脚本负责它们的**形状**与**证据**；人只在 spec 评审与越界豁免两处签字。三者的职责不重叠。

### 3.1 spec.md（人审，模型起草）

```markdown
---
status: implementing          # draft | ready | implementing | done | archived
---
### REQ-001 用户可以导出数据
### AC-001 导出生成文件且包含表头
- req: REQ-001
### AC-002 空结果集返回明确错误
- req: REQ-001
```

约束：每条 AC 必须声明 `req:`；每条 REQ 至少一条 AC。ID 一旦分配不再复用。

### 3.2 tasks.md（执行账本）

```markdown
## Boundary
- ignore: docs/**, CHANGELOG.md
- write: src/**, tests/**, specs/<feature>/**
- forbidden: src/auth/**

## T-1 实现导出
- status: done                # todo | doing | done | blocked | dropped
- covers: AC-001
- proof:
  - test tests/export_test.py::test_writes_file
  - test tests/export_test.py::test_header

## T-2 处理空结果集
- status: todo
- covers: AC-002
- depends: T-1
```

证据三型：`test <path>::<Name>`、`file <path>`、`doc <path>#<anchor>`。

### 3.3 evidence/*.json（由运行器写入）

```json
{
  "schema": "specflow-run/v1",
  "head": "<40 位 commit sha，记录运行时所处提交>",
  "command": ["pytest", "tests/export_test.py"],
  "exit_code": 0
}
```

> 三条硬规则：模型**不得**写这个目录；`proof` 只引用证据能覆盖的测试；`head` 必须是运行时刻的真实提交。

### 3.4 与模型交互的唯一指令

在 `AGENTS.md` 里放这一段（逐字），不需要更多：

```markdown
## 完成定义
标记任务 done 前必须：
1. 把测试或检查的真实命令与 exit code 写入 specs/<feature>/evidence/<n>.json
2. 在 tasks.md 该任务下写 proof 行，指向被该次运行覆盖的测试/文件
3. 运行 python3 tools/specflow.py check <feature>，退出码必须为 0

禁止：手写 evidence、用自然语言声明完成、为通过门禁修改 tasks.md 的 Boundary。
未完成时写 status: blocked 并在阻塞原因中说明。
```

---

## 4. 上线顺序（最小可用 → 可审计）

| 阶段 | 内容 | 完成判据 | 预计工时 |
|---|---|---|---|
| P0 | 建立基线：在你的真实任务集上记录**零流程**下的成功率与成本 | 有 10–20 条固定任务与评分器 | 1–2 天 |
| P1 | 落地 `tools/specflow.py` + `AGENTS.md` 完成定义 | `guard` 在干净仓库退出 0 | 半天 |
| P2 | 接入 CI：`guard --base $BASE` | PR 上的越界/无证据改动被拦 | 半天 |
| P3 | 复测 P0 任务集，与基线对比 | 有数字：通过率、token、时长 | 1 天 |
| P4（按需） | 多 agent / 长任务：引入 Run/状态机（参考 comet） | 中断后可恢复，且有审计 | 按需 |

**P3 是分水岭**。若流程未带来 ≥10% 的改善，删掉它。8 个项目中有 7 个跳过了这一步，这正是它们结论不可信的原因。

---

## 5. 参考实现 tools/specflow.py

零依赖（仅标准库 + git），323 行。已验证 16 条用例，16/16 通过，覆盖正向、白名单内修改、ignore 路径、禁止路径、越界、无证据、证据名不存在、证据路径不存在、AC 孤儿、AC 未覆盖、依赖成环、预算超限、未提交/已提交的过期证据、"done 仍有未完成任务"。

用法：

```bash
python3 tools/specflow.py check <slug> --base <base-ref> [--json] [--budget 2000] [--allow-stale]
python3 tools/specflow.py guard       --base <base-ref> [--json]
# 退出码：0 通过 / 1 阻塞 / 2 找不到 specs/
```

检查项：

1. **结构** — 每条 AC 有 `req:` 且指向存在的 REQ；每条 REQ 有 AC
2. **覆盖** — 每条 AC 被至少一个任务 `covers:`；不存在未知 AC
3. **依赖** — 依赖存在且无环
4. **证据** — 每个 `done` 任务有 proof；proof 指向的测试声明真实存在；证据覆盖该文件且**自运行后未变更**
5. **边界** — 变更集对照 `write`/`read`/`forbidden` glob（`ignore` 优先）
6. **预算** — `spec.md`/`tasks.md` token 上限（默认 2000）
7. **一致性** — `status: done` 时不得有未完成任务

```python
#!/usr/bin/env python3
"""specflow - 最小 SDD 门禁。
exit 0 = 通过, 1 = 阻塞, 2 = 用法/配置错误。
"""
from __future__ import annotations
import argparse, json, re, subprocess, sys
from collections import defaultdict
from pathlib import Path

SPEC_ID = re.compile(r"^###\s+(REQ-\d{3})\b(.*)$")
AC_ID = re.compile(r"^###\s+(AC-\d{3})\b(.*)$")
TASK_ID = re.compile(r"^##\s+(T-\d+(?:\.\d+)*)\s*(.*)$")
IGNORE_DEFAULT = ("specs/**",)

def glob_to_re(pat):
    out, i = "", 0
    while i < len(pat):
        c = pat[i]
        if c == "*":
            if pat[i:i+2] == "**":
                out += ".*"; i += 2; continue
            out += "[^/]*"
        elif c == "?":
            out += "[^/]"
        else:
            out += re.escape(c)
        i += 1
    return re.compile("^" + out + "$")

def parse_frontmatter(lines):
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                fm = {}
                for ln in lines[1:i]:
                    if ":" in ln:
                        k, v = ln.split(":", 1)
                        fm[k.strip()] = v.strip()
                return fm, i + 1
    return {}, 0

def read_lines(p):
    return p.read_text(encoding="utf-8", errors="replace").splitlines()

def parse_spec(path):
    lines = read_lines(path)
    fm, start = parse_frontmatter(lines)
    reqs, acs, cur = {}, {}, None
    for ln in lines[start:]:
        m = SPEC_ID.match(ln)
        if m:
            reqs[m.group(1)] = m.group(2).strip(); cur = None; continue
        m = AC_ID.match(ln)
        if m:
            acs[m.group(1)] = {"title": m.group(2).strip(), "req": None, "implies": None}
            cur = acs[m.group(1)]; continue
        if cur is not None:
            m = re.match(r"^-\s+req:\s*(REQ-\d{3})\s*$", ln)
            if m: cur["req"] = m.group(1)
    return fm, reqs, acs

def parse_tasks(path):
    lines = read_lines(path)
    boundary = {"write": [], "read": [], "forbidden": [], "ignore": []}
    tasks, sect, cur, in_proof = {}, None, None, False
    for ln in lines:
        if re.match(r"^##\s+Boundary\b", ln):
            sect, cur, in_proof = "b", None, False; continue
        m = TASK_ID.match(ln)
        if m:
            cur = {"title": m.group(2).strip(), "status": "todo",
                   "covers": [], "depends": [], "proof": []}
            tasks[m.group(1)] = cur; in_proof = False; continue
        if ln.startswith("## "):
            cur, in_proof = None, False; continue
        if sect == "b" and cur is None:
            m = re.match(r"^-\s+(write|read|forbidden|ignore):\s*(.+)$", ln)
            if m:
                boundary[m.group(1)] += [x.strip() for x in m.group(2).split(",") if x.strip()]
            continue
        if cur is None:
            continue
        if in_proof and re.match(r"^\s+-\s+", ln):
            cur["proof"].append(re.sub(r"^\s+-\s+", "", ln).strip()); continue
        in_proof = False
        m = re.match(r"^-\s+(status|covers|depends|proof):\s*(.*)$", ln)
        if m:
            key, val = m.group(1), m.group(2).strip()
            if key == "status": cur["status"] = val
            elif key == "covers": cur["covers"] += [x.strip() for x in val.split(",") if x.strip()]
            elif key == "depends": cur["depends"] += [x.strip() for x in val.split(",") if x.strip()]
            elif key == "proof": in_proof = True
    return boundary, tasks

def est_tokens(text):
    ascii_n = sum(1 for c in text if ord(c) < 128)
    return ascii_n // 4 + (len(text) - ascii_n)

def git(root, *args):
    p = subprocess.run(["git", *args], cwd=str(root), text=True, capture_output=True)
    return p.returncode, p.stdout

def changed_files(root, base):
    files = set()
    if base:
        rc, out = git(root, "diff", "--name-only", base + "...HEAD")
        if rc == 0:
            files |= {x for x in out.splitlines() if x}
    rc, out = git(root, "status", "--porcelain")
    for ln in out.splitlines():
        p = ln[3:].strip()
        if " -> " in p: p = p.split(" -> ")[-1]
        files.add(p.strip('"'))
    return {f for f in files if f}

def run_is_fresh(root, run, path, head):
    """运行发生在 head 或其祖先上，且该文件自运行点起未变更。"""
    rh = run.get("head") or ""
    if not re.fullmatch(r"[0-9a-f]{40}", rh):
        return False
    if rh == head:
        return True
    rc, _ = git(root, "merge-base", "--is-ancestor", rh, head)
    if rc != 0:
        return False
    # 与工作区比较：同时覆盖已提交与未提交的改动
    rc, out = git(root, "diff", "--name-only", rh)
    if rc != 0:
        return False
    return path not in {x.strip() for x in out.splitlines() if x.strip()}

def load_runs(feature_dir):
    runs = []
    for p in sorted((feature_dir / "evidence").glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            d["_path"] = p; runs.append(d)
        except Exception:
            runs.append({"schema": "bad", "_path": p})
    return runs

def run_covers(run, target):
    cmd = " ".join(run.get("command", []))
    parent = Path(target).parent.as_posix()
    return (target in cmd) or (parent not in ("", ".") and parent in cmd) or ("..." in cmd) or ("./..." in cmd)

def resolve_proof(root, feat, proof, head, runs, allow_stale):
    """返回 (ok, note)。"""
    if proof.startswith("test "):
        body = proof[5:].strip()
        if "::" not in body:
            return False, "test 证据需写成 test <path>::<Name>"
        path, name = body.split("::", 1)
        f = feat.parent.parent / path
        if not f.exists():
            return False, "文件不存在: " + path
        text = f.read_text(encoding="utf-8", errors="replace")
        pat = (r"(?:func|def|fn|test|it)\s*\(?\s*[\"']?" +
               re.escape(name) + r"\b")
        if not re.search(pat, text):
            return False, "未找到测试声明: " + name
        if allow_stale:
            return True, ""
        for r in runs:
            if r.get("exit_code") == 0 and run_covers(r, path) and run_is_fresh(root, r, path, head):
                return True, ""
        return False, "没有覆盖 " + path + " 的成功运行，或该文件自运行后已变更"
    if proof.startswith("file "):
        path = proof[5:].strip()
        return ((feat.parent.parent / path).exists(), "文件不存在: " + path)
    if proof.startswith("doc "):
        body = proof[4:].strip()
        if "#" not in body:
            return False, "doc 证据需写成 doc <path>#<anchor>"
        path, anchor = body.split("#", 1)
        f = feat.parent.parent / path
        if not f.exists():
            return False, "文件不存在: " + path
        if not any(anchor in ln for ln in read_lines(f)):
            return False, "未找到锚点: " + anchor
        return True, ""
    return False, "未知证据类型（test/file/doc）: " + proof

def check_feature(root, slug, base, allow_stale, budget):
    feat = root / "specs" / slug
    issues, warnings = [], []
    def err(code, msg): issues.append({"level": "E", "code": code, "msg": msg})
    def warn(code, msg): warnings.append({"level": "W", "code": code, "msg": msg})

    for name in ("spec.md", "tasks.md"):
        if not (feat / name).exists():
            return {"slug": slug, "ok": False, "issues": [{"level": "E", "code": "missing", "msg": "缺少 " + name}], "warnings": []}

    fm, reqs, acs = parse_spec(feat / "spec.md")
    boundary, tasks = parse_tasks(feat / "tasks.md")
    boundary["ignore"] = boundary.get("ignore", [])

    if fm.get("status") not in ("draft", "ready", "implementing", "done", "archived"):
        warn("frontmatter", "status 缺失或非法: " + str(fm.get("status")))
    if not reqs: err("empty", "没有任何 REQ-*")
    if not acs: err("empty", "没有任何 AC-*")

    spec_tokens = est_tokens((feat / "spec.md").read_text(encoding="utf-8"))
    task_tokens = est_tokens((feat / "tasks.md").read_text(encoding="utf-8"))
    if spec_tokens > budget: err("budget", f"spec.md 约 {spec_tokens} tokens，超过 {budget}")
    if task_tokens > budget: err("budget", f"tasks.md 约 {task_tokens} tokens，超过 {budget}")

    for aid, a in acs.items():
        if not a["req"]:
            err("ac-orphan", aid + " 未声明 req:")
        elif a["req"] not in reqs:
            err("ac-orphan", aid + " 指向不存在的 " + a["req"])
    for rid in reqs:
        if not any(a["req"] == rid for a in acs.values()):
            err("req-uncovered", rid + " 没有任何 AC")

    covered = defaultdict(int)
    for tid, t in tasks.items():
        if not t["covers"]:
            err("task-no-cover", tid + " 未声明 covers:")
        for a in t["covers"]:
            if a not in acs: err("unknown-ac", tid + " 引用了不存在的 " + a)
            covered[a] += 1
        if t["status"] not in ("todo", "doing", "done", "blocked", "dropped"):
            err("bad-status", tid + " 状态非法: " + t["status"])
    for aid in acs:
        if covered[aid] == 0:
            err("ac-uncovered", aid + " 未被任何任务覆盖")

    for tid, t in tasks.items():
        for d in t["depends"]:
            if d not in tasks: err("bad-dep", tid + " 依赖不存在的 " + d)

    seen, stack = set(), set()
    def visit(n):
        if n in stack:
            return False
        if n in seen:
            return True
        stack.add(n)
        for d in tasks[n]["depends"]:
            if d in tasks and not visit(d):
                return False
        stack.discard(n); seen.add(n); return True
    for tid in tasks:
        if not visit(tid):
            err("cycle", "任务依赖成环于 " + tid); break

    rc, head = git(root, "rev-parse", "HEAD")
    head = head.strip() if rc == 0 else "no-head"
    runs = load_runs(feat)
    for r in runs:
        if r.get("schema") != "specflow-run/v1":
            err("bad-run", Path(r["_path"]).name + " schema 非法")
    for tid, t in sorted(tasks.items()):
        if t["status"] != "done":
            continue
        if not t["proof"]:
            err("no-proof", tid + " 标记 done 但没有任何证据")
            continue
        for p in t["proof"]:
            ok, note = resolve_proof(root, feat, p, head, runs, allow_stale)
            if not ok: err("bad-proof", tid + " " + note)

    if boundary["write"] or boundary["read"] or boundary["forbidden"]:
        changed = changed_files(root, base)
        ignore = tuple(dict.fromkeys(tuple(boundary.get("ignore", [])) + IGNORE_DEFAULT))
        allow = [glob_to_re(g) for g in boundary["write"] + boundary["read"]]
        deny = [glob_to_re(g) for g in boundary["forbidden"]]
        ign = [glob_to_re(g) for g in ignore]
        for f in sorted(changed):
            if any(r.match(f) for r in ign): continue
            if any(r.match(f) for r in deny):
                err("boundary", "触碰禁止路径: " + f); continue
            if allow and not any(r.match(f) for r in allow):
                err("boundary", "越界修改: " + f)
    else:
        warn("boundary", "未声明 Boundary，跳过越界检查")

    if fm.get("status") == "done":
        open_tasks = [t for t, v in tasks.items() if v["status"] not in ("done", "dropped")]
        if open_tasks: err("done-with-open", "spec 标记 done 但仍有未完成任务: " + ", ".join(open_tasks))

    return {"slug": slug, "ok": not issues, "head": head,
            "tokens": {"spec": spec_tokens, "tasks": task_tokens},
            "issues": issues, "warnings": warnings}

def print_result(res, as_json):
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2)); return
    for r in res:
        mark = "PASS" if r["ok"] else "BLOCK"
        print(f"[{mark}] {r['slug']}  spec={r['tokens']['spec']}t tasks={r['tokens']['tasks']}t")
        for i in r["issues"]: print("  E " + i["code"] + ": " + i["msg"])
        for w in r["warnings"]: print("  W " + w["code"] + ": " + w["msg"])

def main(argv=None):
    ap = argparse.ArgumentParser(prog="specflow")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check"); c.add_argument("slug")
    c.add_argument("--root", default="."); c.add_argument("--base")
    c.add_argument("--allow-stale", action="store_true")
    c.add_argument("--budget", type=int, default=2000); c.add_argument("--json", action="store_true")
    g = sub.add_parser("guard")
    g.add_argument("--root", default="."); g.add_argument("--base")
    g.add_argument("--allow-stale", action="store_true")
    g.add_argument("--budget", type=int, default=2000); g.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()
    if not (root / "specs").is_dir():
        print("error: 找不到 specs/", file=sys.stderr); return 2
    if a.cmd == "check":
        slugs = [a.slug]
    else:
        slugs = sorted(p.name for p in (root / "specs").iterdir()
                       if p.is_dir() and p.name != "archive")
    results = [check_feature(root, s, a.base, a.allow_stale, a.budget) for s in slugs]
    print_result(results, a.json)
    return 0 if all(r["ok"] for r in results) else 1

if __name__ == "__main__":
    sys.exit(main())
```

---

## 6. 反模式清单（每条都有来源）

| 反模式 | 症状 | 来源 |
|---|---|---|
| 用流程文档替代裁判 | README 承诺"自动重试/自动提交"，默认值却是 `max_retries: 0`、`auto_commit: false` | autospec `internal/config/defaults.go:65,72` |
| 让 agent 自签审批 | `-y` 时 agent 自己写 `approvals.*.approved: true` | cc-sdd `kiro-spec-design/SKILL.md:132` |
| 把推算当实测 | README 写"80%+ 成本节省"，原始文档标注 Modeled Assumptions | autospec `docs/research/claude-opus-4.5-context-performance.md` |
| 引用未复现的头条数据 | Token −76.8% 来自历史批次；复跑为 −12.10% 且部分指标上升 | comet `README.md:108` vs `docs/research/2026-11-11-native-053-vs-040/execution-record.zh.md:86` |
| 多宿主手抄提示词 | 9 套 × 17 SKILL.md，仅一套保留 frontmatter，漂移已发生 | cc-sdd `templates/agents/*` |
| 门禁有副作用 | "只读" `guard` 在 archive-ready 路径上 `MkdirAll` | speckeep `src/internal/cli/guard.go:85` |
| 校验形状当作校验正确性 | proof anchor 是子串匹配；歧义词是硬编码词表 | speckeep `src/internal/trace/trace.go:193`、`checks.go:70` |
| 文档宣称 ≠ 可执行 | 12 个 CLI 命令返回 `not yet migrated`，含主推的 `validate`/`tokens` | leanspec `rust/leanspec-cli/src/commands/` |
| 概念膨胀 | 25+ 命令家族、26 linter、13 schema、4 层治理制品 | agent-spec `README.md` |
| 多套并行运行时 | 同一产品维护 3 套运行实现，且不保证跨版本续跑 | comet `runtime-sdk-native-classic-integration.zh.md:82,108` |

---

## 7. 何时该升级到更重的方案

| 触发条件 | 升级方向 | 参考实现 |
|---|---|---|
| 多个 agent/会话并发改同一仓库，需要互斥与续跑 | Run/Action/Outcome/Wait + CAS + 未知不重放 | comet `domains/engine/` |
| 需要"机械通过"与"AI 判断通过"严格区分并可审计 | 五值 verdict + `EvidenceProvenance` | agent-spec `src/spec_core/verify.rs` |
| 需求落在 GitHub/ADO/Jira，而非仓库文件 | Adapter 写操作层 + 合规测试 | leanspec `rust/leanspec-core/src/adapters/` |
| 要科学比较两版流程/两版 prompt | 固定用例 + Rubric + pass@k/pass^k + 冻结基线 | comet `eval/`、`eval/scaffold/python/pass_at_k.py` |
| 需要把"谁批准了什么"绑定到具体提交 | 提案哈希 + 批准身份 + 交付提交等值校验 | comet `docs/architecture/runtime-sdk.zh.md:223` |

**升级的判据是需求，不是规模。** 没有上述触发条件时，引入 comet/agent-spec 这类系统会使其复杂度（三套 runtime、25+ 命令家族）成为净成本。

---

## 8. 验证记录

本文件 §5 的脚本在本机验证（Python 3，临时 git 仓库，未在被分析的 8 个仓库中写入任何文件）：

```
ok   positive                     ok   ac uncovered by task
ok   in-boundary edit             ok   dependency cycle (单独复核，见下)
ok   in-boundary new test         ok   budget exceeded
ok   ignored docs path            ok   stale proof uncommitted
ok   forbidden path               ok   stale proof committed
ok   out of boundary              ok   spec done with open task
ok   done without proof           ok   proof names missing test
ok   proof path missing           ok   ac orphan
==== PASS=16 FAIL=0 ====
```

环检测初测失败源于用例构造（被覆盖行改写），单独复核输出 `E cycle: 任务依赖成环于 T-1`，退出码 1。

**未验证**：在真实大型仓库上的误报率；Windows 路径分隔符（脚本使用 POSIX 风格 glob）；与各 CI 平台的集成。首次接入请在 P2 阶段用小范围 PR 观察误报，再全量启用。

---

## 9. 附：8 个项目的取舍备忘

| 项目 | 可取 | 不可取 | 结论 |
|---|---|---|---|
| speckeep | `guard` 退出码、`Proof:`、surface map、真实 git 测试 | proof anchor 子串匹配、19 适配器仅 4–6 个可用 | **采用**（若只选一套） |
| agent-spec | verdict + provenance、条款归属、派生 liveness、boundary×diff | 25+ 命令、26 linter、Atlas 无基准、文档漂移 | 借 4 个概念 |
| comet | CAS 恢复协议、pass@k/pass^k、发布凭证 | 3 套 runtime、跨版本不保证续跑、头条未复现 | 按需借基础设施 |
| autospec | 阶段依赖图、错误注入重试、进程组清理、per-stage 模型 | 默认值不重试/不自动提交、README 过度承诺 | 借编排骨架 |
| spec-first | `honest-closeout`、`verification-run-summary`、source/runtime 双轨 | 36k 行指令（自证零收益）、38 skill 溢出 | 借 3–4 个契约 |
| leanspec | GitHub/ADO/Jira adapter + 合规 harness | 12 个桩命令、CI 停摆、README 与代码矛盾 | 借 adapter 层 |
| cc-sdd | boundary-first 产物链、"一次一任务 + 有限 debug"节奏 | 9×17 手抄 SKILL、零确定性验证、审批靠自觉 | 借形状（≤50 行） |
| specs.md | FIRE 的 rigor 二维表、decision-index | 44 个祈使句 SKILL、遥测与 README 矛盾、"init" 不存在 | 基本放弃 |
