<div align="center">

# 🥗 NutriPilot

**面向日常饮食决策与个人饮食管理的多智能体（Multi-Agent）全栈产品**

[![Python 3.12+](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![LangGraph](https://img.shields.io/badge/Orchestration-LangGraph-1F6B4E)](https://langchain-ai.github.io/langgraph/)
[![FastAPI](https://img.shields.io/badge/Backend-FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React 19](https://img.shields.io/badge/Frontend-React_19_+_TypeScript-3178C6?logo=react&logoColor=white)](web/)
[![MCP](https://img.shields.io/badge/Protocol-MCP_Streamable_HTTP-D97736)](https://modelcontextprotocol.io/)
[![Infrastructure](https://img.shields.io/badge/Infra-PostgreSQL_%C2%B7_Redis_%C2%B7_Qdrant-2F6D8C)](#-系统架构)

*可控的多智能体规划 · 确定性过敏原门禁 · 可追溯营养依据 · 温馨自然食谱风交互体验*

[核心能力](#-核心能力) · [系统架构](#-系统架构) · [快速开始](#-快速开始) · [质量检查与评测](#-质量检查与评测基线) · [文档索引](#-文档索引) · [边界说明](#-安全与诚实边界)

</div>

---

## ✨ 核心能力

NutriPilot 对标 **CookHero** 产品完整度构建日常饮食决策与饮食管理全链路，覆盖从餐食推荐、个人食谱、实际记餐到只读扩展与持久会话的完整闭环：

| 领域 | 核心功能 | 设计与可靠性保障 |
| :--- | :--- | :--- |
| **🤖 AI 饮食决策与扩展** | `Intent` / `Planner` / `Recommendation` 分层协作、做法查询、按轮次授权的**联网搜索 & 深度研究**、**自定义只读 MCP Server** 与**只读专家子代理** | 结构化工具白名单规划、AES-256-GCM 凭据加密与 SSRF 防护、只读两层门禁、独立 Worker 持久会话（切页/刷新/重启不中断） |
| **🍽️ 日常饮食管理** | **SVG 热量环与宏量仪表**、文字/照片记餐草稿拆分、包装标签核对、营养目标时间线、**周餐单**（单日聚焦与整周复制）、**私人食谱 & 个人食物库** | 未知数值绝不填充为 0、估算与已验证营养明确隔离、高风险写入需 **Human-in-the-loop** 预览确认与乐观锁防并发覆盖 |
| **🧠 长期画像与记忆** | 饮食目标/口味/忌口/过敏原维护、字段修改溯源与并发版本锁、结构化长期记忆（烹饪习惯/厨房设备/家庭作息等）与菜品反馈 | 画像过敏原与食品自身过敏原独立标注不互推；支持单轮会话记忆**逻辑遗忘**与**物理擦除** |
| **🎨 温馨自然食谱风前端** | 顶部 5 Tab 主导航（对话 / 饮食记录 / 周餐单 / 私人食谱 / 饮食偏好）+ 右上角独立 **⚙️ 设置中心**、统一**右侧滑出抽屉**与步骤卡片表单 | 默认对普通用户清爽收敛；开启**开发者模式**后按需解锁调用链回放（Trace）与离线质量评估面板，全断点适配桌面至 `320px` 窄屏 |

---

## 🏗️ 系统架构

### 1. 全局分层架构

![NutriPilot 系统分层架构](docs/assets/system-architecture.svg)

### 2. 在线对话 LangGraph 执行主干

![NutriPilot 在线对话 LangGraph 执行主干](docs/assets/agent-workflow.svg)

### 3. 核心分层与代码目录对照

| 架构层次 | 核心代码路径 | 主要职责与关键机制 |
| :--- | :--- | :--- |
| **前端应用层** | [web/src/features/](web/src/features/) | 温馨自然食谱风 5 Tab 工作台、独立设置中心（`settings`）、Slide-over Drawer 表单、SSE 流式渲染与断线恢复 |
| **API 与任务调度层** | [src/nutripilot/api/](src/nutripilot/api/) · [src/nutripilot/application/](src/nutripilot/application/) · [src/nutripilot/worker.py](src/nutripilot/worker.py) | FastAPI 接口、令牌/本地单人鉴权、幂等与乐观锁校验、独立 Worker 持久队列消费与 SSE 重放 |
| **多智能体编排与安全层** | [src/nutripilot/agent/](src/nutripilot/agent/) · [src/nutripilot/safety/](src/nutripilot/safety/) · [src/nutripilot/model_gateway/](src/nutripilot/model_gateway/) | LangGraph 单一编排图、Token/耗时预算门禁、`RiskGuard` / `OutputGuard` 过敏原与出处核验、高风险写入预览确认 |
| **记忆与检索层** | [src/nutripilot/memory/](src/nutripilot/memory/) · [src/nutripilot/retrieval/](src/nutripilot/retrieval/) | 会话摘要压缩、长期画像与记忆管理（逻辑遗忘 / 物理擦除）、Qdrant 向量检索与 BGE / Lexical 重排 |
| **工具与只读扩展层** | [src/nutripilot/tools/](src/nutripilot/tools/) · [apps/nutrition_mcp/](apps/nutrition_mcp/) | 饮食/餐单/私人食谱本地工具、Streamable HTTP Nutrition MCP、Tavily 联网研究、AES-256-GCM 凭据加密与外部只读 MCP / 专家子代理 |
| **基础设施与评测层** | [src/nutripilot/infrastructure/](src/nutripilot/infrastructure/) · [src/nutripilot/tracing/](src/nutripilot/tracing/) · [src/nutripilot/evaluation/](src/nutripilot/evaluation/) | PostgreSQL / Redis / Qdrant 适配、`FencedCheckpointer` 节点级恢复、Trace 调用链回放与 60 场景离线评测基线 |

> **双运行形态**：Docker 生产/持久模式（`web` + `api` + `worker` + `nutrition-mcp` + `postgres` + `redis` + `qdrant`）与离线演示模式（内存存储 + 进程内 MCP + `FakeModelGateway` / Hashing 向量）共用同一套领域模型与 LangGraph 编排核心。

---

## 🚀 快速开始

### 获取代码

```powershell
git clone https://github.com/roman1115/nutripilot.git
cd nutripilot
```

> 若目标仓库或目录名不同，请同步替换上述 URL 与 `cd` 目录。

### 方式一：Docker Compose 本地全栈运行（推荐）

前置条件：Docker Desktop（Windows / macOS / Linux）。

1. **准备环境变量 `.env`**（可从 `.env.example` 或 `.env.showcase.example` 复制修改）：
   - 填写模型与向量/检索配置（例如 DashScope `MODEL_API_KEY`、`MODEL_NAME=qwen-plus`、`MCP_INTERNAL_TOKEN`）。
   - **本地单人使用免密设置**：由于 Compose 默认运行在 `APP_MODE=docker` 下，未配置访问令牌时建议在 `.env` 添加：
     ```env
     API_LOCAL_USER_ID=1
     ```
     （如需启用多用户令牌鉴权，则不设 `API_LOCAL_USER_ID`，改配 32 位以上随机令牌 `API_ACCESS_TOKENS={"your-32+-char-token":1}`。）
   - 如需开启对话页「联网搜索 / 深度研究」，配置 `WEB_RESEARCH_PROVIDER=tavily` 与 `TAVILY_API_KEY`；如需保存自定义只读 MCP 鉴权密钥，配置 `EXTENSIONS_SECRET_KEY`。

2. **构建并启动完整服务栈**：

   ```powershell
   docker compose up -d --build
   ```

3. **访问入口**（请使用 `localhost` 以匹配默认 `WEB_ORIGIN` CORS 配置）：
   - **Web 前端**：<http://localhost:5173>
   - **API 文档**：<http://localhost:8000/docs>
   - **健康检查**：<http://localhost:8000/health/ready>

4. **停止服务（保留数据库与向量卷）**：

   ```powershell
   docker compose down
   ```

> [!WARNING]
> 切勿在需要保留历史数据时使用 `docker compose down -v`，`-v` 会清空 `postgres_data`、`redis_data`、`qdrant_data` 与 `runtime_data` 持久化卷。

---

### 方式二：离线演示模式（零 API Key / 无需 Docker）

使用 `FakeModelGateway`、Hashing Embedder、Lexical Reranker、内存存储与进程内 MCP Transport，适合快速浏览界面或无网络调试（停止进程后内存业务数据重置）。

- **macOS / Linux 首次安装并启动**（需 Node.js 22.12+）：

  ```bash
  python3 -m pip install --target .runtime/tools uv
  .runtime/tools/bin/uv sync --python 3.12 --extra dev --frozen
  npm --prefix web ci
  sh scripts/start_demo.sh
  ```

- **Windows PowerShell**：

  ```powershell
  .\scripts\start_demo.ps1
  # 停止演示服务
  .\scripts\stop_demo.ps1
  ```

---

### 方式三：持久化演示 / 真实展示与手动开发启动

<details>
<summary>展开查看：持久化演示模式、真实展示启动器、持久会话并发与手动本地调试命令</summary>

#### 1. 持久化演示模式（Fake 模型 + Docker 基础设施）

```bash
USER_TIMEZONE=Asia/Shanghai sh scripts/start_demo.sh --mode persistent --api-port 8005 --web-port 5177 --mcp-port 8011
```

Windows 可执行 `.venv\Scripts\python.exe scripts/demo_launcher.py --mode persistent --foreground`；业务数据、Checkpoint 与事件保存至 PostgreSQL/Redis/Qdrant。

#### 2. 真实模型求职展示模式（Qwen + BGE + Streamable HTTP）

```powershell
Copy-Item .env.showcase.example .env
# 编辑 .env，填写 MODEL_API_KEY 与随机 MCP_INTERNAL_TOKEN
.\scripts\start_showcase.ps1
# 停止
.\scripts\stop_showcase.ps1
```

可通过 `.venv/bin/python scripts/verify_showcase.py --probe-only` 单独探活模型接口权限。

#### 3. 手动开发启动

```powershell
# 终端 1：API
.\.venv\Scripts\python.exe -m uvicorn apps.api.main:app --host 127.0.0.1 --port 8000

# 终端 2：独立 Worker（PostgreSQL 持久化模式需要）
APP_MODE=docker .\.venv\Scripts\python.exe -m nutripilot.worker

# 终端 3：前端开发服务器
npm --prefix web run dev -- --host 127.0.0.1 --port 5173
```

#### 4. 持久会话与并发机制

- 独立聊天 Worker 默认支持**全局并发 4、每用户并发 3、同会话串行 1**（每用户最多 20 个未结束排队任务）；
- 浏览器只负责提交任务与订阅 SSE 事件，切页、切会话、刷新或短时断网均不取消服务端生成，Worker 崩溃重启后从已落盘节点边界恢复；
- 高风险写入必须校验用户身份、预览版本及幂等键，已完成的数据写入不会被「停止生成」撤销。

</details>

---

## 🧪 质量检查与评测基线

```powershell
# 后端代码检查与类型检查
.\.venv\Scripts\python.exe -m ruff check src apps tests scripts migrations
.\.venv\Scripts\python.exe -m mypy -p nutripilot -p apps
.\.venv\Scripts\python.exe -m pytest --cov=nutripilot --cov=apps

# 前端类型检查与生产构建
npm --prefix web run typecheck
npm --prefix web run build

# Fake 模型离线回归基线（60/60，仅验证流程、工具契约与安全规则）
.\.venv\Scripts\python.exe -m nutripilot.evaluation.cli --label fake-model-baseline-v2
```

> [!NOTE]
> Fake 模型回归（`60/60`）仅验证固定场景的编排流程、工具契约与安全规则，**不等同于真实大模型准确率**；真实模型评测需单独在真实环境运行并记录模型名、Prompt 版本、Token 与延迟数据。

---

## 📚 文档索引

| 文档 | 内容摘要 |
| :--- | :--- |
| [CURRENT_STATUS.md](CURRENT_STATUS.md) | 各阶段交付进度、最新实测结果、未覆盖边界与下一步计划 |
| [AGENTS.md](AGENTS.md) | 仓库协作规范、技术栈边界与数据/安全开发准则 |
| [项目设计与实现方案.md](项目设计与实现方案.md) | 系统总体设计基线 |
| [data/README.md](data/README.md) | 7,802 条食材营养记录（USDA / 日本成分表等）与 100 道来源菜谱说明 |
| [实施基线](docs/diet-management-implementation-spec-2026-11-11.md) · [验收矩阵](docs/diet-management-acceptance-2026-11-12.md) | 饮食管理功能契约、工作包分解与本地验收证据 |
| [饮食运维与备份恢复](docs/diet-operations-2026-11-12.md) | `scripts/backup_diet.py` 备份与恢复操作条件 |
| [私人食谱设计](docs/personal-recipes-design-2026-11-30.md) · [验收记录](docs/personal-recipes-acceptance-2026-11-30.md) | 个人食谱/食材独立归属与安全合规校验 |
| [长期画像与记忆设计](docs/profile-memory-management-design-2026-12-07.md) · [验收记录](docs/profile-memory-management-acceptance-2026-12-07.md) | 并发版本、字段溯源、长期记忆与遗忘/擦除边界 |
| [联网研究与 MCP/子代理设计](docs/web-research-mcp-subagents-design-2026-12-08.md) · [验收记录](docs/web-research-mcp-subagents-acceptance-2026-12-15.md) | 外部只读 MCP 两层门禁、加密存储与子代理隔离机制 |
| [持久会话改造记录](docs/chat-durable-execution-2026-10-30.md) | 独立 Worker、SSE 重放与节点级恢复设计 |
| [真实模型验收](docs/qwen-catalog-validation-2026-10-29.md) · [做法查询验收](docs/recipe-chat-fix-2026-10-30.md) | Qwen + BGE 真实小样本功能回归记录 |

---

## 🛡️ 安全与诚实边界

- **非医疗声明**：本产品仅提供一般性日常饮食决策与营养参考信息，**不提供疾病诊断、医疗处方或临床治疗建议**。
- **可追溯与不编造**：营养数值、过敏原、食材与份量必须标明出处或标注「未知/估算」；不将模型或照片估算标为已验证，也不推断或混淆「用户个人过敏原」与「食品自身过敏原」。
- **种子库定位**：内置菜谱与食材库用于日常参考与系统验证，属于小规模可人工审查语料，而非商业级全量食品库；复用菜谱时强制保留来源与授权标注。
- **架构收敛**：坚持以 LangGraph 作为唯一多智能体编排器，避免无必要地拆分微服务或引入冗余框架依赖；正式多用户账号体系上线前，生产环境必须通过 `API_ACCESS_TOKENS` 进行强鉴权隔离。
