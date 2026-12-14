"""全局常量：消除散落在业务代码中的魔法值。"""

from app.config import settings

# Milvus 业务集合使用 HNSW 索引（M=16, efConstruction=200），
# 其查询参数是 ef；nprobe 属于 IVF 族索引，传了不会生效。
HNSW_EF_UPPER_BOUND = 32768

# Embedding 输入处理
MAX_EMBEDDING_TEXT_LENGTH = 8000

# 文档业务约定
EXCEL_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EXCEL_STANDARD_QUESTION_COLUMN = "*标准问题"
EXCEL_ANSWER_COLUMN = "*答案"
QA_FILE_PATH = "no file"

# 健康检查聚合结果
HEALTHY = "healthy"
UNHEALTHY = "unhealthy"
DEGRADED = "degraded"


def build_search_params(limit: int) -> dict:
    """按本次查询的 limit 构造 HNSW 检索参数。

    ef 必须至少等于 limit，否则 Milvus 无法保证返回 limit 条候选；
    用配置值留出召回余量，并夹在 HNSW 允许的范围内。
    """
    ef = min(max(settings.MILVUS_SEARCH_EF, limit), HNSW_EF_UPPER_BOUND)
    return {"metric_type": "COSINE", "params": {"ef": ef}}
