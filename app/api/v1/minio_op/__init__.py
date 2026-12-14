from fastapi import APIRouter
from app.api.v1.minio_op import buckets, files

# 创建存储域的总路由
router = APIRouter(prefix="/minio_op")

# 挂载子模块，并添加该域特有的前缀
# 结果：所有 minio_op 下的接口都会自动带上 /minio_op 前缀
router.include_router(buckets.router, prefix="/buckets", tags=["minio - buckets"])
router.include_router(files.router, prefix="/files", tags=["minio - files"])
