# NutriPilot

面向日常饮食决策与个人饮食管理的多智能体全栈应用。后端采用 Python、FastAPI、LangGraph 与独立持久 Worker，结合 Nutrition MCP 服务与向量检索，前端基于 React 19 与 TypeScript 构建。

![对话与餐食推荐界面](docs/assets/preview-chat.png)

<table>
  <tr>
    <td><img src="docs/assets/preview-diet.png" alt="饮食记录与营养分析" /></td>
    <td><img src="docs/assets/preview-plan.png" alt="周餐单管理" /></td>
  </tr>
</table>

## 功能

- **饮食推荐与做法查询**：根据热量、忌口、过敏原与饮食目标检索菜谱与食材库，返回带营养估算与来源依据的推荐卡片。
- **日常记餐与营养分析**：支持手动录入、文本/照片识别草稿拆分及包装标签核对，结合当日目标渲染热量环与宏量进度；缺失数值保持「未知」，不补零或伪造精度。
- **周餐单与私人食谱**：支持生成多日三餐计划、单日聚焦、整周复制、餐次直接标记已吃，以及个人食谱和个人食物库维护。
- **长期画像与记忆管理**：维护个人偏好、过敏原与结构化长期记忆，支持乐观锁防并发覆盖，以及会话记忆的逻辑遗忘与物理擦除。
- **可控只读扩展**：支持按轮次授权 Tavily 联网搜索/深度研究、自定义只读 MCP Server（AES-256-GCM 凭据加密与 SSRF 防护）和只读专家子代理。

## 架构

![NutriPilot 系统架构](docs/assets/architecture.svg)

- **前后端解耦与持久会话**：浏览器通过 REST 与 SSE 与 FastAPI 通信；对话与写入确认任务入队后由独立 Worker 消费，切换页面、刷新或服务重启后可从 LangGraph Checkpoint 恢复，已执行的数据写入不会因取消生成而回滚。
- **安全与预览确认门禁**：所有修改正式业务数据的操作（记餐、目标变更、餐单写入、画像与记忆更新）必须先生成版本化预览并经用户确认，高危请求与无依据输出由 `RiskGuard` 和 `OutputGuard` 拦截。
- **双运行模式**：Docker 模式接入 PostgreSQL、Redis、Qdrant 与独立 Streamable HTTP MCP 服务；离线演示模式改用内存存储、进程内 MCP 与 `FakeModelGateway`，两者共用同一套领域模型与编排逻辑。

```text
apps/
  api/              FastAPI ASGI 入口
  nutrition_mcp/    Streamable HTTP 营养与菜谱检索 MCP 服务
src/nutripilot/
  agent/            LangGraph 状态机、意图/规划/推荐节点、子代理运行时
  api/              HTTP 路由、令牌/单人鉴权、幂等与 SSE 重放
  application/      饮食记录、周餐单、私人食谱、画像记忆与对话服务
  domain/           领域模型、饮食契约与营养计算规则
  infrastructure/   PostgreSQL / Redis / Qdrant 适配、持久队列与 Checkpoint
  memory/           长期画像、会话摘要压缩与遗忘/擦除
  retrieval/        混合检索与重排（BGE / Lexical）
  safety/           RiskGuard、OutputGuard 与过敏原隔离规则
  tools/            ToolExecutor、本地饮食工具、Tavily 检索与外部只读 MCP
  worker.py         独立持久任务 Worker
web/                React 19 + TypeScript 前端应用
```

## 快速开始

### Docker Compose（推荐）

前置要求：Docker Desktop。

1. 复制环境变量模板并按需填写模型配置（`.env.example` 或 `.env.showcase.example`）：

```powershell
git clone https://github.com/roman1115/nutripilot.git
cd nutripilot
Copy-Item .env.example .env
```

本地单人运行无需多用户鉴权时，可在 `.env` 中加入 `API_LOCAL_USER_ID=1`；如需开启令牌鉴权，请去掉该配置并填写 32 位以上随机令牌 `API_ACCESS_TOKENS`。如需启用联网研究或外部 MCP 凭据加密，可按需配置 `WEB_RESEARCH_PROVIDER=tavily`、`TAVILY_API_KEY` 与 `EXTENSIONS_SECRET_KEY`。

2. 启动全栈服务：

```powershell
docker compose up -d --build
```

3. 打开服务（建议通过 `localhost` 访问以匹配默认 CORS 配置）：

- Web 前端：<http://localhost:5173>
- API 文档：<http://localhost:8000/docs>
- 就绪检查：<http://localhost:8000/health/ready>

4. 停止服务（保留数据库与向量卷）：

```powershell
docker compose down
```

> 请勿在需要保留历史数据时使用 `docker compose down -v`，该命令会清理 `postgres_data`、`redis_data`、`qdrant_data` 与 `runtime_data` 卷。

<details>
<summary>离线演示模式、持久化演示与手动本地开发命令</summary>

#### 离线演示模式（零 API Key / 无需 Docker）

使用 `FakeModelGateway` 与内存存储，适合快速浏览界面或离线调试（进程停止后内存数据清空）。

```powershell
# Windows PowerShell
.\scripts\start_demo.ps1
.\scripts\stop_demo.ps1
```

```bash
# macOS / Linux（需 Python 3.12 与 Node.js 22.12+）
python3 -m pip install --target .runtime/tools uv
.runtime/tools/bin/uv sync --python 3.12 --extra dev --frozen
npm --prefix web ci
sh scripts/start_demo.sh
```

#### 持久化演示 / 真实模型展示模式

```bash
# 持久化演示（Fake 模型 + PostgreSQL/Redis/Qdrant）
USER_TIMEZONE=Asia/Shanghai sh scripts/start_demo.sh --mode persistent --api-port 8005 --web-port 5177 --mcp-port 8011
```

```powershell
# 真实模型展示（Qwen + BGE + Streamable HTTP，需先配置 MODEL_API_KEY 与 MCP_INTERNAL_TOKEN）
.\scripts\start_showcase.ps1
.\scripts\stop_showcase.ps1
```

#### 手动开发调试

```powershell
.\.venv\Scripts\python.exe -m uvicorn apps.api.main:app --host 127.0.0.1 --port 8000
APP_MODE=docker .\.venv\Scripts\python.exe -m nutripilot.worker
npm --prefix web run dev -- --host 127.0.0.1 --port 5173
```

</details>

## 开发与测试

```powershell
# 后端 lint、类型检查与单元测试
.\.venv\Scripts\python.exe -m ruff check src apps tests scripts migrations
.\.venv\Scripts\python.exe -m mypy -p nutripilot -p apps
.\.venv\Scripts\python.exe -m pytest --cov=nutripilot --cov=apps

# 前端类型检查与构建
npm --prefix web run typecheck
npm --prefix web run build

# 离线回归基线（60 个固定场景，使用 Fake 模型校验流程与安全规则）
.\.venv\Scripts\python.exe -m nutripilot.evaluation.cli --label fake-model-baseline-v2
```

离线回归基线仅用于验证固定场景的编排流程、工具契约与安全门禁，不代表真实大模型的端到端准确率。

## 文档

- [当前项目状态与验收记录](CURRENT_STATUS.md)
- [协作约定与项目边界](AGENTS.md)
- [系统总体设计与实现方案](项目设计与实现方案.md)
- [食物营养与菜谱种子库说明](data/README.md)
- 饮食管理：[实施基线](docs/diet-management-implementation-spec-2026-11-11.md) · [验收矩阵](docs/diet-management-acceptance-2026-11-12.md) · [运维与备份恢复](docs/diet-operations-2026-11-12.md)
- 私人食谱：[设计文档](docs/personal-recipes-design-2026-11-30.md) · [验收记录](docs/personal-recipes-acceptance-2026-11-30.md)
- 长期画像与记忆：[设计文档](docs/profile-memory-management-design-2026-12-07.md) · [验收记录](docs/profile-memory-management-acceptance-2026-12-07.md)
- 联网研究、只读 MCP 与子代理：[设计文档](docs/web-research-mcp-subagents-design-2026-12-08.md) · [验收记录](docs/web-research-mcp-subagents-acceptance-2026-12-15.md)
- 持久会话与专项验收：[Worker 与 SSE 改造](docs/chat-durable-execution-2026-10-30.md) · [Qwen 真实样本验收](docs/qwen-catalog-validation-2026-10-29.md) · [做法查询修复验收](docs/recipe-chat-fix-2026-10-30.md)

## 边界与免责声明

- 本项目仅面向日常饮食决策与饮食记录参考，不提供疾病诊断、临床营养治疗或医疗处方。
- 营养数值、份量与过敏原均区分来源与估算状态；「用户个人过敏原」与「食品自身过敏原」独立记录，互不推断。
- 内置食物与菜谱数据仅作为小规模可审查种子库，复用第三方菜谱时保留原始来源与授权说明。
