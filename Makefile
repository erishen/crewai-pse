# uv 会把"解析时用的索引"写进 uv.lock（每个包的 registry + 每个产物 URL），而本机
# shell 里常驻 UV_DEFAULT_INDEX=<国内镜像>；在此索引下锁会被判成"需要更新"，于是
# 任何一次 uv 解析都会重新解析并顺手把镜像地址写回锁——刚清理过的锁会被下一次
# make 覆盖。这里强制钉官方索引（用 :=，因为 ?= 会沿用环境里已有的镜像值）；
# 真需要镜像加速时命令行显式覆盖：make <target> UV_DEFAULT_INDEX=<镜像地址>
export UV_DEFAULT_INDEX := https://pypi.org/simple

.PHONY: install lint test clean articles articles-free articles-paid publish archive translate translate-free translate-hub translate-agnes translate-paid validate discover sync-links check-links

# 出网代理：优先用环境里已有的 WP_PROXY（容器部署会注入 host.docker.internal 形态），
# 未设置时回退读 .env 的 WP_PROXY（本机默认，换端口只改 .env 一处）。
# 原先 shell 里是 7890 已失效，会导致发布/调外部 API 时 ECONNREFUSED 127.0.0.1:7890；
# 这里导出正确的端口，覆盖 shell 里的旧值，axios(node)/uv 均会沿用。
# ⚠️ 必须用 ?=（不能是 :=）：makefile 赋值会压过环境变量，容器里注进来的 WP_PROXY
# 会被 .env 的 127.0.0.1:7897 覆盖成容器内死地址（2026-09-16 实测 make -p 确认）。
WP_PROXY ?= $(shell grep '^WP_PROXY=' .env 2>/dev/null | cut -d= -f2)
export WP_PROXY
export HTTP_PROXY := $(WP_PROXY)
export HTTPS_PROXY := $(WP_PROXY)

# --frozen：运行时按 lockfile 安装，绝不改写 uv.lock（否则本机镜像源会把 lock 重写成
# 阿里云地址）；环境需要变更时走 `make install`，不一致会直接报错而不是静默对齐。
PY := uv run --frozen python
P ?= $(shell grep '^DEFAULT_PROJECT=' .env 2>/dev/null | cut -d= -f2)
# 归档后顺带在各平台目录重建该文章的副本（staging，等下次发平台时用最新源）
NODE ?= node
WP_TOOLS_DIR ?= $(shell grep '^WP_TOOLS_DIR=' .env 2>/dev/null | cut -d= -f2)
# 项目 key(rag-task-service) -> zh 文件名(rag_task_service-zh)
SLUG_ZH = $(shell echo "$(P)" | tr '-' '_')-zh

install:
	uv sync

# ruff 与 pytest 都在 optional-dependencies 的 dev extra 里，而 $(PY) 是
# `uv run --frozen python`（不带 extra），所以这两个目标必须自己声明 extra，
# 否则 make test 会直接报 No module named pytest。
lint:
	uv run --frozen --extra dev ruff check src/ tasks/ scripts/

test: ## 运行 pipeline/ 单元测试（tasks/project-articles）
	cd tasks/project-articles && uv run --frozen --extra dev python -m pytest -q

clean:
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	rm -rf .crewai/ dist/ *.egg-info tasks/project-articles/.src_cache

# 默认用免费 free 模型（成本敏感模式）
articles articles-free: ## CrewAI 撰写项目技术文章（默认 free 免费）用法: make articles [P=llamaindex-pse] [FLAGS=--publish]
	@set -a; [ -f .env ] && . ./.env; set +a; \
	OPENAI_API_KEY=$$FREE_KEY \
	OPENAI_MODEL=openai/free-2.0-flash \
	OPENAI_BASE_URL=$$FREE_BASE_URL \
	$(PY) tasks/project-articles/run.py $(P) $(FLAGS)

articles-paid: ## CrewAI 撰写项目技术文章（付费 deepseek，质量优先）用法: make articles-paid [P=...] [FLAGS=...]
	$(PY) tasks/project-articles/run.py $(P) $(FLAGS)

# 默认走本机 tsm-hub 网关：模型别名在网关侧做 failover，客户端只持自己的 sk-tr key
translate translate-free translate-hub: ## 仅翻译已有中文文章（默认 tsm-hub 网关）用法: make translate [P=llamaindex-pse]
	@set -a; [ -f .env ] && . ./.env; set +a; \
	OPENAI_API_KEY=$$HUB_KEY \
	OPENAI_MODEL=$$HUB_MODEL \
	OPENAI_BASE_URL=$$HUB_BASE_URL \
	$(PY) tasks/project-articles/run.py $(P) --translate

translate-agnes: ## 旧免费源 agnes（token 已整体失效，仅留档）用法: make translate-agnes [P=...]
	@set -a; [ -f .env ] && . ./.env; set +a; \
	OPENAI_API_KEY=$$FREE_KEY \
	OPENAI_MODEL=openai/free-2.0-flash \
	OPENAI_BASE_URL=$$FREE_BASE_URL \
	$(PY) tasks/project-articles/run.py $(P) --translate

translate-paid: ## 仅翻译（付费 deepseek，质量优先）用法: make translate-paid [P=...]
	$(PY) tasks/project-articles/run.py $(P) --translate

publish: validate ## 发布文章到线上（自动先校验，校验通过后发布）用法: make publish [P=llamaindex-pse]
	$(PY) tasks/project-articles/publish.py $(P) $(FLAGS)

archive: ## 归档文章到 wordpress-tools，并重建 juejin/segmentfault/wechat 副本 + 关键词索引 用法: make archive [P=rag-task-service]
	$(PY) tasks/project-articles/archive.py $(P)
	@if [ -n "$(WP_TOOLS_DIR)" ] && [ -d "$(WP_TOOLS_DIR)" ]; then \
	  cd "$(WP_TOOLS_DIR)" && \
	  $(NODE) src/publish/build-juejin-from-zh.mjs $(SLUG_ZH).md && \
	  $(NODE) src/publish/build-segmentfault.mjs $(SLUG_ZH) && \
	  $(NODE) src/wechat/wechat-convert.js $(SLUG_ZH).md ; \
	  python3 tools/gen_keywords_index.py ; \
	else \
	  echo "⚠️ 未设置/不存在 WP_TOOLS_DIR，跳过 juejin/segmentfault/wechat 副本重建与关键词索引更新"; \
	fi
	@echo "🧹 清理 $(P) 的源码镜像缓存"
	@rm -rf tasks/project-articles/.src_cache/$(P) && echo "  已删除 .src_cache/$(P)/" || echo "  .src_cache/$(P)/ 不存在，跳过"

validate: ## 发布前校验文章正确性 用法: make validate [P=rag-platform]
	$(PY) tasks/project-articles/validate.py $(P)

discover: ## 扫描大项目下有 github remote 的子项目，建议加入 projects.json 用法: make discover [FLAGS=--add]
	$(PY) tasks/project-articles/discover_projects.py $(FLAGS)

# README 文章回链：projects-published.json 是唯一真相源。
# sync 写入各项目本地 README（幂等），check 只读校验（exit!=0 可直接挂 CI/pre-commit）。
# 发布流水线的最后一步应是 make check-links。
# 用 python3 而非 $(PY)/uv run：两脚本纯 stdlib 零依赖；uv 启动会探测写
# ~/.cache/uv，在 resolve-studio harness 的 Seatbelt 沙箱（仅可写 cwd+tmp）
# 下被拒，且 uv 冷启动可能撞 shell 工具 15s 超时。
sync-links: ## 同步 erishen.cn 文章回链到各项目 README 用法: make sync-links [FLAGS=--dry]
	python3 tasks/project-articles/sync_readme_backlinks.py $(FLAGS)

check-links: ## 只读校验各项目 README 回链完整性（29 项全绿才 exit 0）
	python3 tasks/project-articles/check_readme_links.py
