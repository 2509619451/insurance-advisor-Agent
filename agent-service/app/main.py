from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, Query,Request
from fastapi.responses import JSONResponse
from app.core.config import settings
import sys
from app.core.exceptions import ApplicationError
from app.core.logging import get_logger,configure_logging
from app.agents.orchestrator import init_insurance_orchestrator
from app.workflows.graphs import build_workflows
from app.workflows.models import Application, Document
from app.workflows.router import router as workflows_router
#配置日志
configure_logging(settings.logging.level)

logger=get_logger(__name__)

#数据池初始化
@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(f"【{settings.app.name}】应用启动中...")
    from app.infra.database import check_database, close_database
    from app.infra.checkpointer import close_checkpointer, init_checkpointer
    from app.rag import close_rag
    try:
        await check_database()
        from app.infra.database import engine
        from app.modules.profile.service import UserProfile
        async with engine.begin() as connection:
            await connection.run_sync(UserProfile.__table__.create, checkfirst=True)
            # 附件表引用申请表主键，首次启动时先创建申请表。
            await connection.run_sync(Application.__table__.create, checkfirst=True)
            await connection.run_sync(Document.__table__.create, checkfirst=True)
        checkpointer=await init_checkpointer()
        # 启动时编译两张业务图并复用检查点连接池。每次请求只注入本次申请的上下文。
        app.state.workflows = build_workflows(checkpointer)
        app.state.agent=init_insurance_orchestrator(checkpointer)
        yield
    finally:
        logger.info("应用关闭中... ")
        close_rag()
        await close_database()
        await close_checkpointer()


#FastAPI

app= FastAPI(
    title=settings.app.name,
    debug=settings.app.debug,
    lifespan=lifespan
)


from app.modules.product.router import router as product_router
from app.modules.chat_threads.router import  router as chat_threads_router
from app.modules.chat.router import router as chat_router
from app.modules.policies.router import router as policies_router
from app.modules.claims.router import router as claims_router
from app.modules.profile.router import router as profile_router
from app.modules.premium.router import router as premium_router
# 创建 app 后注册路由
app.include_router(product_router)
app.include_router(policies_router)
app.include_router(claims_router)
app.include_router(profile_router)
app.include_router(premium_router)
# 申请接口独立于聊天 SSE，填写表单期间用户仍可继续咨询。
app.include_router(workflows_router)

app.include_router(chat_threads_router)

app.include_router(chat_router)


@app.exception_handler(ApplicationError)
async def handle_application_error(
    request: Request,
    exc: ApplicationError, # 捕获到的异常（这里用自定义异常基类捕获，所有业务异常都会匹配到）
) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code, # 异常中自带status
        content={
            "code": exc.code,        # 异常中自带code
            "message": exc.message,  # 异常中自带message
        },
    )

@app.get("/health", summary="健康检测接口")
async def health_check() -> dict[str, str]:
    logger.info("执行健康检查")
    return {"status": "ok"}

@app.get("/book")
async def get_user_id_name(
        id:int=Query(0,gt=0,lt=100,description="图书分类"),
        money:int=Query(100,description=" 图书价格")
):
    return {"id":id,"money":money}



if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=settings.app.host,
        port=settings.app.port,
        reload=False,
        loop= "asyncio:SelectorEventLoop" if sys.platform == "win32" else "auto",
    )
