from fastapi import APIRouter
from app.api.v1.milvus_op import collections, vectors

# 创建向量域的总路由
router = APIRouter(prefix="/milvus_op")

# 挂载子模块，并添加该域特有的前缀
# 结果：所有 milvus_op 下的接口都会自动带上 /milvus_op 前缀
router.include_router(collections.router, prefix="/collections", tags=["milvus - collections"])
router.include_router(vectors.router, prefix="/vectors", tags=["milvus - vectors"])
