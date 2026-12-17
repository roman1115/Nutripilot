<div align="center">
  <img src="docs/assets/logo.svg" alt="NutriPilot Logo" width="60" height="60" />
  <h1>NutriPilot</h1>
  <p>面向日常饮食决策与个人饮食管理的多智能体全栈应用，基于 FastAPI、LangGraph、MCP 与 React 构建。</p>

  <p>
    <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.12+-1F6B4E?style=flat&labelColor=27272A" alt="Python 3.12+" /></a>
    <a href="src/nutripilot/agent/graph.py"><img src="https://img.shields.io/badge/Agent-LangGraph-1F6B4E?style=flat&labelColor=27272A" alt="LangGraph" /></a>
    <a href="web/package.json"><img src="https://img.shields.io/badge/Frontend-React_19-1F6B4E?style=flat&labelColor=27272A" alt="React 19" /></a>
    <a href="docker-compose.yml"><img src="https://img.shields.io/badge/Deploy-Docker_Compose-1F6B4E?style=flat&labelColor=27272A" alt="Docker Compose" /></a>
  </p>

  <p>
    <a href="#功能特性">功能特性</a> ·
    <a href="#界面预览">界面预览</a> ·
    <a href="#系统架构">系统架构</a> ·
    <a href="#快速开始">快速开始</a> ·
    <a href="#常用环境变量">环境变量</a> ·
    <a href="#文档">文档</a>
  </p>
</div>

![对话与餐食推荐界面](docs/assets/preview-chat.png)

## 功能特性

### 对话式饮食决策与扩展
- **多层协同编排**：由 `IntentAgent`、`PlannerAgent` 与 `RecommendationAgent` 协同处理热量推荐、做法查询、结构化记餐草稿与多日餐单规划。
- **按轮次授权只读扩展**：在输入框按当轮按需开启 Tavily 联网搜索/深度研究、自定义只读 MCP Server（AES-256-GCM 凭据加密与 SSRF 防护）以及只读专家子代理。
- **回答溯源与护栏**：`RiskGuard` 与 `OutputGuard` 负责入口风险拦截与 `Fact Grounding` 核验，推荐卡片明确标注营养估算依据与过敏原边界。

### 日常记餐与营养分析
- **多渠道记餐**：支持结构化表单录入、自然语言文本解析、照片识别草稿拆分以及包装营养标签核对。
- **SVG 营养仪表与目标时间线**：按当日生效的营养目标渲染热量圆环与蛋白质/脂肪/碳水进度条；未知数值或未声明完整日记录保持如实标注，绝不补零或伪造精确度。
- **周餐单与私人食谱**：支持 7 日餐单预览保存、单日聚焦、整周复制、餐次直接标记已吃；支持私人食谱与个人食物库维护、原料匹配、烹饪份数换算及实时营养试算。

### 画像、记忆与持久可靠性
- **长期画像与记忆治理**：独立维护偏好、忌口与过敏原（与食品自身过敏原严格隔离不互推），支持结构化长期记忆增删改查、乐观锁并发冲突检测，以及单轮对话记忆的逻辑遗忘与物理擦除。
- **独立 Worker 持久会话**：对话与确认任务异步入队由独立 Worker 执行，切换页面、刷新或服务重启后通过 LangGraph Checkpoint 与 SSE 事件重放无缝恢复。
- **高风险写入预览确认**：所有正式数据写入操作均须先生成版本化预览并由用户显式确认后落库。

## 界面预览

<table>
  <tr>
    <td width="33%" align="center">
      <strong>饮食记录与营养仪表</strong><br />
      <sub>匹配食材营养、SVG 热量环与当日宏量目标进度</sub>
      <br /><br />
      <img src="docs/assets/preview-diet.png" alt="饮食记录与营养分析" />
    </td>
    <td width="33%" align="center">
      <strong>周餐单管理</strong><br />
      <sub>7 日餐单预览、单日聚焦、复制整周与一键记为已吃</sub>
      <br /><br />
      <img src="docs/assets/preview-plan.png" alt="周餐单管理" />
    </td>
    <td width="33%" align="center">
      <strong>私人食谱与个人食物库</strong><br />
      <sub>自建食谱试算、公共菜谱改编溯源与过敏原标注</sub>
      <br /><br />
      <img src="docs/assets/preview-recipes.png" alt="私人食谱与个人食物" />
    </td>
  </tr>
</table>

## 系统架构

![NutriPilot 系统架构](docs/assets/architecture.svg)

### 请求与执行路径
1. **前端接入**：Web UI 通过 REST 管理业务数据，通过 SSE 订阅对话任务与增量文本流（支持断线后基于序号重放）。
2. **异步调度**：FastAPI 完成鉴权、限流与幂等校验后，业务直连请求直接读写应用服务；对话与确认任务写入持久队列交由独立 Worker 消费（默认全局并发 4、单用户 3、同会话串行 1）。
3. **图编排与门禁**：Worker 驱动 `LangGraph` 单一状态机在 Token 与耗时预算约束下运行；高风险写入流经预览确认节点后才能进入正式提交，已提交的写入不随取消生成而回滚。
4. **检索与双模式同构**：通过统一 `ToolExecutor` 调用本地工具、Streamable HTTP `Nutrition MCP` 及按轮次放行的只读扩展；Docker 持久模式与零外部依赖的离线演示模式共用同一核心。

### 技术栈与目录结构

| 层次 | 选型 | 对应路径 |
| :--- | :--- | :--- |
| **前端界面** | React 19 · TypeScript · Vite · Lucide Icons | [web/](web/) |
| **API 与调度** | FastAPI · Pydantic · 独立异步 Worker | [apps/api/](apps/api/) · [src/nutripilot/api/](src/nutripilot/api/) · [src/nutripilot/worker.py](src/nutripilot/worker.py) |
| **编排与扩展** | LangGraph · Streamable HTTP MCP · Tavily · AES-256-GCM | [src/nutripilot/agent/](src/nutripilot/agent/) · [apps/nutrition_mcp/](apps/nutrition_mcp/) · [src/nutripilot/tools/](src/nutripilot/tools/) |
| **存储与检索** | PostgreSQL 16 · Redis 7 · Qdrant · BGE / Lexical 重排 | [src/nutripilot/infrastructure/](src/nutripilot/infrastructure/) · [src/nutripilot/retrieval/](src/nutripilot/retrieval/) |

```text
nutripilot/
├── apps/
│   ├── api/                 # FastAPI ASGI 入口
│   └── nutrition_mcp/       # 独立 Streamable HTTP 营养与菜谱检索 MCP 服务
├── src/nutripilot/
│   ├── agent/               # LangGraph 状态机、Agent 节点、路由与子代理运行时
│   ├── api/                 # 路由、鉴权与 SSE 事件接口
│   ├── application/         # 饮食记录、周餐单、私人食谱、画像记忆与对话服务
│   ├── domain/              # 核心领域模型、饮食契约与营养计算规则
│   ├── evaluation/          # 离线评测夹具与 CLI 基线Runner
│   ├── infrastructure/      # PostgreSQL / Redis / Qdrant 适配、持久队列与 Checkpoint
│   ├── memory/              # 画像版本、会话摘要压缩与遗忘/擦除
│   ├── retrieval/           # 混合检索与重排（BGE / Lexical）
│   ├── safety/              # RiskGuard、OutputGuard 与过敏原隔离规则
│   ├── tools/               # ToolExecutor、本地工具、联网研究与外部只读 MCP
│   └── tracing/             # Trace 记录与调用链回放
└── web/                     # React 19 + TypeScript 前端应用
```

## 快速开始

### Docker Compose（推荐）

前置条件：安装 Docker Desktop（Windows / macOS / Linux）。

```powershell
# 1. 克隆仓库并准备环境变量
git clone https://github.com/roman1115/nutripilot.git
cd nutripilot
Copy-Item .env.example .env
```

按需编辑 `.env` 后启动完整服务栈：

```powershell
# 2. 构建并启动（postgres / redis / qdrant / migrate / nutrition-mcp / api / worker / web）
docker compose up -d --build
```

启动完成后访问（建议统一使用 `localhost` 以匹配默认 `WEB_ORIGIN` CORS 配置）：
- Web 前端：<http://localhost:5173>
- API 文档：<http://localhost:8000/docs>
- 服务就绪探活：<http://localhost:8000/health/ready>

```powershell
# 3. 停止服务（保留数据库与向量数据卷）
docker compose down
```

> [!WARNING]
> 需要保留历史记录与向量数据时，请勿执行 `docker compose down -v`，否则会删除 `postgres_data`、`redis_data`、`qdrant_data` 与 `runtime_data` 持久化卷。

### 常用环境变量

| 变量名 | 说明 | 典型配置 / 备注 |
| :--- | :--- | :--- |
| `MODEL_API_KEY` | 在线推理模型 API Key | DashScope / OpenAI 兼容接口密钥 |
| `MODEL_NAME` | 默认对话与推理模型名 | 例如 `qwen-plus` |
| `API_LOCAL_USER_ID` | 本地单人免密模式用户 ID | 本地调试可设为 `1`；启用多用户令牌鉴权时需移除 |
| `API_ACCESS_TOKENS` | 多用户访问令牌映射（JSON） | 例如 `{"<32位以上随机令牌>": 1}` |
| `MCP_INTERNAL_TOKEN` | `api` 与内部 `nutrition-mcp` 通信密钥 | 建议设为强随机字符串 |
| `WEB_RESEARCH_PROVIDER` / `TAVILY_API_KEY` | 联网搜索与深度研究配置 | 启用时设 `tavily` 并配置对应 Key |
| `EXTENSIONS_SECRET_KEY` | 自定义只读 MCP 鉴权凭据加密密钥 | 用于 AES-256-GCM 静态加密存储 |

<details>
<summary>展开查看：离线演示模式（零 API Key）、持久化演示与手动本地调试命令</summary>

#### 离线演示模式（零 API Key / 无需 Docker）

使用 `FakeModelGateway` 与内存存储，适合快速浏览界面或离线调试（停止进程后内存业务数据重置）。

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
# 持久化演示（Fake 模型 + Docker PostgreSQL / Redis / Qdrant）
USER_TIMEZONE=Asia/Shanghai sh scripts/start_demo.sh --mode persistent --api-port 8005 --web-port 5177 --mcp-port 8011
```

```powershell
# 真实模型求职展示模式（Qwen + BGE + Streamable HTTP，需先配置 .env.showcase.example）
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
# 后端代码规范、静态类型检查与单元测试
.\.venv\Scripts\python.exe -m ruff check src apps tests scripts migrations
.\.venv\Scripts\python.exe -m mypy -p nutripilot -p apps
.\.venv\Scripts\python.exe -m pytest --cov=nutripilot --cov=apps

# 前端类型检查与生产构建
npm --prefix web run typecheck
npm --prefix web run build

# 离线回归基线（60 个固定场景，校验编排流程、工具契约与安全门禁）
.\.venv\Scripts\python.exe -m nutripilot.evaluation.cli --label fake-model-baseline-v2
```

> [!NOTE]
> `fake-model-baseline-v2` 使用确定性 `FakeModelGateway` 运行，仅用于回归测试流程、工具白名单与安全拦截逻辑，不代表真实大模型的端到端准确率。

## 文档

- **项目概览**：[当前项目状态与验收记录](CURRENT_STATUS.md) · [协作约定与项目边界](AGENTS.md) · [系统总体设计与实现方案](项目设计与实现方案.md) · [食物与菜谱种子库说明](data/README.md)
- **饮食管理**：[实施基线](docs/diet-management-implementation-spec-2026-11-11.md) · [验收矩阵](docs/diet-management-acceptance-2026-11-12.md) · [运维与备份恢复](docs/diet-operations-2026-11-12.md)
- **私人食谱**：[设计文档](docs/personal-recipes-design-2026-11-30.md) · [验收记录](docs/personal-recipes-acceptance-2026-11-30.md)
- **长期画像与记忆**：[设计文档](docs/profile-memory-management-design-2026-12-07.md) · [验收记录](docs/profile-memory-management-acceptance-2026-12-07.md)
- **只读扩展**：[联网研究、只读 MCP 与子代理设计](docs/web-research-mcp-subagents-design-2026-12-08.md) · [验收记录](docs/web-research-mcp-subagents-acceptance-2026-12-15.md)
- **会话机制与专项评测**：[持久 Worker 与 SSE 改造](docs/chat-durable-execution-2026-10-30.md) · [Qwen 真实样本验收](docs/qwen-catalog-validation-2026-10-29.md) · [做法查询修复验收](docs/recipe-chat-fix-2026-10-30.md)

## 使用边界

- 本项目仅面向日常饮食决策与饮食记录参考，不提供疾病诊断、临床营养治疗或医疗处方。
- 营养数值、份量与过敏原严格标注来源与估算状态；「用户个人过敏原」与「食品自身过敏原」独立记录，互不推断。
- 内置食物与菜谱数据仅作小规模可审查种子库使用，复用第三方菜谱时强制保留原始来源与授权说明。
