# LangGraph 投保与理赔申请

这是虚构资料的本地教学流程。沿用项目的 `x-user-id` 演示身份，浏览器可修改请求头。不要部署到公网、录入真实资料或上传真实证件及病历。没有接入核保、支付、保险公司理赔或审核员后台。

## 体验

按项目原有方式启动前后端。后端启动时复用 PostgreSQL 检查点和已有业务表，按需创建 `workflow_applications` 和 `workflow_documents`。已有数据库需要包含项目初始化脚本的费率、报价、订单、保单扩展字段等结构。顾问页点「投保与理赔」，或登录后打开 `/apply`。

1. 点击「投保申请」，选择尊享 e 生标准计划，填写 30 岁、有社保、免赔额 10000 元。项目初始化样例的试算保费为 350 元。确认后生成待支付订单。此时刷新页面仍可继续模拟支付。出单后可在顾问页查询保单。
2. 点击「理赔申请」，选择演示医疗保单，填写出险日期、事故类型、总费用和医保报销。用虚构 PDF、PNG 或 JPEG 完成两项材料上传，每份最多 5 MB。确认页可以修改并重新核对。提交后产生状态为 submitted 的演示案件，可在顾问页查询理赔进度。总费用不会作为赔付金额。
3. 「稍后继续」返回列表，保留已提交步骤和已上传材料。尚未点击下一步的输入只在浏览器当前表单中。取消申请会关闭待支付订单或删除该申请的演示附件。已提交或已出单的结果不会被取消覆盖。

## 阅读代码

- `graphs.py` 定义两条 StateGraph。选择、填表、补材料、确认和模拟支付都通过 interrupt 等待输入。先读 confirm 节点，它演示了通过 Command 跳转到修改、取消或下一步。
- `schemas.py` 定义各步骤可接受的输入。服务端用当前中断选择校验模型，客户端不能指定下一个节点。
- `router.py` 按用户和申请类型锁定业务行，再使用服务器生成的独立线程 ID 恢复。一次 HTTP 请求只执行到下一次中断或结束。用户等待期间不持有行锁。
- `business.py` 复用现有费率服务，试算有效期 15 分钟。确认后保存报价和待支付订单，模拟支付时重新核对费率和方案项。材料仅检查文件头、大小和演示清单的类别，未做病历解析或真实性核验。
- `models.py` 保存申请索引、最终回执和附件。结构化表单留在检查点，附件留在业务表中。两者均未设置自动过期清理。

## HTTP 接口

基址为 `/api/v1/insurance-applications` 或 `/api/v1/claim-applications`，请求携带演示头 `x-user-id: 1`。

| 方法 | 相对路径 | 请求 |
| --- | --- | --- |
| POST | 基址 | `{"request_id":"客户端生成的 UUID"}`，重试沿用同一 ID |
| GET | 基址 | 我的申请列表 |
| GET | `/{id}` | 查询进度和最新 interrupt |
| POST | `/{id}/resume` | `{"confirmation_id":"当前中断 ID","data":{...}}` |
| POST | `/{id}/cancel` | `{"confirmation_id":"当前中断 ID"}` |
| POST | `/{id}/retry` | 从未完成的节点恢复，不会越过用户确认 |
| POST | `/{id}/documents?category=invoice&confirmation_id=...` | 仅理赔，文件原始字节，重复上传同一类别会替换 |

| interrupt.kind | data 示例 |
| --- | --- |
| select_product | 从 options 取 product_id、plan_code 及存在的 item_id |
| insured_form | `{"declaration":"demo_self","age":30,"social_security":"yes","deductible":10000}` |
| select_policy | 从 options 取 policy_id |
| accident_form | `{"accident_date":"2026-01-15","accident_type":"accident","total_expense":"180000","medical_reimbursement":"80000"}` |
| materials | 上传完毕后传 `{"action":"check"}` |
| order_confirmation / claim_confirmation | action 取 approve、edit 或 reject |
| demo_payment | action 取 simulate_pay 或 reject |

同一申请使用同一业务 ID，终态重复请求返回原回执。过期的中断 ID 在非终态返回 409，先重新获取进度。节点执行失败后查询进度，如状态为 retryable 则调用 retry。LangGraph 和业务库使用不同事务，出单或建案与终态回执在同一业务事务提交，即使最后一次检查点未写入仍可读回回执。

## 回归测试

在 agent-service 目录执行 `.venv/Scripts/python.exe -X utf8 -m unittest discover -s test -v`。默认执行内存用例。完整 PostgreSQL 测试仅连接 127.0.0.1 上显式指定端口的 workflow_test 库，会在里面写入演示数据。以下命令用于全新的临时容器。

```powershell
docker run --rm -d --name hm-workflow-test -p 127.0.0.1:56549:5432 -e POSTGRES_PASSWORD=local-workflow-only -e POSTGRES_DB=workflow_test postgres:16-alpine
docker cp ../deploy/postgres/init/01-init-biz-schema.sql hm-workflow-test:/tmp/init.sql
docker exec hm-workflow-test pg_isready -U postgres -d workflow_test
# 确认 accepting connections 后执行
docker exec hm-workflow-test psql -v ON_ERROR_STOP=1 -U postgres -d workflow_test -f /tmp/init.sql
$env:WORKFLOW_TEST_PORT = "56549"
.venv/Scripts/python.exe -X utf8 -m unittest discover -s test -v
Remove-Item Env:WORKFLOW_TEST_PORT
docker stop hm-workflow-test
```
