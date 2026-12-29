# 安心保

## 首次配置

在项目根目录运行以下 PowerShell 命令。已有配置时请保留原文件。

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
if (!(Test-Path agent-service/.env)) { Copy-Item agent-service/.env.example agent-service/.env }
if (!(Test-Path deploy/milvus/user.yaml)) { Copy-Item deploy/milvus/user.example.yaml deploy/milvus/user.yaml }
```

- 根目录的 `.env` 设置 PostgreSQL 和 MinIO 的密码。使用已有数据卷时，请填写现有密码。
- 在 `agent-service/.env` 填写 DeepSeek API Key 和 MinerU Token。本地直接运行后端时，DB_PASSWORD 应与根目录的 POSTGRES_PASSWORD 一致。
- 在 `deploy/milvus/user.yaml` 的 apikey 字段填写 SiliconFlow 密钥。

完整启动使用 `docker compose up -d --build`。只启动基础服务时，在项目根目录运行 `docker compose --env-file .env -f deploy/docker-compose.yml up -d`。

## 提交前检查

只提交配置模板。请勿强制添加本地配置、打印凭据或把 API Key 写入前端环境变量。提交 Jupyter 笔记本前清除运行输出。
