"""将 ARTICLES_DIR 中的文章归档到 wordpress-tools/articles/{zh,en}/，并重建各平台副本与关键词索引。

用法:
    python archive.py <项目名>

独立于发布流程，可在发布后按需手动执行。归档会把 pse/ 下的源文章搬入
wordpress-tools/articles/，随后本地重建 juejin/segmentfault/wechat 副本并刷新
关键词索引（仅本地构建，不调平台 API、不需要凭据）。
"""

import json
import os
import shutil
import subprocess
import sys
import tarfile
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

BASE = Path(__file__).parent
load_dotenv(BASE.parent.parent / ".env")
ARTICLES_DIR = Path(os.getenv("ARTICLES_DIR", ""))
WP_TOOLS_DIR = Path(os.getenv("WP_TOOLS_DIR", ""))
PROJECTS_FILE = BASE / "projects.json"
PUBLISHED_FILE = BASE / "projects-published.json"


def _on_disk_keys() -> set:
    """Projects that still have an article body under articles/{zh,en}.

    A project may be absent from both projects.json and projects-published.json
    yet still be archivable (e.g. `legacy`): its body lives on disk. Deriving
    keys from the filenames keeps the executor in step with the sidecar's
    "projects.json ∪ body-on-disk" rule instead of rejecting a valid name with
    a bare usage error.
    """
    keys = set()
    if not WP_TOOLS_DIR:
        return keys
    for lang in ("zh", "en"):
        # 已归档区（articles/{zh,en}）+ 待归档区（articles/pse/{zh,en}）都要扫。
        # 归档前正文只在 pse/ 里；只扫已归档区会让 pse-only 项目（legacy、nsgm-cli）
        # 在 main() 守卫处被误判成非法项目名 → 用法错误退出 → 永远归档不掉。
        # 待归档文件可能用连字符名（nsgm-cli-zh.md），故 stem 同时归一 _/-。
        for sub in (lang, f"pse/{lang}"):
            d = WP_TOOLS_DIR / "articles" / sub
            if not d.is_dir():
                continue
            for f in d.glob(f"*-{lang}.md"):
                stem = f.name[: -(len(lang) + 4)]  # strip "-zh.md" / "-en.md"
                key = stem.replace("_", "-")
                if key:
                    keys.add(key)
    return keys


def _load_projects() -> dict:
    pending = {}
    if PROJECTS_FILE.exists():
        with open(PROJECTS_FILE, encoding="utf-8") as f:
            pending = json.load(f)
    published = {}
    if PUBLISHED_FILE.exists():
        with open(PUBLISHED_FILE, encoding="utf-8") as f:
            published = json.load(f)
    # body-on-disk only adds keys; never override metadata from the json files.
    for key in _on_disk_keys():
        pending.setdefault(key, {})
    return {**published, **pending}


def rebuild_platform_copies(wp_tools_dir: Path, slug: str) -> None:
    """归档后重建 juejin/segmentfault/wechat 副本并刷新关键词索引。

    仅跑本地构建（不调平台 API、不需要凭据）：
      - gen_keywords_index.py        刷新关键词索引
      - build-juejin-from-zh.mjs      重建掘金副本
      - build-segmentfault.mjs        重建思否副本
      - wechat-convert.js             本地转微信 HTML 副本（不建草稿/不发布）
    任一步失败仅告警，不中断整体归档。
    """
    local_steps = [
        (["python3", "tools/gen_keywords_index.py"], "关键词索引"),
        (["node", "src/publish/build-juejin-from-zh.mjs"], "掘金副本"),
        (["node", "src/publish/build-segmentfault.mjs"], "思否副本"),
    ]
    for cmd, label in local_steps:
        try:
            r = subprocess.run(cmd, cwd=wp_tools_dir, capture_output=True, text=True, timeout=300)
            if r.returncode == 0:
                print(f"  ✅ {label} 重建完成")
            else:
                print(f"  ⚠️ {label} 重建失败(exit {r.returncode}):\n{r.stderr[-2000:]}")
        except Exception as e:  # noqa: BLE001
            print(f"  ⚠️ {label} 重建异常: {e}")

    # 微信 HTML 副本（本地转换，不调 API/不建草稿）。
    # 微信公众号仅中文，故只转 zh 源；en 源不建微信副本。
    src = wp_tools_dir / "articles" / "zh" / f"{slug}-zh.md"
    if src.exists():
        try:
            r = subprocess.run(
                ["node", "src/wechat/wechat-convert.js", f"articles/zh/{slug}-zh.md"],
                cwd=wp_tools_dir, capture_output=True, text=True, timeout=300,
            )
            if r.returncode == 0:
                print("  ✅ 微信副本重建完成（仅 zh）")
            else:
                print(f"  ⚠️ 微信副本重建失败:\n{r.stderr[-1500:]}")
        except Exception as e:  # noqa: BLE001
            print(f"  ⚠️ 微信副本重建异常: {e}")
    else:
        print("  ⏭️ 微信副本跳过（无 zh 源）")


def _backup_pse_files(slug: str):
    """归档前把该项目在 pse/ 里的源文件打包快照，落 WP_TOOLS_DIR/.archive_backup/。

    动机：articles/* 被 wordpress-tools 的 .gitignore 忽略（不在版本控制），
    而归档用 shutil.move 把正文从 pse 搬进 articles/{zh,en} 且同名会覆盖，一旦误归档
    （如未发布稿被过早归档）无法用 git 回退。这里 tar 一份，覆盖也留得住原件。
    只备份、不阻断：失败仅告警继续。文件名 _/- 混用，故四种候选名都试。
    """
    if not WP_TOOLS_DIR or not ARTICLES_DIR:
        return None
    hy = slug.replace("_", "-")
    files = []
    for lang in ("zh", "en"):
        for cand in (f"{slug}-{lang}.md", f"{slug}.md", f"{hy}-{lang}.md", f"{hy}.md"):
            p = ARTICLES_DIR / lang / cand
            if p.exists() and (p, f"{lang}/{cand}") not in files:
                files.append((p, f"{lang}/{cand}"))
    if not files:
        return None
    try:
        bdir = WP_TOOLS_DIR / ".archive_backup"
        bdir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        out = bdir / f"pse-{ts}-{slug}.tgz"
        with tarfile.open(out, "w:gz") as tf:
            for p, arcname in files:
                tf.add(p, arcname=arcname)
        return out
    except Exception as e:  # noqa: BLE001 — 备份尽力而为，绝不因它中断归档
        print(f"  ⚠️ pse 源快照失败（不阻断归档）：{e}")
        return None


def main():
    projects = _load_projects()
    if len(sys.argv) < 2 or sys.argv[1] not in projects:
        print("用法: python archive.py <项目名>")
        print(f"可用项目: {', '.join(projects.keys())}")
        sys.exit(1)

    project_key = sys.argv[1]
    slug = project_key.replace("-", "_")
    slug_zh = f"{slug}-zh"
    slug_en = f"{slug}-en"

    if not WP_TOOLS_DIR or not WP_TOOLS_DIR.exists():
        print("❌ 请设置 WP_TOOLS_DIR 环境变量指向 wordpress-tools 目录")
        sys.exit(1)

    if not ARTICLES_DIR:
        print("❌ ARTICLES_DIR 未设置")
        sys.exit(1)
    # 保证 pse/ 目录结构（含 zh/en 子目录）始终存在，归档只移走具体文章，不删目录
    for lang in ("zh", "en"):
        (ARTICLES_DIR / lang).mkdir(parents=True, exist_ok=True)

    archived = 0
    # 搬动前先快照 pse 源（articles 不在 VCS、shutil.move 同名覆盖 → 需自带回退件）。
    backup = _backup_pse_files(slug)
    if backup:
        print(f"  💾 归档前已快照 pse 源 → {backup}")
    for lang in ("zh", "en"):
        canonical = slug_zh if lang == "zh" else slug_en  # 下划线规范名，dest 始终用它
        # 源文件名历史上 _/- 混用（rattle_vs_lume vs nsgm-cli）。按规范下划线名找，
        # 找不到再退到连字符名与无语言后缀的旧名；dest 统一落到下划线规范名，
        # 使后续 build-juejin-from-zh（SLUG_ZH=下划线）能读到归档副本。
        candidates = [
            ARTICLES_DIR / lang / f"{canonical}.md",
            ARTICLES_DIR / lang / f"{slug}.md",
            ARTICLES_DIR / lang / f"{canonical.replace('_', '-')}.md",
            ARTICLES_DIR / lang / f"{project_key}.md",
            ARTICLES_DIR / lang / f"{project_key}-{lang}.md",
        ]
        src = next((c for c in candidates if c.exists()), None)
        if src is None:
            print(f"  ⏭️  {lang} 文章不存在，跳过")
            continue
        dest_dir = WP_TOOLS_DIR / "articles" / lang
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"{canonical}.md"
        if src.name != f"{canonical}.md":
            print(f"  ♻️  {lang} 源名 {src.name} → 归一为 {canonical}.md")
        # 归档即搬走工作副本：源码移动到 wordpress-tools/articles/{zh,en} 供
        # juejin/segmentfault/wechat 构建读取。translate/publish 在 pse/ 缺源时
        # 会从 wordpress-tools/articles/ 回读（见 run.py / publish.py 兜底逻辑），
        # 因此归档后无需保留 pse/ 副本。
        shutil.move(src, dest)
        print(f"  📁 {lang} 已归档（移走）→ {dest}")
        archived += 1

    if archived > 0 and WP_TOOLS_DIR and WP_TOOLS_DIR.exists():
        print("\n🔄 重建各平台副本 + 关键词索引...")
        rebuild_platform_copies(WP_TOOLS_DIR, slug)
    elif archived == 0:
        print("\n⚠️ 没有文件被归档，跳过副本重建")

    print(f"\n📊 归档完成: {archived} 篇（pse/ 目录结构保留，文件已移走）")


if __name__ == "__main__":
    main()
