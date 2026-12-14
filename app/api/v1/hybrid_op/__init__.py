from fastapi import APIRouter
from app.api.v1.hybrid_op import document_op

# 创建向量域的总路由
router = APIRouter(prefix="/hybrid_op")

# 挂载子模块，并添加该域特有的前缀
# 结果：所有 hybrid_op 下的接口都会自动带上 /hybrid_op 前缀
router.include_router(document_op.router, prefix="/document_op", tags=["hybrid - upload"])
