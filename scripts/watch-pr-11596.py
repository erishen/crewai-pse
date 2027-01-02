#!/usr/bin/env python3
"""跟踪 crewAIInc/crewAI PR #11596，合并发版后解除 litellm/filelock 双死结并清空告警。

背景（2026-12-27 实证）：
  crewai 1.15.34~1.15.56 精确钉 litellm >=1.105.3,<1.105.4，
  litellm 1.105.3 强制 filelock<4.0，与本仓 filelock>=4.3.0 死锁。
  上游 PR #11596（Fixes #11593）把 litellm 升到 1.115.0（允许 filelock 4.x），
  并同步调整 boto3/aiobotocore 约束。合并并发版后本仓即可一次升级清空告警。

安全纪律：
  - 默认 --check 只读，不改动任何文件、不调用写 API。
  - --apply 只在本地改 pyproject.toml/uv.lock 并跑 lint/test，绝不 commit/push。
  - --clear-alerts 只在本地依赖已修复时执行，且只处理 litellm 相关告警，
    不动 orjson/pillow 等其他 tolerable_risk 告警。
  - 刷 uv.lock 请在本机执行（沙箱出口到 pypi.org 元数据常超时；
    用国内镜像会把全锁文件 source 重写造成污染，脚本会强制官方源并校验）。

用法：
  python3 scripts/watch-pr-11596.py                     # 只读检查当前状态
  python3 scripts/watch-pr-11596.py --watch             # 轮询直到 PR 合并且修复版发布
  python3 scripts/watch-pr-11596.py --apply             # 本地升级依赖并验证（不 push）
  python3 scripts/watch-pr-11596.py --clear-alerts      # 清掉 dependabot ignore 与 litellm 告警
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = ROOT / "pyproject.toml"
UV_LOCK = ROOT / "uv.lock"
DEPABOT_YML = ROOT / ".github" / "dependabot.yml"

REPO = "erishen/crewai-pse"
UPSTREAM_PR = 11596
ISSUE = 11593
MIN_LITELLM = (1, 115, 0)
MIN_FILELOCK = (4, 3, 0)
PYPI_INDEX = "https://pypi.org/simple"


def run(cmd, *, cwd=ROOT, check=True, capture=True, env=None):
    """执行命令，返回 CompletedProcess；失败时打印 stderr 并退出。"""
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
        text=True,
    )
    if check and proc.returncode != 0:
        print(f"[ERROR] {' '.join(cmd)} -> rc={proc.returncode}", file=sys.stderr)
        if proc.stderr:
            print(proc.stderr.strip()[:2000], file=sys.stderr)
        sys.exit(1)
    return proc


def gh_api(path, method="GET", payload=None):
    """调用 gh api，返回解析后的 JSON；写操作需显式传 method/payload。"""
    cmd = ["gh", "api", "-X", method, path]
    if payload is not None:
        cmd += ["--input", "-"]
    proc = subprocess.run(
        cmd,
        input=json.dumps(payload) if payload is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"gh api {method} {path} failed: {proc.stderr.strip()[:500]}")
    out = proc.stdout.strip()
    return json.loads(out) if out else None


def pypi_json(pkg, version=None):
    """直连官方 PyPI JSON API，显式绕过 http_proxy 避免本机代理污染。"""
    url = f"https://pypi.org/pypi/{pkg}/{version}/json" if version else f"https://pypi.org/pypi/{pkg}/json"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, headers={"User-Agent": "crewai-pse-pr11596-watcher/1.0"})
    with opener.open(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def ver_tuple(s):
    """把 PEP440 版本号转为可比较的整数元组；预发布返回 None。"""
    if re.search(r"(a|b|rc|dev|post)\d*", s, re.I):
        return None
    parts = re.findall(r"\d+", s)
    return tuple(int(p) for p in parts[:3]) if parts else None


def litellm_pin_allows_115(requires_dist):
    """判断 crewai[litellm] 的 litellm 约束是否允许 >=1.115.0。"""
    for item in requires_dist or []:
        if not item.startswith("litellm") or 'extra == "litellm"' not in item:
            continue
        spec = item.split(";", 1)[0].removeprefix("litellm").strip()
        upper = re.search(r"<(\d+(?:\.\d+)*)", spec)
        if upper and ver_tuple(upper.group(1)) and ver_tuple(upper.group(1)) < MIN_LITELLM:
            return False
        lower = re.search(r">=(\d+(?:\.\d+)*)|~=(\d+(?:\.\d+)*)", spec)
        if lower:
            base = ver_tuple(lower.group(1) or lower.group(2))
            if base and base < MIN_LITELLM:
                # 例如 >=1.100.4,<2.0 虽允许 1.115.0，但也会允许旧版本，需要看实际 lock 解析；
                # 这里保守判为不合格，避免误判未修的 pin 范围。
                return False
        return True
    return False


def find_fixed_release():
    """从最新 crewai 稳定版往前找第一个 litellm pin 允许 1.115.0 的版本。"""
    data = pypi_json("crewai")
    versions = sorted(
        (k for k in data["releases"] if ver_tuple(k) is not None),
        key=ver_tuple,
        reverse=True,
    )
    for v in versions[:10]:
        try:
            info = pypi_json("crewai", v)["info"]
        except Exception:
            continue
        if litellm_pin_allows_115(info.get("requires_dist")):
            return v, info.get("requires_dist") or []
    return None, []


def litellm_filelock_ok():
    """确认 litellm 1.115.x 的 filelock 约束允许 >=4.3.0。"""
    info = pypi_json("litellm", "1.115.0")["info"]
    for item in info.get("requires_dist") or []:
        if item.startswith("filelock"):
            spec = item.split(";", 1)[0]
            upper = re.search(r"<(\d+(?:\.\d+)*)", spec)
            if upper and ver_tuple(upper.group(1)) and ver_tuple(upper.group(1)) <= (4, 0):
                return False, spec
            return True, spec
    return False, "not found"


def lock_versions():
    """从 uv.lock 读取 crewai / litellm / filelock 版本及源。"""
    text = UV_LOCK.read_text(encoding="utf-8")
    result = {}
    pattern = (
        r'\[\[package\]\]\nname = "([^"]+)"\nversion = "([^"]+)"\n'
        r'(?:source = \{ registry = "([^"]+)" \}\n)?'
    )
    for m in re.finditer(pattern, text):
        name, version, source = m.group(1), m.group(2), m.group(3)
        if name in ("crewai", "litellm", "filelock"):
            result[name] = (version, source or "")
    return result


def alerts_list():
    """查询 Dependabot 告警（含已关闭）。"""
    return gh_api(f"repos/{REPO}/dependabot/alerts?per_page=100&state=all") or []


def print_status(pr, fixed_version, locked, all_alerts):
    print("=== PR #11596 ===")
    print(f"  state={pr.get('state')} merged={pr.get('merged')} merged_at={pr.get('merged_at')}")
    print(f"  title={pr.get('title')}")
    print(f"  url=https://github.com/crewAIInc/crewAI/pull/{UPSTREAM_PR}")
    print("=== 上游修复版 ===")
    if fixed_version:
        print(f"  首个允许 litellm>=1.115.0 的 crewai 版本: {fixed_version}")
    else:
        print("  尚未发布（PR 未合并，或合并后还未发版）")
    print("=== 本仓 uv.lock ===")
    for pkg in ("crewai", "litellm", "filelock"):
        v, src = locked.get(pkg, ("?", ""))
        print(f"  {pkg}={v}  source={src}")
    open_alerts = [a for a in all_alerts if a.get("state") == "open"]
    litellm_alerts = [a for a in all_alerts if a.get("dependency", {}).get("package", {}).get("name") == "litellm"]
    print("=== Dependabot 告警 ===")
    print(f"  open={len(open_alerts)}")
    for a in litellm_alerts:
        ghsa = a["security_advisory"]["ghsa_id"]
        print(f"  #{a['number']} {a['state']} reason={a.get('dismissed_reason')} ghsa={ghsa}")


def do_apply(fixed_version):
    """本地升级依赖并跑验证；不 commit、不 push。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = ROOT / ".data" / f"deps-backup-{stamp}"
    backup.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PYPROJECT, backup / "pyproject.toml")
    shutil.copy2(UV_LOCK, backup / "uv.lock")
    print(f"[backup] {backup}")

    text = PYPROJECT.read_text(encoding="utf-8")
    new_text, n = re.subn(
        r'"crewai\[litellm\]>=1\.14,<2\.0"',
        f'"crewai[litellm]>={fixed_version},<2.0"',
        text,
    )
    if n != 1:
        print("[ERROR] 未能在 pyproject.toml 中定位 crewai 依赖，请手工检查", file=sys.stderr)
        sys.exit(1)
    PYPROJECT.write_text(new_text, encoding="utf-8")

    env = os.environ.copy()
    for k in (
        "UV_DEFAULT_INDEX", "UV_INDEX_URL", "UV_EXTRA_INDEX_URL",
        "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy",
    ):
        env.pop(k, None)
    env["UV_DEFAULT_INDEX"] = PYPI_INDEX
    print("[uv] uv sync --upgrade-package crewai --upgrade-package litellm")
    run(["uv", "sync", "--upgrade-package", "crewai", "--upgrade-package", "litellm"], env=env)

    locked = lock_versions()
    cv = ver_tuple(locked.get("crewai", ("0",))[0])
    lv = ver_tuple(locked.get("litellm", ("0",))[0])
    fv = ver_tuple(locked.get("filelock", ("0",))[0])
    if not (cv and cv >= ver_tuple(fixed_version)):
        print(f"[ERROR] crewai 未升到 {fixed_version}（实际 {locked.get('crewai')}）", file=sys.stderr)
        sys.exit(1)
    if not (lv and lv >= MIN_LITELLM):
        print(f"[ERROR] litellm 未升到 >=1.115.0（实际 {locked.get('litellm')}）", file=sys.stderr)
        sys.exit(1)
    if not (fv and fv >= MIN_FILELOCK):
        print(f"[ERROR] filelock 被拉回 <4.3.0（实际 {locked.get('filelock')}）", file=sys.stderr)
        sys.exit(1)
    if any("tuna" in src or "tsinghua" in src for _, src in locked.values()):
        print("[ERROR] uv.lock 被国内镜像污染，请还原后在本机官方源重跑", file=sys.stderr)
        sys.exit(1)

    print("[make] lint / test")
    run(["make", "lint"], env=env)
    run(["make", "test"], env=env)
    print("=== 升级完成，未 commit/push ===")
    print("下一步（经你明确确认后）：git add pyproject.toml uv.lock .github/dependabot.yml && git commit && git push")
    print(f"如需回滚：cp {backup}/pyproject.toml . && cp {backup}/uv.lock . && uv sync --frozen")


def do_clear_alerts(fixed_version, allow_unpushed=False):
    """移除 dependabot.yml 的 litellm ignore，并把 litellm 告警从 tolerable_risk 标为 fix_started。"""
    locked = lock_versions()
    cv = ver_tuple(locked.get("crewai", ("0",))[0])
    lv = ver_tuple(locked.get("litellm", ("0",))[0])
    fv = ver_tuple(locked.get("filelock", ("0",))[0])
    if not (cv and cv >= ver_tuple(fixed_version) and lv and lv >= MIN_LITELLM and fv and fv >= MIN_FILELOCK):
        print(f"[ERROR] 本地依赖尚未包含修复版（crewai>={fixed_version}），先运行 --apply", file=sys.stderr)
        sys.exit(1)
    if not allow_unpushed:
        local = run(["git", "rev-parse", "HEAD"]).stdout.strip()
        remote = run(["git", "rev-parse", "origin/main"]).stdout.strip()
        if local != remote:
            print("[ERROR] 修复尚未 push 到 origin/main；push 后重跑或传 --allow-unpushed", file=sys.stderr)
            sys.exit(1)

    yml = DEPABOT_YML.read_text(encoding="utf-8")
    if re.search(r'^\s*-\s*dependency-name:\s*"litellm"', yml, re.M):
        # 删除 ignore 块及其 preceding 注释
        new_yml, n = re.subn(r"\n\s*ignore:\n(?:[ \t]*#.*\n|[ \t]*-.*\n)*", "\n", yml)
        if n != 1:
            print("[ERROR] 无法自动移除 dependabot.yml 的 ignore 块，请手工编辑", file=sys.stderr)
            sys.exit(1)
        DEPABOT_YML.write_text(new_yml, encoding="utf-8")
        print("[dependabot.yml] 已移除 litellm ignore")

    for a in alerts_list():
        if a.get("dependency", {}).get("package", {}).get("name") != "litellm":
            continue
        if a.get("dismissed_reason") == "tolerable_risk":
            gh_api(
                f"repos/{REPO}/dependabot/alerts/{a['number']}",
                method="PATCH",
                payload={"state": "dismissed", "dismissed_reason": "fix_started"},
            )
            print(f"[alert #{a['number']}] tolerable_risk -> fix_started")

    open_alerts = [a for a in alerts_list() if a.get("state") == "open"]
    print(f"=== 复查：Dependabot open 告警 {len(open_alerts)} 条 ===")
    for a in open_alerts:
        print(f"  #{a['number']} {a['dependency']['package']['name']} {a['security_advisory']['ghsa_id']}")


def main():
    p = argparse.ArgumentParser(description="跟踪 PR #11596 并在合并发版后清空 crewai-pse 告警")
    p.add_argument("--watch", action="store_true", help="轮询直到 PR 合并且修复版发布")
    p.add_argument("--interval", type=int, default=300, help="--watch 轮询间隔秒数（默认 300）")
    p.add_argument("--timeout", type=int, default=0, help="--watch 超时秒数（0=不限，默认）")
    p.add_argument("--apply", action="store_true", help="本地升级依赖并跑 lint/test（不 commit/push）")
    p.add_argument("--clear-alerts", action="store_true", help="移除 litellm ignore 并更新告警状态")
    p.add_argument("--allow-unpushed", action="store_true", help="--clear-alerts 允许修复尚未 push")
    args = p.parse_args()

    start = time.monotonic()
    while True:
        pr = gh_api(f"repos/crewAIInc/crewAI/pulls/{UPSTREAM_PR}")
        fixed_version = None
        if pr.get("merged"):
            ok, spec = litellm_filelock_ok()
            print(f"[litellm 1.115.0] filelock 允许 4.x={ok} ({spec})")
            if ok:
                fixed_version, _ = find_fixed_release()
        locked = lock_versions()
        print_status(pr, fixed_version, locked, alerts_list())

        ready = bool(pr.get("merged") and fixed_version)
        if not args.watch or ready:
            break
        if args.timeout and time.monotonic() - start >= args.timeout:
            print("[timeout] 等待结束，PR 仍未合并发版")
            sys.exit(2)
        print(f"[watch] 等待 {args.interval}s 后重试（Ctrl-C 退出）...", flush=True)
        time.sleep(args.interval)

    if not ready:
        print(f"[status] issue #{ISSUE} 的双死结尚未解除，维持 crewai 1.15.33 + filelock>=4.3.0")
        sys.exit(2)

    if args.apply:
        do_apply(fixed_version)
    if args.clear_alerts:
        do_clear_alerts(fixed_version, allow_unpushed=args.allow_unpushed)


if __name__ == "__main__":
    main()
