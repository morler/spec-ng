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
