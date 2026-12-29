import argparse
import asyncio
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from langchain_milvus import BM25BuiltInFunction, Milvus
from langchain_ollama import OllamaEmbeddings
from sqlalchemy import select
from app.rag.models import ParentChunk

from app.core.config import settings
from app.core.logging import get_logger
from app.infra.database import close_database, AsyncSessionFactory
from app.modules.product.models import Product
from app.modules.product.repository import ProductRepository
from app.rag.pipeline import RAGPipeline


logger = get_logger(__name__)


def create_vector_store() -> Milvus:
    embeddings = OllamaEmbeddings(
        model="qwen3-embedding:4b",
        dimensions=2560,
        validate_model_on_init=True,
    )
    return Milvus(
        embedding_function=embeddings,
        collection_name="insurance_collection",
        builtin_function=BM25BuiltInFunction(
            analyzer_params={"type": "chinese"}
        ),
        vector_field=["dense", "sparse"],
        search_params=[
            {"metric_type": "L2", "params": {}},
            {"metric_type": "BM25", "params": {}},
        ],
        connection_args={"uri": settings.rag.milvus_url},
        auto_id=True,
    )


async def find_all_products() -> list[Product]:
    async with AsyncSessionFactory() as session:
        repository = ProductRepository(session)
        return await repository.find_by_category()


async def main(resume=False, batch_id=None) -> None:
    vector_store = create_vector_store()
    pipeline = RAGPipeline(vector_store)

    try:
        products = await find_all_products()
        if resume:
            async with AsyncSessionFactory() as session:
                completed = set(await session.scalars(select(ParentChunk.product_id).distinct()))
            products = [p for p in products if p.id not in completed]
        logger.info("开始构建RAG知识库", product_count=len(products))

        for index, product in enumerate(products, start=1):
            logger.info(
                "开始处理保险产品",
                progress=f"{index}/{len(products)}",
                product_id=product.id,
                product_name=product.name,
            )
            await pipeline.ingest(product, batch_id=batch_id)
            batch_id = None
            logger.info("产品导入完成", product_id=product.id)

        logger.info("RAG知识库构建完成", product_count=len(products))
    finally:
        pipeline.close()
        vector_store.client.close()
        await close_database()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--resume", action="store_true", help="跳过已有父块的产品")
    parser.add_argument("--batch-id", help="为首个待处理产品复用已完成的 MinerU 批次")
    args = parser.parse_args()
    asyncio.run(main(args.resume, args.batch_id))
