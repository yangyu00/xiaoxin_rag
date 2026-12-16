"""集中式配置：环境变量 > 项目根 .env > 代码默认值。"""

from typing import Literal, List, Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
    )

    # 应用
    APP_TITLE: str = "FastAPI MinIO Milvus Service"
    APP_VERSION: str = "1.0.0"
    API_PREFIX: str = "/api/v1"

    # MinIO
    MINIO_ENDPOINT: str = "localhost:9000"
    MINIO_ACCESS_KEY: str = "minioadmin"
    MINIO_SECRET_KEY: str = "minioadmin"
    MINIO_SECURE: bool = False
    MINIO_BUCKET_NAME: str = "yybucket"
    MINIO_REGION: Optional[str] = None
    MINIO_FILE_PREFIX: str = "uploaded_files"
    # 单次流式下载读取块大小（字节）：太小会让每个文件产生大量线程池投递
    MINIO_DOWNLOAD_CHUNK_SIZE: int = 256 * 1024
    # 批量上传同时在途的「读取 + 上传」数量
    MINIO_UPLOAD_CONCURRENCY: int = 10

    # Milvus
    MILVUS_URI: str = "http://localhost:19530"
    MILVUS_COLLECTION_NAMES: List[str] = ["region", "region_test"]
    MILVUS_PARTITION_NAMES: List[str] = [
        "region999", "region531", "region532", "region533", "region534",
        "region535", "region536", "region537", "region538", "region539",
        "region530", "region543", "region546", "region631", "region632",
        "region633", "region634", "region635",
    ]
    MILVUS_DEFAULT_COLLECTION: str = "region_test"
    MILVUS_VECTOR_DIMENSION: int = 1024
    # HNSW 查询时候选池大小 (ef)。必须 >= limit，越大召回越高、延迟越高。
    MILVUS_SEARCH_EF: int = 64
    # get_qa_by_ids 的取数后端：
    #   search_hydrate = get 完整时零次 Embedding 调用、零次 search；仅 metadata 为空的行按 text 分组做 embedding + search 回填（受 MILVUS_HYDRATE_SEARCH_LIMIT 约束）；
    #   direct_query   = 单次 query(filter="id in [...]") 精确取全部字段，无需 embedding。
    # 切换前请用 tools/verify_query_backend.py --collection <目标集合> 跑只读模式复验，退出码 0 且 switch_ready=true 后才可切换。
    MILVUS_QUERY_BACKEND: Literal["search_hydrate", "direct_query"] = "search_hydrate"
    # search_hydrate 后端回填 metadata 时的 search 候选上限；超过该规模会静默漏回填。
    MILVUS_HYDRATE_SEARCH_LIMIT: int = 999

    # Embedding API（OpenAI 兼容 /v1/embeddings）
    EMBEDDING_API_URL: str = "http://134.84.148.13:11434/v1/embeddings"
    EMBEDDING_API_KEY: Optional[str] = None
    EMBEDDING_API_TIMEOUT: int = 120
    EMBEDDING_API_BATCH_SIZE: int = 10
    EMBEDDING_MODEL: str = "text-embedding-ada-002"
    EMBEDDING_MAX_RETRIES: int = 3
    # 一次批量请求的总重试预算（秒），需与 EMBEDDING_API_TIMEOUT 一起调节
    EMBEDDING_RETRY_MAX_TIME: int = 120
    # Excel 导入流水线中「向量化 + 入库」的分块行数，控制峰值内存与在途请求
    EMBEDDING_INSERT_CHUNK_SIZE: int = 200

    # 运行参数
    MAX_UPLOAD_SIZE: int = 50 * 1024 * 1024
    MAX_CONCURRENT_REQUESTS: int = 10
    THREAD_POOL_EXECUTOR_WORKERS: int = 10
    # 进程内上传任务表的最大条目数（终态任务按时间淘汰）
    TASK_STORE_MAX_SIZE: int = 1000


settings = Settings()
