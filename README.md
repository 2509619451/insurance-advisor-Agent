# 安心保 · 智能保险顾问

![Python](https://img.shields.io/badge/Python-3.14%2B-3776AB)
![LangGraph](https://img.shields.io/badge/LangGraph-1.3.3-175C4C)
![FastAPI](https://img.shields.io/badge/FastAPI-0.168.0-009688)
![Milvus](https://img.shields.io/badge/Milvus-3.0.0-00A1EA)
![React](https://img.shields.io/badge/React-18.3.1-087EA4)

安心保是一个基于 **LangGraph、FastAPI 和 React** 的保险顾问演示项目。用户可以在同一段对话中试算保费、追问保障范围，再点击引用核对条款原文。选好方案后，还可以体验模拟投保和理赔。

[项目演示](#项目演示) · [系统架构](#系统架构) · [快速开始](#快速开始) · [开发指南](docs/guide.md) · [接口文档](docs/guide.md#接口文档)

> [!IMPORTANT]
> 仅限本地演示，请使用虚构资料。前端登录直接载入固定用户，后端信任客户端传入的 `x-user-id`，没有真实身份认证。请勿开放公网或上传真实证件、病历。样例保费、模拟保单和理赔回执均无实际业务效力。

## 项目演示

**一份 350 元的样例报价是怎么算出来的？** 在顾问页输入「试算产品6，30岁」，顾问会追问社保情况和免赔额。回复「有社保，免赔额1万」后，系统按样例费率表查得 **350 元**，并标出费率表页码。

继续问「这款产品的住院前后门急诊费用能报销吗？」点击回答中的引用编号，右侧会展开对应条款并高亮原文。

![顾问页展示多轮保费试算、条款问答及高亮的原文出处](docs/images/clause-reference.png)

| 多轮试算 | 推荐方案确认 |
| --- | --- |
| [![顾问追问缺失条件并返回样例保费与费率表页码](docs/images/premium.png)](docs/images/premium.png) | [![用户核对医疗险和意外险组合、参考预算与推荐理由](docs/images/plan-confirmation.png)](docs/images/plan-confirmation.png) |
| 补齐条件后，核对计价依据和费率表页码。 | 核对产品组合和年预算，选择保存或继续调整。 |

<details>
<summary>查看商城、投保与理赔流程截图</summary>

**浏览产品**　按险种筛选，比较保障内容、适用人群和参考保费。

![安心保商城首页与险种筛选、产品卡片](docs/images/marketplace.png)

**投保确认**　在申请页核对试算条件、样例保费和报价有效期。确认后可在模拟支付步骤刷新页面，继续办理。

![投保申请第三步，核对被保人条件和演示报价](docs/images/insurance-quote.png)

**理赔确认**　选择模拟出单生成的保单，填写虚构事故信息，上传演示材料后核对费用和材料清单。

![理赔申请第四步，确认出险信息、费用与演示材料](docs/images/claim-review.png)

</details>

## 系统架构

```mermaid
flowchart TD
    UI["React 商城、顾问与申请页"] -->|HTTP / SSE| API["FastAPI"]
    API --> Chat["LangGraph 对话主图"]
    API --> Forms["投保与理赔工作流"]
    Chat --> LLM["DeepSeek 意图识别与回答"]
    Chat --> RAG["条款检索"]
    Chat --> Pricing["费率试算"]
    Forms --> Pricing
    RAG --> Search["Ollama 向量化 + Milvus 混合检索"]
    RAG --> PG[("PostgreSQL")]
    Pricing --> PG
    Forms --> PG
    Chat -->|会话检查点| PG
```

| 设计问题 | 实现方式 | 源码 |
| --- | --- | --- |
| 如何核对回答依据？ | 按产品过滤，结合向量与 BM25 检索。重排后回查完整章节，前端将引用编号关联到原文。 | [检索器](agent-service/app/rag/retriever.py) · [引用渲染](frontend/src/MarkdownMessage.tsx) |
| 保费如何计算？ | 对话、API 和投保表单共用计价函数。条件不全时追问，无法唯一匹配时不报价。目前仅产品 2、6、10 有样例计划。 | [试算子图](agent-service/app/agents/premium.py) · [计价逻辑](agent-service/app/modules/premium/service.py) |
| 何时保存方案？ | LangGraph 暂停工具调用，用户确认后再校验产品和预算并写入数据库。保存方案不会创建订单。 | [方案保存](agent-service/app/modules/insurance_plans/service.py) |
| 刷新后如何继续？ | 对话、投保和理赔分别保存进度。重复提交已完成的申请时，服务返回已有回执。 | [申请工作流](agent-service/app/workflows/README.md) |

更多细节见[条款导入、方案确认与申请流程图](docs/guide.md#业务流程)和[技术栈与版本](docs/guide.md#技术栈)。

## 快速开始

以下命令使用 PowerShell。全栈启动需要 Docker Compose 支持 `include` 和 `gpus`，且容器能访问 GPU。没有容器 GPU 支持时，请按[本地开发步骤](docs/guide.md#本地开发)运行。

### 1. 克隆仓库并创建配置

```powershell
git clone https://github.com/2509619451/insurance-advisor-Agent.git hm-insurance
Set-Location hm-insurance
if (!(Test-Path .env)) { Copy-Item .env.example .env }
if (!(Test-Path agent-service/.env)) { Copy-Item agent-service/.env.example agent-service/.env }
if (!(Test-Path deploy/milvus/user.yaml)) { Copy-Item deploy/milvus/user.example.yaml deploy/milvus/user.yaml }
```

| 本地文件 | 需要填写的内容 |
| --- | --- |
| `.env` | 设置 `POSTGRES_PASSWORD` 和 `MINIO_ROOT_PASSWORD`。已有数据卷请沿用原密码。 |
| `agent-service/.env` | 填写 `DEEPSEEK_API_KEY` 和 `MINERU_TOKEN`，将 `DB_PASSWORD` 设为数据库密码。 |
| `deploy/milvus/user.yaml` | 在 `credential.siliconflow_apikey.apikey` 填写 SiliconFlow 密钥，用于检索重排。 |

请勿提交本地密钥。导入时 MinerU 会收到条款 PDF，DeepSeek 会收到候选标题。对话和重排也会向外部服务发送相关文本，可能产生费用。请仅使用获授权的演示资料。详见[配置说明](docs/guide.md#配置说明)。

### 2. 启动应用并导入条款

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

### 3. 验证样例报价

在新初始化的数据库上运行以下请求，预期返回 `status=calculated` 和 `total_premium=350.00`。报价使用数据库内的样例费率，条款问答需要完成知识库导入。

```powershell
$base = "http://127.0.0.1:8001"
Invoke-RestMethod "$base/health"
Invoke-RestMethod "$base/api/v1/products"
$body = @{ product_id = 6; plan_code = "standard"; age = 30; social_security = "yes"; deductible = 10000 } | ConvertTo-Json
Invoke-RestMethod "$base/api/v1/premiums/estimate" -Method Post -ContentType "application/json" -Body $body
```

更多验证方法见[自动化测试](docs/guide.md#测试与验证)。服务启动后可打开 [Swagger UI](http://127.0.0.1:8001/docs) 调试接口。
