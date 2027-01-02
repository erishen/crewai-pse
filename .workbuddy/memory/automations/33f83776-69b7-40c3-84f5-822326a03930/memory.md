# watch-pr-11596 定时只读检查记录

## 2026-12-31 16:05 (GMT+8)
- 执行 `python3 scripts/watch-pr-11596.py`（默认只读），退出码 2，双死结未解除。
- PR #11596 仍为 open / merged=False；本仓锁定 crewai=1.15.33、litellm=1.100.4、filelock=4.7.0；Dependabot open 告警 0 条。
- 额外只读探测 PyPI 最新 crewai 稳定版时网络超时（未重试）；脚本在 PR 未合并时按设计不查询 PyPI 修复版。
- 未执行 --apply / --clear-alerts / uv sync / 任何 git 写操作，工作区无新增改动。

## 2026-12-31 22:05 (GMT+8)
- 执行 `python3 scripts/watch-pr-11596.py`（默认只读），退出码 2，双死结仍未解除。
- PR #11596 仍 open / merged=False；本仓锁定 crewai=1.15.33、litellm=1.100.4、filelock=4.7.0；Dependabot open 告警 0 条。
- 额外只读探测：PyPI crewai JSON 接口两次超时（15s/45s，未重试循环），改由 GitHub releases/latest 取得上游最新 tag=1.15.56（非 PyPI 直证）；脚本在 PR 未合并时按设计不查询 PyPI 修复版。
- 未执行 --apply / --clear-alerts / uv sync / 任何 git 写操作，工作区无新增改动。

## 2027-01-01 10:00 (GMT+8)
- 执行 `python3 scripts/watch-pr-11596.py`（默认只读），退出码 2，双死结未解除。
- PR #11596 仍 open / merged=False；本仓锁定 crewai=1.15.33、litellm=1.100.4、filelock=4.7.0；Dependabot open 告警 0 条。
- 额外只读探测成功：PyPI 最新稳定版 crewai=1.15.56（2026-12-27 发布），其 litellm extra 仍钉 `litellm<1.105.4,>=1.105.3`，尚无允许 >=1.115.0 的修复版。
- 未执行 --apply / --clear-alerts / uv sync / 任何 git 写操作，工作区无新增改动。

## 2027-01-01 10:10 (GMT+8)
- 执行 `python3 scripts/watch-pr-11596.py`（默认只读），退出码 2，双死结未解除。
- PR #11596 仍 open / merged=False；本仓锁定 crewai=1.15.33、litellm=1.100.4、filelock=4.7.0；Dependabot open 告警 0 条。
- 额外只读探测 PyPI 最新稳定版 crewai=1.15.56（2026-12-27 发布），litellm extra 仍钉 `litellm<1.105.4,>=1.105.3`，无允许 >=1.115.0 的修复版（首次 20s 超时，单次 60s 探测成功，无重试循环）。
- 未执行 --apply / --clear-alerts / uv sync / 任何 git 写操作，工作区无新增改动。

## 2027-01-01 16:05 (GMT+8)
- 执行 `python3 scripts/watch-pr-11596.py`（默认只读），退出码 2，双死结未解除。
- PR #11596 仍 open / merged=False；本仓锁定 crewai=1.15.33、litellm=1.100.4、filelock=4.7.0；Dependabot open 告警 0 条。
- 额外只读探测：PyPI crewai JSON 单次 45s 读超时（未重试循环）；改用 GitHub releases/latest 取得上游最新 tag=1.15.56（2026-12-27 发布，非 PyPI 直证）。
- 未执行 --apply / --clear-alerts / uv sync / 任何 git 写操作，工作区无新增改动。

## 2027-01-02 16:05 (GMT+8)
- 执行 `python3 scripts/watch-pr-11596.py`（默认只读），退出码 2，双死结未解除。
- PR #11596 仍 open / merged=False；本仓锁定 crewai=1.15.33、litellm=1.100.4、filelock=4.7.0；Dependabot open 告警 0 条。
- 额外单次只读探测 PyPI 成功：最新稳定版 crewai=1.15.56，litellm extra 仍钉 `litellm<1.105.4,>=1.105.3`，尚无允许 >=1.115.0 的修复版。
- 未执行 --apply / --clear-alerts / uv sync / 任何 git 写操作，工作区无新增改动。
