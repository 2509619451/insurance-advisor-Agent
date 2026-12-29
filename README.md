# 安心保 · 智能保险顾问

![Python](https://img.shields.io/badge/Python-3.14%2B-3776AB)
![LangGraph](https://img.shields.io/badge/LangGraph-1.3.3-175C4C)
![FastAPI](https://img.shields.io/badge/FastAPI-0.168.0-009688)
![Milvus](https://img.shields.io/badge/Milvus-3.0.0-00A1EA)
![React](https://img.shields.io/badge/React-18.3.1-087EA4)

**从查条款、算保费到确认方案，安心保将自然语言咨询与可暂停、可恢复的投保和理赔流程串联起来。**

用户可以在商城筛选产品，在顾问页核对回答引用的条款原文，分多轮补齐试算条件，再决定是否保存推荐方案。需要办理时，用户进入独立表单，逐步确认资料、模拟支付或提交演示案件。聊天和申请分别保存进度。

> [!IMPORTANT]
> 仅限本地演示，请使用虚构资料。前端登录直接载入固定用户，后端信任客户端传入的 `x-user-id`，没有真实身份认证。请勿开放公网或上传真实证件、病历。样例保费、模拟保单和理赔回执均无实际业务效力。

[项目效果展示](#项目效果展示) · [核心设计](#核心设计) · [系统架构](#系统架构) · [业务流程](#业务流程) · [技术栈](#技术栈) · [目录结构](#目录结构) · [快速开始](#快速开始) · [配置说明](#配置说明) · [接口文档](#接口文档) · [测试与验证](#测试与验证) · [功能进度](#功能进度)

## 项目效果展示

**从试算追问到条款原文**　用户分两轮补齐年龄、社保和免赔额，得到 350 元的样例保费。接着询问同一产品的住院前后门急诊保障，点击回答中的引用编号，即可对照右侧高亮的条款段落。

![顾问页展示多轮保费试算、条款问答及高亮的原文出处](docs/images/clause-reference.png)

| 多轮试算                                                     | 推荐方案确认                                                 |
| ------------------------------------------------------------ | ------------------------------------------------------------ |
| [![顾问追问缺失条件并返回样例保费与费率表页码](docs/images/premium.png)](docs/images/premium.png) | [![用户核对医疗险和意外险组合、参考预算与推荐理由](docs/images/plan-confirmation.png)](docs/images/plan-confirmation.png) |
| 补齐条件后，核对计价依据和费率表页码。                       | 核对产品组合和年预算，选择保存或继续调整。                   |

<details>
<summary>查看商城、投保与理赔流程截图</summary>


**浏览产品**　按险种筛选，比较保障内容、适用人群和参考保费。

![安心保商城首页与险种筛选、产品卡片](docs/images/marketplace.png)

**投保确认**　在申请页核对试算条件、样例保费和报价有效期。确认后可在模拟支付步骤刷新页面，继续办理。

![投保申请第三步，核对被保人条件和演示报价](docs/images/insurance-quote.png)

**理赔确认**　选择模拟出单生成的保单，填写虚构事故信息，上传演示材料后核对费用和材料清单。

![理赔申请第四步，确认出险信息、费用与演示材料](docs/images/claim-review.png)

</details>

## 核心设计

| 工程问题                                                 | 实现与取舍                                                   | 关键源码                                                     |
| -------------------------------------------------------- | ------------------------------------------------------------ | ------------------------------------------------------------ |
| 保险条款长，相似产品容易混淆                             | 按产品过滤，结合向量和 BM25 检索带章节路径的短片段，重排后回查完整父章节。模型只标注候选标题层级，保留解析正文。 | [文档处理](agent-service/app/rag/pipeline.py) · [检索器](agent-service/app/rag/retriever.py) |
| 追问时引用可能来自上一轮，编号还可能被拆到多个流式事件里 | 用父块 UUID 前 12 位生成来源编号。服务端保留 17 字符滑动窗口，从本会话的条款工具消息中补发缺失来源，前端可点开核对。 | [引用索引](agent-service/app/modules/chat_threads/citations.py) · [SSE 输出](agent-service/app/modules/chat/service.py) |
| 模型可能漏掉费率条件或自行估价                           | 明确试算指令进入规则子图，顾问工具、HTTP 接口与投保流程复用同一计价函数。缺参就追问，费率无法唯一匹配时拒绝报价。 | [试算子图](agent-service/app/agents/premium.py) · [费率匹配](agent-service/app/modules/premium/service.py) |
| 用户可能拒绝方案，恢复工具调用又可能重复写入             | `interrupt` 之后才写库。用会话、用户和确认 ID 派生 UUIDv5，利用主键冲突处理重放，在同一事务中复核在售产品与预算。 | [保存工具](agent-service/app/agents/tools.py) · [方案事务](agent-service/app/modules/insurance_plans/service.py) |
| 申请跨多次请求，图检查点与业务表分别提交                 | 申请行锁串行化推进操作，等待用户时释放锁。出单或建案与终态回执一起提交，重复请求可直接读取回执。 | [申请路由](agent-service/app/workflows/router.py) · [业务事务](agent-service/app/workflows/business.py) |

## 系统架构

后端以一个 FastAPI 服务运行。启动时检查数据库、初始化 PostgreSQL 检查点，编译一张对话主图和两张申请图。业务数据由 SQLAlchemy 异步会话读写，LangGraph 通过独立的 psycopg 连接池保存执行状态。见 [应用入口](agent-service/app/main.py)、[业务连接池](agent-service/app/infra/database.py) 和 [检查点配置](agent-service/app/infra/checkpointer.py)。

```mermaid
flowchart TB
    UI["React 商城、顾问与申请页"] --> Proxy["Vite 开发代理 / Nginx"]
    Proxy -->|HTTP / SSE| API["FastAPI"]
    API --> Chat["LangGraph 对话主图"]
    API --> Forms["投保图 / 理赔图"]
    API --> Biz["产品、画像、费率、保单与案件服务"]
    Chat -->|工具调用| Biz
    Forms --> Biz
    Chat -->|路由与回答| LLM["DeepSeek"]
    Chat --> RAG["条款检索工具"]
    Chat -->|检查点| PG[(PostgreSQL)]
    Forms -->|检查点与申请记录| PG
    Biz --> PG
    RAG -->|父章节| PG
    RAG -->|查询向量| Emb["Ollama"]
    RAG -->|混合检索| MV[(Milvus)]
    MV -->|重排| Rank["SiliconFlow"]
    MV --> Store["etcd / MinIO"]
    Ingest["离线导入脚本"] -->|PDF 解析| Miner["MinerU"]
    Ingest -->|标题标注| LLM
    Ingest --> Emb
    Ingest -->|子块| MV
    Ingest -->|父块| PG
```

- **商城与顾问**提供医疗险、重疾险、寿险和意外险浏览。推荐工具按险种限量查询在售产品，可按最低参考保费筛选。理赔顾问可查询个人保单、案件进度、材料指引和条款。[产品查询](agent-service/app/modules/product/repository.py) · [理赔工具](agent-service/app/agents/claim_tools.py)
- **对话路由**优先处理明确办理指令、试算及简单寒暄。其余请求结合上轮工作流和最近的 AI 回复，由 DeepSeek 输出结构化 `RouteResult`。路由调用使用 `nostream`，识别异常时提示用户澄清。人工分支目前只返回提示。[主图](agent-service/app/agents/orchestrator.py) · [意图识别](agent-service/app/agents/intent_router.py)
- **记忆分层**以 `thread_id` 隔离消息和试算草稿。跨会话画像按用户保存，由“记住”命令或画像 API 显式更新，保险顾问用动态 Prompt 注入。画像命令及回显跳过聊天检查点，清除画像保留历史会话和已存方案。[画像命令](agent-service/app/modules/profile/commands.py) · [顾问 Prompt](agent-service/app/agents/insurance_advisor.py)

## 业务流程

### 1. 从条款 PDF 到可核对的回答

```mermaid
flowchart LR
    A["条款 PDF"] --> B["MinerU 解析 Markdown"]
    B --> C["DeepSeek 标注候选标题"]
    C --> D["按标题切分父章节"]
    D --> P[(PostgreSQL)]
    D --> E["子块与章节路径"]
    E --> M[(Milvus)]
    Q["问题与产品 ID"] --> F["产品过滤与双路召回"]
    M --> F
    F --> G["语义重排与父 ID 去重"]
    G --> H["按召回顺序组装原文"]
    P --> H
    H --> I["顾问回答与来源卡片"]
```

1. [导入脚本](agent-service/scripts/ingest_rag.py)按在售产品的 `clause_name` 查找 PDF。每批最多发送 200 行候选标题给模型，接受 1～4 级标注，返回格式异常时沿用原始标题。
2. 父块保存章节路径和正文。子块按 500 字符、50 字符重叠切分，再拼接章节路径。Ollama 生成 2560 维向量，Milvus 同时建立中文 BM25 稀疏表示。
3. [在线检索](agent-service/app/rag/__init__.py)使用相同集合 `insurance_collection`。检索器设置 `fetch_k=10`，按产品限定 L2 与 BM25 检索，配置 SiliconFlow 的 `BAAI/bge-reranker-v2-m3` 重排，按首次出现顺序去重父 ID 并批量回查。
4. [条款工具](agent-service/app/agents/tools.py)将来源同时送给模型和前端。Prompt 要求逐项引用、无依据时说明未查到。[前端](frontend/src/MarkdownMessage.tsx)将匹配的编号展示为可点击引用。来源可核对，模型对条款的解释仍需人工判断。

### 2. 推荐方案的人工确认

```mermaid
sequenceDiagram
    participant U as 顾问页
    participant S as ChatService
    participant A as 保险顾问与工具
    participant D as PostgreSQL
    U->>S: 发送会话 ID 与需求
    S->>A: 注入画像并启动流式执行
    A->>D: 查询在售候选产品
    A-->>S: interrupt 暂停保存工具
    S-->>U: SSE 返回草稿与 confirmation_id
    U->>S: 提交 decision
    S->>S: 锁定会话并核对当前中断
    S->>A: Command 恢复工具
    alt 用户同意且校验通过
        A->>D: 事务写入方案与明细
        A-->>U: 经 SSE 回复保存结果
    else 拒绝或校验失败
        A-->>U: 经 SSE 说明原因
    end
```

[聊天服务](agent-service/app/modules/chat/service.py)合并 LangGraph 的 `messages`、`custom` 和 `updates`，对外发送 `message`、`additional_info`、`interrupt`、`done`。待确认期间发送普通消息、提交过期决定都会得到 HTTP 409。刷新后可从[历史接口](agent-service/app/modules/chat_threads/service.py)恢复待确认方案。**保存方案不会创建订单。**

### 3. 从试算到模拟出单与理赔

```mermaid
flowchart TD
    A["投保申请"] --> B["选产品与计划、填被保人资料"]
    B --> C["查表试算"]
    C --> D["确认报价"]
    D --> E["待支付订单"]
    E --> F{"模拟支付时复核"}
    F -->|过期或费率变化| B
    F -->|通过| G["演示保单与回执"]
    H["理赔申请"] --> I["选保单、填出险资料"]
    I --> J{"材料类别齐全"}
    J -->|否| K["上传或替换材料"]
    K --> J
    J -->|是| L["用户确认并复核保单与材料"]
    L -->|通过| M["提交案件与回执"]
```

- **计价**联查产品、计划、费率文件和明细。固定计划、年龄段直接取金额，单位费率按 `保额 ÷ 计价单位 × 费率` 计算，`Decimal` 四舍五入到分。返回公式、文件和可用的页码。[初始化数据](deploy/postgres/init/01-init-biz-schema.sql)仅为产品 2、6、10 提供样例计划，费率 PDF 不会自动转成报价规则。
- **投保**的试算有效期为 15 分钟。出单时用共享锁复核费率，过期或变化则退回表单重新确认。**理赔**仅检查附件大小、文件头和材料类别，确认后创建 `submitted` 案件，不计算赔付金额。
- **恢复**使用独立申请线程。创建请求按用户、类型和 `request_id` 去重。读取候选、核对材料和试算遇到超时或连接错误时最多尝试 3 次。进度为 `retryable` 时可接续执行，已有中断仍需用户回答。[图定义](agent-service/app/workflows/graphs.py) · [申请页](frontend/src/ApplicationPage.tsx) · [分步请求示例](agent-service/app/workflows/README.md)

## 技术栈

| 技术分类   | 技术名称                                              | 版本                            | 主要用途                            |
| ---------- | ----------------------------------------------------- | ------------------------------- | ----------------------------------- |
| 前端       | React / TypeScript / Ant Design / Vite                | 18.3.1 / 5.6.3 / 5.29.3 / 6.4.3 | 商城、流式对话、申请表单            |
| 后端       | Python / FastAPI / Uvicorn                            | ≥3.14 / 0.168.0 / 0.56.0        | 异步 API 与 SSE                     |
| Agent      | LangChain / LangGraph / langgraph-checkpoint-postgres | 1.6.0 / 1.3.3 / 3.3.0           | 工具调用、状态图、中断恢复          |
| 数据       | PostgreSQL / SQLAlchemy                               | 16 / 2.1.10                     | 业务数据、父块、检查点              |
| 检索       | Milvus / PyMilvus / langchain-milvus                  | 3.0.0 / 3.0.4 / 0.4.0           | 稠密与稀疏检索、重排                |
| 文档与嵌入 | mineru-open-sdk / Ollama                              | 0.2.5 / `latest` 镜像           | PDF 解析、运行 `qwen3-embedding:4b` |
| 前端容器   | Node.js / Nginx                                       | 20 / 1.27                       | npm 构建、静态资源与反向代理        |

版本依据为 [Python 项目声明](agent-service/pyproject.toml)、[uv.lock](agent-service/uv.lock)、[package-lock.json](frontend/package-lock.json)、[前端镜像](frontend/Dockerfile)及 [Compose 配置](compose.yaml)。Ollama 镜像未锁定具体版本。

## 目录结构

```text
.
├── compose.yaml                 # 完整应用，包含基础服务
├── .env.example                 # PostgreSQL 与 MinIO 密码模板
├── deploy/
│   ├── docker-compose.yml       # PostgreSQL、Milvus、etcd、MinIO、Attu
│   ├── milvus/                  # 重排提供方配置模板
│   └── postgres/init/           # 业务样例、会话与条款父块建表脚本
├── agent-service/
│   ├── app/
│   │   ├── main.py              # FastAPI 生命周期与路由注册
│   │   ├── agents/              # 意图路由、顾问、工具与试算子图
│   │   ├── rag/                 # 文档处理、父块存储与检索
│   │   ├── modules/             # 聊天、画像、产品、方案、费率、保单、理赔
│   │   ├── workflows/           # 投保和理赔申请状态图及 HTTP 接口
│   │   ├── core/                # 配置、日志与异常
│   │   └── infra/               # 数据库与检查点连接池
│   ├── data/raw/                # kb 条款与 rate_tables 费率 PDF
│   ├── scripts/                 # 知识库导入与 Windows 下载辅助脚本
│   └── test/                    # unittest 用例
└── frontend/
    ├── src/                     # 页面、API 客户端、引用与消息渲染
    ├── vite.config.ts           # 开发代理
    └── nginx.conf               # 容器代理，关闭响应缓冲
```

## 快速开始

以下命令使用 PowerShell。将 `<仓库克隆地址>` 替换为实际仓库 URL。已有源码可直接进入包含 `compose.yaml` 的根目录。

```powershell
git clone "<仓库克隆地址>" hm-insurance
Set-Location hm-insurance
if (!(Test-Path .env)) { Copy-Item .env.example .env }
if (!(Test-Path agent-service/.env)) { Copy-Item agent-service/.env.example agent-service/.env }
if (!(Test-Path deploy/milvus/user.yaml)) { Copy-Item deploy/milvus/user.example.yaml deploy/milvus/user.yaml }
```

先按[配置说明](#配置说明)填写两个密码、DeepSeek API Key、MinerU Token 和 SiliconFlow Key。完整体验需要访问这些外部服务，可能产生费用。导入时 PDF 会发往 MinerU，候选标题会交给 DeepSeek，在线对话和重排也会传输相关文本。请确认数据使用权限。

### 方式一 · Docker Compose 全栈

需要 Docker 和支持 `include`、`gpus` 的 Compose。根配置为 Ollama 声明了 `gpus: all`，要求 Docker 能访问 GPU。没有容器 GPU 支持时可选方式二。

```powershell
docker compose config --quiet
docker compose up -d --build
docker compose ps -a
docker compose logs model-init
docker compose exec ollama ollama list
```

首次启动会拉取嵌入模型。后端健康检查不等待 `model-init` 完成。确认它以 0 退出，列表出现 `qwen3-embedding:4b` 且后端健康后，再导入条款。

```powershell
docker compose exec backend python scripts/ingest_rag.py --resume
docker compose restart backend
```

重启让在线检索器重新连接新建的集合。访问 [商城](http://127.0.0.1:8080/)、[顾问](http://127.0.0.1:8080/advisor) 或 [申请页](http://127.0.0.1:8080/apply)。需要登录时直接提交预填的演示表单。停止服务用 `docker compose down`，保留数据卷。

### 方式二 · 本地开发

准备 Python 3.14、uv、Node.js 20 与 npm、Ollama，以及运行基础服务的 Docker Compose。两种方式共用基础服务和数据卷，切换前先停止全栈。以下各终端从项目根目录开始。

**终端一**启动基础服务，确保本机 Ollama 正在运行。未启动时在独立终端执行 `ollama serve`。

```powershell
docker compose --env-file .env -f deploy/docker-compose.yml up -d
docker compose --env-file .env -f deploy/docker-compose.yml ps
ollama pull qwen3-embedding:4b
```

**终端二**等待 PostgreSQL、Milvus 健康，核对 `agent-service/.env` 中的数据库密码。首次导入完成后启动后端，已有完整索引可跳过导入。

```powershell
Set-Location agent-service
uv sync --frozen
uv run --frozen python scripts/ingest_rag.py --resume
uv run --frozen python -m app.main
```

**终端三**启动前端，访问 [本地开发页面](http://localhost:5173/)。

```powershell
Set-Location frontend
npm ci
npm run dev
```

[开发代理](frontend/vite.config.ts)默认转发到 `127.0.0.1:8001`。默认运行无需复制前端环境文件。若已复制 [frontend/.env.example](frontend/.env.example)，请将 `.env.local` 中的 `VITE_BACKEND_PORT` 从 `18001` 改为实际端口。

<details>
<summary>数据库初始化与知识库恢复</summary>


- PostgreSQL 在空数据卷上依次执行 [业务表和样例数据](deploy/postgres/init/01-init-biz-schema.sql)、[会话与条款表](deploy/postgres/init/02-init-agent-schema.sql)。后端启动时补建画像、申请、附件及检查点相关表。已有卷不会重跑初始化脚本，请沿用原密码并核对表结构。
- 导入按产品先替换 Milvus 子块，再事务替换 PostgreSQL 父块。两处存储独立提交。`--resume` 只检查是否已有父块，无法判定向量是否完整。索引丢失或条款更新时，去掉该参数重新处理全部在售产品。
- MinerU 批次查询出现传输错误时按 2、4、8、16 秒退避。可追加 `--batch-id "<批次ID>"` 复用首个待处理产品的批次，脚本会核对文件名。Windows 容器下载结果遇到问题时，可在根目录使用本机 Python 和 `curl.exe` 执行 `python agent-service/scripts/ingest_windows.py --resume`。
- 在 [Attu](http://127.0.0.1:3000/) 检查 `insurance_collection`。只启动服务不会自动导入条款。

</details>

## 配置说明

| 配置项                                        | 是否必填 | 默认值                                           | 配置说明                                                     |
| --------------------------------------------- | -------- | ------------------------------------------------ | ------------------------------------------------------------ |
| `POSTGRES_PASSWORD` / `MINIO_ROOT_PASSWORD`   | 是       | 无                                               | 根目录 [.env](.env.example) 模板中分别填写 `<数据库密码>`、`<对象存储密码>` |
| `APP_NAME` / `APP_DEBUG`                      | 名称必填 | 模板为 `安心保` / `false`                        | [后端模板](agent-service/.env.example)，保留全部必填字段     |
| `APP_HOST` / `APP_PORT`                       | 否       | `127.0.0.1` / `8001`                             | 本地后端监听地址，容器内由 Compose 覆盖                      |
| `DB_HOST` / `DB_PORT` / `DB_NAME` / `DB_USER` | 否       | `localhost` / `5432` / `insurance` / `insurance` | 后端模板用 `127.0.0.1`，容器内主机为 `postgres`              |
| `DB_PASSWORD`                                 | 是       | 无                                               | 本地与 `POSTGRES_PASSWORD` 一致，全栈由 Compose 注入         |
| `DEEPSEEK_API_KEY` / `CHAT_MODEL`             | 密钥必填 | `<API_KEY>` / `deepseek-v4-flash`                | 路由、顾问、闲聊和标题标注，确认账号有模型权限               |
| `MINERU_TOKEN`                                | 是       | 无                                               | `<TOKEN>`，条款解析使用                                      |
| `MILVUS_HOST` / `MILVUS_PORT`                 | 否       | `127.0.0.1` / `19530`                            | 全栈使用 `milvus:19530`                                      |
| `credential.siliconflow_apikey.apikey`        | 重排必填 | 无                                               | 在 [Milvus 模板](deploy/milvus/user.example.yaml) 的本地副本 `user.yaml` 中填 `<API_KEY>` |

配置读取逻辑见 [config.py](agent-service/app/core/config.py)。只提交配置模板，勿强制添加本地配置、打印凭据或把密钥放进 `VITE_*`。提交 Jupyter 笔记本前清除运行输出。

## 接口文档

后端默认提供 [Swagger UI](http://127.0.0.1:8001/docs)、[ReDoc](http://127.0.0.1:8001/redoc) 和 [OpenAPI JSON](http://127.0.0.1:8001/openapi.json)。下表路径均以 `/api/v1` 为前缀。“演示头”指 `x-user-id: 1`，仅用于选择用户。

| 请求方式             | 接口路径                                                    | 功能说明                                                 | 认证要求 |
| -------------------- | ----------------------------------------------------------- | -------------------------------------------------------- | -------- |
| GET                  | `/products`、`/products/candidates`                         | 在售列表、按险种筛选候选                                 | 无       |
| POST                 | `/premiums/estimate`                                        | 费率试算，不创建订单                                     | 无       |
| POST / GET           | `/chat-threads`                                             | 新建、列出会话                                           | 演示头   |
| PATCH / DELETE       | `/chat-threads/{thread_id}`                                 | 重命名、删除会话                                         | 演示头   |
| GET                  | `/chat-threads/{thread_id}/messages`                        | 历史消息、引用与待确认方案                               | 演示头   |
| POST                 | `/chat`                                                     | SSE 对话，传 `thread_id` 和 `message` 或 `decision` 之一 | 演示头   |
| GET / PATCH / DELETE | `/profile`                                                  | 读取、局部更新、清除画像                                 | 演示头   |
| GET                  | `/insurance-plans/{key}`                                    | 已保存方案详情                                           | 演示头   |
| GET                  | `/policies`、`/policies/{policy_id}`                        | 保单列表与详情                                           | 演示头   |
| GET                  | `/claims`、`/policies/{policy_id}/claims`                   | 全部或指定保单的案件进度                                 | 演示头   |
| POST / GET           | `/{kind}-applications`                                      | 新建、列出申请                                           | 演示头   |
| GET                  | `/{kind}-applications/{key}`                                | 当前步骤与回执                                           | 演示头   |
| POST                 | `/{kind}-applications/{key}/resume`、同级 `cancel`、`retry` | 继续、取消、恢复                                         | 演示头   |
| POST                 | `/claim-applications/{key}/documents`                       | 原始文件字节，查询参数 `category` 和 `confirmation_id`   | 演示头   |

`kind` 取 `insurance` 或 `claim`。理赔附件支持 PDF、PNG、JPEG，后端单份上限 5 MiB，同类别重复上传会替换。经 Nginx 演示建议使用小于 1 MiB 的文件。

## 测试与验证

**先验证服务和样例费率**。在新初始化的数据库上，以下请求应返回 `status=ok`、在售产品列表，以及 `status=calculated`、`total_premium=350.00` 的样例结果。健康接口只说明 API 可响应。

```powershell
$base = "http://127.0.0.1:8001"
Invoke-RestMethod "$base/health"
Invoke-RestMethod "$base/api/v1/products"
$body = @{ product_id = 6; plan_code = "standard"; age = 30; social_security = "yes"; deductible = 10000 } | ConvertTo-Json
Invoke-RestMethod "$base/api/v1/premiums/estimate" -Method Post -ContentType "application/json" -Body $body
```

**再验证交互**。在顾问页发送“试算产品6，30岁”，随后补充“有社保，免赔额1万”，核对金额与来源。完成导入后询问“众安尊享e生百万医疗险2026版有哪些责任免除？”，点击引用核对原文。进入“投保与理赔”，在模拟支付前刷新，确认能继续当前申请。

**运行自动化测试**。完成后端依赖与环境配置后，从根目录执行以下命令。

```powershell
Set-Location agent-service
uv run --frozen python -X utf8 -m unittest discover -s test -v
```

[测试集](agent-service/test/)使用 unittest，覆盖费率边界、跨会话画像、流式引用、方案批准与拒绝、保单归属及工作流中断。默认跳过依赖 `WORKFLOW_TEST_PORT` 的 PostgreSQL 集成测试。并发提交、出单回滚恢复等用例会写入数据，请按[隔离测试步骤](agent-service/app/workflows/README.md#回归测试)使用本机临时 `workflow_test` 库。

## 功能进度

- [x] 产品浏览、分流咨询、带来源的条款问答与跨会话画像
- [x] 样例费率试算、推荐方案确认与保存
- [x] 可恢复的投保和理赔申请、模拟支付与案件查询
- [ ] 真实人工客服转接，目前仅有[提示节点](agent-service/app/agents/orchestrator.py)
- [ ] 真实核保、支付、保险公司报案及审核后台，当前范围见[申请流程说明](agent-service/app/workflows/README.md)

未勾选项表示当前未接入的能力，暂无发布排期。

