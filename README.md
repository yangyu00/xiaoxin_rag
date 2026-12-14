# xiaoxin_rag

> 基于 FastAPI 的 RAG 知识库后端服务：**MinIO 存原始文件、Milvus 存向量、外部 Embedding API 负责文本向量化**。以 Excel 知识表批量导入为核心入口，同时提供 QA 对（问题—答案）的单条维护、语义检索、集合/分区/存储桶管理等完整 HTTP 接口。

本文档依据仓库 `master` 分支当前源码整理，所有接口、字段、配置项与目录结构均以代码实际内容为准。

## 目录

- [1. 项目概述](#1-项目概述)
- [2. 架构设计](#2-架构设计)
- [3. 目录结构](#3-目录结构)
- [4. 快速开始](#4-快速开始)（含 4.6 单机 Milvus 部署编排对接）
- [5. 配置项详解](#5-配置项详解)
- [6. 存储与数据模型](#6-存储与数据模型)
- [7. API 参考](#7-api-参考)
- [8. 典型工作流与调用示例](#8-典型工作流与调用示例)
- [9. 测试脚本](#9-测试脚本)
- [10. 注意事项与已知限制](#10-注意事项与已知限制)
- [11. 文档说明](#11-文档说明)

---

## 1. 项目概述

### 1.1 核心能力

| 能力 | 说明 |
| --- | --- |
| Excel 知识库导入 | 上传 `.xlsx` / `.xls`，异步解析「`*标准问题`」列，逐行生成 embedding，写入 Milvus；原始文件同步归档到 MinIO |
| 异步任务 | 上传接口返回 `202` + `file_id`，后台任务负责解析/向量化/入库，可查询状态、进度与结果 |
| 语义检索 | 对查询文本调用 Embedding API 生成向量，在 Milvus 中按 COSINE 相似度检索，可按区域分区限定范围 |
| QA 对维护 | 单条 QA 的插入、按 ID 查询、按指定 ID 更新（upsert）、按 ID 列表删除 |
| 集合/分区管理 | 启动时自动初始化业务集合与分区；支持动态 Schema 建集合、删除集合或分区、统计信息、分页查询 |
| 对象存储管理 | 存储桶的列举/创建/删除/确保存在/存在性检查；文件的列举/上传/批量上传/流式下载/信息查询/删除/预签名 URL |
| 文件与向量联动删除 | 按 `file_id` 同时清理 MinIO 前缀下的对象与 Milvus 中 `file_id` 匹配的向量 |
| 可观测性 | `/health` 聚合 MinIO、Milvus、Embedding API 三路健康状态；统一日志与全局异常处理；Swagger / ReDoc 文档 |

### 1.2 技术栈

仓库中**没有提供** `requirements.txt`、`pyproject.toml`、`Pipfile`、`Dockerfile` 或 CI 配置；以下依据源码 `import` 与注释推断，属于运行所需的最小依赖集合：

| 组件 | 用途 |
| --- | --- |
| Python 3.11 | `.idea/misc.xml` 中记录的 PyCharm 项目 SDK 版本 |
| `fastapi`、`uvicorn`、`starlette` | HTTP 框架与 ASGI 服务器；`CORSMiddleware`、`BackgroundTasks`、`Depends`、`APIRouter`、`StreamingResponse` |
| `pydantic`、`pydantic-settings` | 请求/响应模型校验、`BaseSettings` 读取 `.env` |
| `python-multipart` | `UploadFile` / `File` / `Form` 表单上传 |
| `pymilvus`（2.5+ 异步客户端） | `AsyncMilvusClient`、`CollectionSchema`、`FieldSchema`、`DataType`、`IndexParams`、`Collection` 同步分页查询 |
| `minio` | 同步 `Minio` 客户端 + `DeleteObject`、`S3Error`，通过线程池包装为异步 |
| `aiohttp`、`backoff` | 访问外部 Embedding API、指数退避重试 |
| `pandas` + Excel 引擎（`openpyxl` / `xlrd`） | `pd.read_excel` 解析上传的 Excel 字节流 |
| `requests` | 仅 `my_test_unit/` 下的接口测试脚本使用 |

外部服务依赖三项：

1. **MinIO**（S3 兼容对象存储，端口由 `MINIO_ENDPOINT` 指定）
2. **Milvus**（`MILVUS_URI`，使用 `AsyncMilvusClient`）
3. **Embedding API**（兼容 OpenAI `/v1/embeddings` 形态：请求 `{"input": 文本, "model": 模型名}`，响应取 `data[0].embedding`；`.env` 中模型为 `bge-m3`，向量维度 1024）

其中前两项可由用户提供的单机 `docker-compose.yml` 一并拉起（etcd + MinIO + Milvus v2.6.28 standalone，见 **4.6 节**）；Embedding API 不在该编排内，仍需单独提供。

---

## 2. 架构设计

### 2.1 分层结构

```
app/main.py                     应用装配：lifespan、CORS、路由注册、健康检查、全局异常处理
   │
app/api/v1/                    路由层（Router）：参数校验、Pydantic 模型、HTTP 状态码、后台任务调度
   ├── minio_op/               buckets.py、files.py
   ├── milvus_op/              collections.py、vectors.py
   └── hybrid_op/              document_op.py
   │
app/services/                  业务层（Service）：编排多个客户端，实现业务规则
   ├── minio_op/               bucket_service.py、file_service.py
   ├── milvus_op/              collection_service.py、vector_service.py
   └── hybrid_op/              base_document_service.py（基类）+ excel_service.py（子类）
   │
app/core/                      核心客户端层（Client）：单例封装，贴近第三方 SDK
   ├── minio_client.py         AsyncMinioClient（ThreadPoolExecutor 包装同步 SDK）
   ├── milvus_client.py        MyAsyncMilvusClient（继承 AsyncMilvusClient）
   └── embeddings_api.py       AsyncEmbeddingAPI（aiohttp + 信号量 + 重试）
   │
app/config.py                  Settings(BaseSettings)，全局单例 settings
app/utils/excel_utils.py       文件 ID 生成、扩展名校验、标签字符串解析
```

三个核心客户端均为**单例模式**（`__new__` 返回 `_instance`），各 Service 在 `__init__` 中直接构造并复用同一实例；`app/main.py` 通过 FastAPI `Depends` 在 `/health` 中注入它们。

### 2.2 路由挂载关系

```
app.include_router(api_router, prefix="/api/v1")
└── api_router
    ├── minio_router   prefix="/minio_op"    tags=["minio Domain"]
    │   ├── buckets    prefix="/buckets"     tags=["minio - buckets"]
    │   └── files      prefix="/files"       tags=["minio - files"]
    ├── milvus_router  prefix="/milvus_op"   tags=["milvus Domain"]
    │   ├── collections prefix="/collections" tags=["milvus - collections"]
    │   └── vectors     prefix="/vectors"     tags=["milvus - vectors"]
    └── hybrid_router  prefix="/hybrid_op"   tags=["hybrid Domain"]
        └── document_op prefix="/document_op" tags=["hybrid - upload"]
```

因此所有业务接口都以 `/api/v1/{域}/{子域}` 开头，例如 `/api/v1/milvus_op/vectors/semantic_search`。

### 2.3 应用生命周期（lifespan）

`main.py` 的 `lifespan` 在**启动时**依次执行：

1. 构造 `AsyncMinioClient`、`MyAsyncMilvusClient`、`AsyncEmbeddingAPI`；
2. 分别调用三者 `health_check()` 并打印日志；
3. `BucketService().initialize_business_bucket()` —— 确保 `MINIO_BUCKET_NAME` 桶存在；
4. `CollectionService().initialize_collections()` —— 按 `DocumentSchemaManager` 定义的业务 Schema 创建/加载 `MILVUS_COLLECTION_NAMES` 中的集合，并确保 `MILVUS_PARTITION_NAMES` 中的分区存在。

上述步骤整体包在 `try/except` 中，异常只记录 `warning`，**不会阻止应用启动**（详见第 10 节）。关闭时依次 `await close()` 释放 MinIO 线程池、Milvus 连接与 aiohttp 会话。

### 2.4 全局行为

- CORS：`allow_origins=["*"]`、`allow_credentials=True`、`allow_methods=["*"]`、`allow_headers=["*"]`（源码注释标注「生产环境应限制来源」）。
- 异常处理：`RequestValidationError` → 400（返回 `detail` 与 `body`）；`StarletteHTTPException` → 原状态码 + `detail`；未捕获 `Exception` → 500（返回 `detail: "Internal server error"` 与 `error` 字符串）。
- 日志：`logging.basicConfig(level=INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')`。
- 交互式文档：`/docs`（Swagger UI）、`/redoc`（ReDoc）。

---

## 3. 目录结构

```
xiaoxin_rag/
├── .env                                     环境变量文件（随仓库提交）
├── .idea/                                   PyCharm 项目配置
│   ├── .gitignore
│   ├── deployment.xml                        远程部署映射配置
│   ├── inspectionProfiles/
│   │   ├── Project_Default.xml
│   │   └── profiles_settings.xml
│   ├── milvus.iml
│   ├── misc.xml                              Python 3.11 SDK
│   ├── modules.xml
│   └── vcs.xml
├── app/
│   ├── __init__.py
│   ├── config.py                             Settings 配置类（61 行）
│   ├── main.py                              应用入口（201 行）
│   ├── api/
│   │   ├── __init__.py
│   │   └── v1/
│   │       ├── __init__.py                   api_router 聚合
│   │       ├── hybrid_op/
│   │       │   ├── __init__.py
│   │       │   └── document_op.py           Excel 上传/任务/检索/删除（358 行）
│   │       ├── milvus_op/
│   │       │   ├── __init__.py
│   │       │   ├── collections.py           集合与分区接口（208 行）
│   │       │   └── vectors.py               向量与 QA 接口（266 行）
│   │       └── minio_op/
│   │           ├── __init__.py
│   │           ├── buckets.py               存储桶接口（147 行）
│   │           └── files.py                 文件接口（227 行）
│   ├── core/
│   │   ├── __init__.py
│   │   ├── embeddings_api.py                Embedding API 客户端（241 行）
│   │   ├── milvus_client.py                 Milvus 客户端（278 行）
│   │   └── minio_client.py                  MinIO 客户端 + 数据模型（440 行）
│   ├── services/
│   │   ├── __init__.py
│   │   ├── hybrid_op/
│   │   │   ├── __init__.py
│   │   │   ├── base_document_service.py     文件检索/联动删除基类（174 行）
│   │   │   └── excel_service.py             Excel 上传处理服务（267 行）
│   │   ├── milvus_op/
│   │   │   ├── __init__.py
│   │   │   ├── collection_service.py        集合服务 + Schema 定义（443 行）
│   │   │   └── vector_service.py            向量服务 + 搜索模型（470 行）
│   │   └── minio_op/
│   │       ├── __init__.py
│   │       ├── bucket_service.py            存储桶服务（114 行）
│   │       └── file_service.py              文件服务（160 行）
│   └── utils/
│       ├── __init__.py
│       └── excel_utils.py                   工具函数（37 行）
└── my_test_unit/                             接口测试脚本与样例数据
    ├── hybrid_test/                          document_delete_test.py、documents_search_test.py、
    │                                         excel_upload_test.py、knowledge.xlsx
    ├── milvus_test/
    │   ├── collections_test/                 7 个集合/分区相关脚本
    │   └── vectors_test/                    5 个向量相关脚本
    └── minio_test/
        ├── buckets_test/                    6 个存储桶脚本
        └── files_test/                      9 个文件脚本 + test00.xlsx +
                                             upload/test01~03.xlsx
```

包体共 71 个文件：29 个 `app/` 下的 Python 模块、27 个 `my_test_unit/` 下的测试脚本、5 个 `.xlsx` 样例、`.idea` 配置、`.env` 与 `README.md`。仓库未提供 LICENSE、依赖清单与测试用例框架配置。

---

## 4. 快速开始

### 4.1 前置条件

- Python 3.11（与 `.idea/misc.xml` 记录一致）
- 可访问的 MinIO 服务、Milvus 服务（2.5+ 支持 `AsyncMilvusClient`）；本机若使用随附的 `docker-compose.yml`，按 **4.6 节** 用 Docker Compose 一键启动即可（服务端为 Milvus v2.6.28）
- 一个兼容 OpenAI `/v1/embeddings` 的向量化服务；输出维度必须与 `MILVUS_VECTOR_DIMENSION`（默认 1024）一致，且该服务**不在**上述编排内

### 4.2 安装依赖

仓库没有依赖清单，可按下列命令安装（依据源码 import 推断）：

```bash
python -m venv .venv && source .venv/bin/activate
pip install fastapi uvicorn pydantic pydantic-settings python-multipart \
            "pymilvus>=2.5" minio aiohttp backoff pandas openpyxl \
            requests
```

> 若需要支持 `.xls`，还需安装 `xlrd`；`validate_excel_file()` 允许 `.xls`，但 `pd.read_excel` 依赖对应引擎。测试脚本单独需要 `requests`。

### 4.3 配置

配置通过 `pydantic-settings` 的 `BaseSettings` 读取，优先级为：**环境变量 > 项目根目录 `.env` > `config.py` 中的默认值**；`case_sensitive=True`，`env_file_encoding='utf-8'`。

仓库自带的 `.env` 覆盖了 MinIO 连接信息、Milvus URI/维度/默认集合、Embedding API 地址/模型/超时/批量大小/重试次数以及 `MAX_CONCURRENT_REQUESTS`，其中**包含开发用的明文账号口令与内网地址**，部署前必须替换为自己的环境值，且建议从版本库中移除（见第 10 节）。

最小可用配置示例（写成 `.env` 或直接导出环境变量）：

```dotenv
# MinIO（使用 4.6 节编排时，宿主侧 API 端口为 39000）
MINIO_ENDPOINT=<minio-host>:39000
MINIO_ACCESS_KEY=<access-key>
MINIO_SECRET_KEY=<secret-key>
MINIO_SECURE=false
MINIO_BUCKET_NAME=yybucket
MINIO_FILE_PREFIX=uploaded_files

# Milvus
MILVUS_URI=http://<milvus-host>:19530
MILVUS_VECTOR_DIMENSION=1024
MILVUS_DEFAULT_COLLECTION=region_test

# Embedding API（OpenAI 兼容 /v1/embeddings）
EMBEDDING_API_URL=http://<embedding-host>:<port>/v1/embeddings
EMBEDDING_API_KEY=
EMBEDDING_MODEL=bge-m3
EMBEDDING_API_TIMEOUT=30
EMBEDDING_API_BATCH_SIZE=10
EMBEDDING_MAX_RETRIES=3

# 应用
MAX_CONCURRENT_REQUESTS=10
```

> 配置说明：仓库自带的 `.env` 中 `MINIO_ENDPOINT` 端口为 `39000`，`MILVUS_URI` 端口为 `19530`，`MINIO_SECURE=false`；`<access-key>` / `<secret-key>` 按实际 MinIO 服务填写。

### 4.4 启动

`app/main.py` 的 `__main__` 分支使用 `uvicorn.run("app.main:app", host="0.0.0.0", port=33333, reload=False, log_level="warning", server_header=False)`，因此：

```bash
# 方式一：直接运行模块（端口 33333）
python -m app.main

# 方式二：uvicorn（可自行指定端口/热重载）
uvicorn app.main:app --host 0.0.0.0 --port 33333
```

所有 `my_test_unit/` 脚本中的 `BASE_URL` 均为 `http://localhost:33333`，与上一致。

`uvicorn.run()` 以 `reload=False` 启动单进程常驻服务；`lifespan` 内的三个客户端均为单例，关闭时依次 `await close()`（见 2.3）。仓库不含依赖清单、Dockerfile 或部署编排文件，进程编排需自行准备。

### 4.5 验证

```bash
curl http://localhost:33333/
curl http://localhost:33333/health
# 浏览器打开 http://localhost:33333/docs
```

`/health` 返回形如：

```json
{
  "status": "healthy | degraded",
  "service": "FastAPI MinIO Milvus Service",
  "version": "1.0.0",
  "embedding_api": "<EMBEDDING_API_URL>",
  "milvus_uri": "<MILVUS_URI>",
  "services": {
    "minio": {"status": "healthy", "minio_endpoint": "...", "bucket_count": 0},
    "milvus": {"status": "healthy", "response_time_ms": 0.0, "collections_count": 0, "uri": "..."},
    "embedding_api": {"status": "healthy", "response_time_ms": 0.0, "embedding_model_info": {}}
  }
}
```

三项全部 `healthy` 时整体为 `healthy`，否则 `degraded`；检查过程抛异常时返回 503 与 `{"status": "unhealthy", ...}`。

### 4.6 基础设施：单机 Milvus 部署（`docker-compose.yml`）

项目依赖的 **MinIO + Milvus** 可以由一份单机 `docker-compose.yml` 一次性拉起（文件由用户提供，独立于源码包体）。该编排版本为 `3.5`，创建名为 `milvus` 的默认网络，三个服务均为 `security_opt: seccomp=unconfined`。

#### 4.6.1 组件清单

| 服务 | 容器名 | 镜像 | 角色与关键配置 |
| --- | --- | --- | --- |
| `etcd` | `milvus-etcd` | `quay.io/coreos/etcd:v3.6.6` | Milvus 元数据存储。`ETCD_AUTO_COMPACTION_MODE=revision`、`ETCD_AUTO_COMPACTION_RETENTION=1000`、`ETCD_QUOTA_BACKEND_BYTES=4294967296`（4 GiB）、`ETCD_SNAPSHOT_COUNT=50000`；启动命令 `etcd -advertise-client-urls=http://etcd:12379 -listen-client-urls http://0.0.0.0:12379 --data-dir /etcd` |
| `minio` | `milvus-minio` | `minio/minio:RELEASE.2025-07-23T15-54-02Z` | 对象存储，**同时承担两种用途**：Milvus 内部对象存储（由 `standalone` 的 `MINIO_ADDRESS=minio:9000` 指向）与本项目业务文件桶。凭据 `MINIO_ACCESS_KEY=minioadmin` / `MINIO_SECRET_KEY=minioadmin`；命令 `minio server /minio_data --console-address ":39001"` |
| `standalone` | `milvus-standalone` | `milvusdb/milvus:v2.6.28` | Milvus 单机服务，`restart: always`，命令 `["milvus", "run", "standalone"]`。`ETCD_ENDPOINTS=etcd:12379`、`MINIO_ADDRESS=minio:9000`、`MQ_TYPE=woodpecker`（内置消息队列，**无需额外部署 Pulsar/Kafka**）；`depends_on: etcd, minio` |

版本对齐：编排中的服务端为 **Milvus v2.6.28**；项目侧的 `MyAsyncMilvusClient` 继承 `AsyncMilvusClient`（1.2 节按 `pymilvus` 2.5+ 推断），通过 `http://<host>:19530` 连接。注意 etcd 使用 `12379` 端口而非常见的 `2379`。

#### 4.6.2 端口映射与项目配置对齐（最关键的对接点）

| 宿主端口 | 容器端口 | 用途 | 对应项目配置 |
| --- | --- | --- | --- |
| `39000` | `minio:9000` | MinIO S3 API | **`MINIO_ENDPOINT`** |
| `39001` | `minio:39001` | MinIO Console（浏览器） | — |
| `19530` | `standalone:19530` | Milvus gRPC / SDK | **`MILVUS_URI`** |
| `19091` | `standalone:9091` | Milvus `/healthz` 健康检查 | 运维检查，非项目配置 |
| 未映射 | `etcd:12379` | 仅 compose 网络内访问 | — |

> MinIO 的 API 端口由 `MINIO_ENDPOINT` 指定；仓库 `.env` 中该值使用 `39000` 端口。`MILVUS_URI` 的端口为 `19530`，`MINIO_SECURE=false`。

同机部署时建议的配置对应关系：

| 变量 | 建议值 | 依据 |
| --- | --- | --- |
| `MINIO_ENDPOINT` | `<宿主IP>:39000` | 仓库 `.env` 使用 `39000` 端口 |
| `MINIO_ACCESS_KEY` / `MINIO_SECRET_KEY` | `minioadmin` / `minioadmin` | 编排 `environment`，与 `config.py` 默认值、仓库 `.env` 一致，可直接沿用（生产须改，见第 10 节） |
| `MINIO_SECURE` | `false` | 编排使用 HTTP |
| `MILVUS_URI` | `http://<宿主IP>:19530` | 编排 `19530:19530` |
| `MILVUS_VECTOR_DIMENSION` | `1024` | 由 Embedding 模型决定，与编排无关；须与 `EMBEDDING_MODEL` 输出维度一致 |
| `EMBEDDING_API_URL` | **需单独部署** | 编排 **不包含** Embedding 服务，见下文 |

#### 4.6.3 启动与验证

```bash
# 在 docker-compose.yml 所在目录
docker compose up -d
docker compose ps

# 通过宿主映射端口检查（容器内为 9000 / 9091）
curl -f http://localhost:39000/minio/health/live
curl -f http://localhost:19091/healthz
# MinIO 控制台：http://localhost:39001

# 指定数据卷根目录（默认当前目录下的 ./volumes）
DOCKER_VOLUME_DIRECTORY=/data/milvus docker compose up -d
```

编排内置的健康检查：`etcd` 用 `etcdctl --endpoints=http://localhost:12379 endpoint health`、`minio` 用 `curl -f http://localhost:9000/minio/health/live`、`standalone` 用 `curl -f http://localhost:9091/healthz`；三者均为 `interval: 30s`、`timeout: 20s`、`retries: 3`，其中 `standalone` 额外有 `start_period: 90s`。`depends_on` 保证 etcd、minio 先于 Milvus 启动。

**两层健康检查要区分**：compose 的 healthcheck 是容器级，项目的 `/health`（4.5 节）是应用级聚合 MinIO / Milvus / Embedding API。由于 `lifespan` 自检失败只记 warning、不阻断启动（见第 10 节），建议在 `docker compose ps` 显示三服务 healthy 之后再启动 App，并用 `/health` 复核。

#### 4.6.4 数据持久化与网络

- 三个服务的数据卷由 `${DOCKER_VOLUME_DIRECTORY:-.}/volumes/<服务名>` 挂载：`etcd → /etcd`、`minio → /minio_data`、`standalone → /var/lib/milvus`。设置 `DOCKER_VOLUME_DIRECTORY` 可统一迁移持久化目录。
- 默认网络名为 `milvus`；`standalone` 通过服务名 `etcd:12379`、`minio:9000` 访问依赖，因此这些服务名不要随意改动。
- `standalone` 设了 `restart: always`，宿主机重启后会自恢复。

#### 4.6.5 编排未覆盖的部分

这份编排**只提供 etcd、MinIO、Milvus 三项**，不包含 App 本身，也不包含 **Embedding API**。而项目的 `/health`、Excel 导入、QA 插入与 `semantic_search` 都强依赖 Embedding 服务：需另行部署兼容 OpenAI `/v1/embeddings` 的服务（仓库 `.env` 指向 `http://134.84.255.11:9401/v1/embeddings`，模型 `bge-m3`，输出维度 1024），并保证 `EMBEDDING_API_URL` 可达、`MILVUS_VECTOR_DIMENSION` 与之匹配。

此外，这是 `standalone` 单机编排（配合 `MQ_TYPE=woodpecker`、单实例 etcd/MinIO），适合本地开发与功能验证；生产高可用需另做分布式部署与鉴权加固。

---

## 5. 配置项详解

以下为 `app/config.py` 中 `Settings` 的完整字段。「代码默认值」是未设置环境变量且未被 `.env` 覆盖时的取值；「使用情况」依据源码中对 `settings.*` 的实际引用统计（含 `getattr(settings, ...)` 形式）。

### 5.1 MinIO

| 变量 | 代码默认值 | 说明 | 使用情况 |
| --- | --- | --- | --- |
| `MINIO_ENDPOINT` | `localhost:9000` | MinIO 地址（`host:port`）；仓库 `.env` 使用 `39000` 端口 | 用于 `_create_sync_client()` |
| `MINIO_ACCESS_KEY` | `minioadmin` | 访问密钥 | 同上 |
| `MINIO_SECRET_KEY` | `minioadmin` | 私有密钥 | 同上 |
| `MINIO_SECURE` | `False` | 是否启用 HTTPS | 同上 |
| `MINIO_BUCKET_NAME` | `yybucket` | 默认业务桶；大量接口在未显式传 `bucket` 时回退到此值 | 高频使用 |
| `MINIO_REGION` | `None` | 桶区域 | 传给 `Minio()` |
| `MINIO_FILE_PREFIX` | `uploaded_files` | 混合文档业务的对象键根前缀 | `base_document_service`、`excel_service` |

`MINIO_ACCESS_KEY` / `MINIO_SECRET_KEY` 的代码默认值与仓库 `.env` 一致，`MINIO_SECURE=False`；`MINIO_ENDPOINT` 在 `.env` 中覆盖为 `39000` 端口。

### 5.2 Milvus

| 变量 | 代码默认值 | 说明 | 使用情况 |
| --- | --- | --- | --- |
| `MILVUS_URI` | `http://localhost:19530` | Milvus 连接地址 | `MyAsyncMilvusClient`、`/health` 回显 |
| `MILVUS_COLLECTION_NAMES` | `["region", "region_test"]` | 启动时自动初始化的业务集合列表 | `initialize_collections()`，支持 str 或 list |
| `MILVUS_PARTITION_NAMES` | 18 个 `region*` 名称（`region999`、`region531` … `region635`） | 启动时为每个集合确保存在的分区列表 | `initialize_collections()` 经 `getattr` 读取 |
| `MILVUS_DEFAULT_COLLECTION` | `region_test` | 未显式指定集合时的默认集合 | 向量服务、文档删除/上传等 |
| `MILVUS_VECTOR_DIMENSION` | `1024` | 向量维度；同时用于 Schema、零向量占位与维度校验 | 高频使用 |
| `MILVUS_SEARCH_PARAM` | `{"metric_type": "COSINE", "params": {"ef": 64}}` | 搜索参数（预留） | **未被引用**，搜索时硬编码 `{"metric_type": "COSINE", "params": {"nprobe": 10}}` |

`MILVUS_PARTITION_NAMES` 的完整取值（`app/config.py`）：`region999`、`region531`、`region532`、`region533`、`region534`、`region535`、`region536`、`region537`、`region538`、`region539`、`region530`、`region543`、`region546`、`region631`、`region632`、`region633`、`region634`、`region635`。

与单机编排的对应：`MILVUS_URI` 默认 `http://localhost:19530` 正好对应编排的 `19530:19530` 映射；服务端镜像为 `milvusdb/milvus:v2.6.28`（`standalone` 模式），使用 `AsyncMilvusClient` 连接即可（详见 4.6）。

### 5.3 Embedding API

| 变量 | 代码默认值 | 说明 | 使用情况 |
| --- | --- | --- | --- |
| `EMBEDDING_API_URL` | 代码内置一个内网示例地址 `/v1/embeddings` | POST 目标；`.env` 已覆盖为实际服务地址 | 请求、`/health`、根路径回显 |
| `EMBEDDING_API_KEY` | `None` | 非空时添加 `Authorization: Bearer <key>` | `_get_headers()` |
| `EMBEDDING_API_TIMEOUT` | `120`（`.env` 覆盖为 30） | `aiohttp.ClientTimeout(total=...)` | 客户端 |
| `EMBEDDING_API_BATCH_SIZE` | `10` | 批量向量化时每批文本数 | `get_embeddings_batch()` |
| `EMBEDDING_MODEL` | `text-embedding-ada-002`（`.env` 覆盖为 `bge-m3`） | 请求体 `model` 字段 | 客户端 |
| `EMBEDDING_MAX_RETRIES` | `3` | `backoff.on_exception` 的 `max_tries`（`max_time=30`） | 客户端 |
| `EMBEDDING_RETRY_DELAY` | `1` | 重试延迟（预留） | **未被引用** |

`EMBEDDING_API_URL` 指向的外部向量化服务与 `EMBEDDING_API_KEY` 属外部依赖：获取渠道由 `<Embedding 服务提供方>` 给出，责任人由 `<部署责任人>` 指定，仓库未提供其取值或部署实现。`EMBEDDING_API_URL` 不可达或鉴权失败时，`AsyncEmbeddingAPI._make_request` 抛出后由 `get_embedding` 向上抛出，`/health` 中 `embedding_api` 为 `unhealthy`、整体为 `degraded`，Excel 导入后台任务标记 `failed`；`.env` 中 `EMBEDDING_API_KEY` 为空时 `_get_headers()` 不添加 `Authorization` 头。

### 5.4 应用、上传、搜索与线程池

| 变量 | 代码默认值 | 说明 | 使用情况 |
| --- | --- | --- | --- |
| `APP_TITLE` | `FastAPI MinIO Milvus Service` | FastAPI 标题 | `main.py` |
| `APP_VERSION` | `1.0.0` | 版本号 | `main.py`、User-Agent |
| `API_PREFIX` | `/api/v1` | 业务路由总前缀 | `main.py` |
| `MAX_UPLOAD_SIZE` | `50 * 1024 * 1024`（50MB） | `FileService` 中单文件大小上限 | `file_service.py` |
| `ALLOWED_EXTENSIONS` | `["xlsx", "csv"]` | 允许的扩展名（预留） | **未被引用**；实际校验由 `validate_excel_file()` 完成（`.xlsx` / `.xls`） |
| `MAX_ROWS_PER_FILE` | `10000` | 单文件最大行数（预留） | **未被引用** |
| `MAX_CONCURRENT_REQUESTS` | `10` | Embedding 请求信号量与 `limit_per_host`；`.env` 也设为 10 | `embeddings_api.py` |
| `SEARCH_TOP_K` | `5` | 默认返回数量（预留） | **未被引用**；`semantic_search` 路由默认 `top_k=10` |
| `SEARCH_SCORE_THRESHOLD` | `0.5` | 相似度阈值（预留） | **未被引用**；路由默认 `score_threshold=0.0` |
| `MAX_WORKERS` | `20` | 线程池大小（预留） | **未被引用** |
| `THREAD_POOL_EXECUTOR_WORKERS` | `10` | `AsyncMinioClient` 的 `ThreadPoolExecutor` 大小 | `minio_client.py` |
| `MILVUS_TIMEOUT` | `30` | Milvus 超时（预留） | **未被引用** |

---

## 6. 存储与数据模型

### 6.1 Milvus 业务集合 Schema

由 `DocumentSchemaManager.get_schema(vector_dim)` 定义（`enable_dynamic_field=True`）：

| 字段 | 类型 | 约束 | 含义 |
| --- | --- | --- | --- |
| `id` | `INT64` | 主键，`auto_id=False` | 向量记录 ID，写入时转成 `int`（18 位数字串） |
| `file_id` | `VARCHAR(255)` | — | 业务文件 ID（Excel 导入时为上传任务 ID；单条 QA 为 `single_*`） |
| `file_path` | `VARCHAR(500)` | — | MinIO 对象路径；单条 QA 固定为 `"no file"` |
| `text` | `VARCHAR(65535)` | — | 问题文本（向量化的对象） |
| `embedding` | `FLOAT_VECTOR(dim)` | `dim = MILVUS_VECTOR_DIMENSION` | 由 Embedding API 生成 |
| `metadata` | `JSON` | — | 答案、标签、描述、Excel 原始列等 |
| `created_at` | `INT64` | — | 毫秒级时间戳 `int(datetime.now().timestamp() * 1000)` |

**索引**：`get_index_params()` 在 `embedding` 上建 `HNSW` 索引，`metric_type=COSINE`，参数 `{"M": 16, "efConstruction": 200}`。

`POST /api/v1/milvus_op/collections/` 允许完全自定义 Schema：`FieldDefinition(name, dtype, is_primary, auto_id, description, dim, max_length)` 与 `IndexDefinition(field_name, index_type="HNSW", metric_type="COSINE", params)`；`dtype` 需为 `DataType` 中的名称（如 `INT64`、`VARCHAR`、`FLOAT_VECTOR`），向量字段必须带 `dim`，VARCHAR 缺省 `max_length=65535`。

### 6.2 分区命名规则

- 由 `region_num` 生成分区名 `f"region{region_num}"`（例如 `999` → `region999`）。
- 未传 `region_num` / `partition_name` 时，写入默认分区。
- 写入前用 `has_partition` 检查，不存在则 `create_partition`；启动初始化按 `MILVUS_PARTITION_NAMES` 批量补齐。
- `semantic_search` 的 `region_nums: List[str]` 会转换为 `partition_names` 限定搜索范围；`query_by_ids`、`delete_qa_by_ids`、`upsert_qa`、`get_qa_by_ids` 也可用 `region_num` 指定分区。

### 6.3 MinIO 对象命名

混合文档业务的路径结构固定为：

```
{MINIO_FILE_PREFIX}/{file_id}/{filename}
```

例如 `uploaded_files/20260529092730_9d5e94b4/knowledge.xlsx`。`BaseDocumentService` 依据此结构从对象键中反解 `file_id`，并按前缀 `.../{file_id}` 批量删除对象；`search_files_in_minio` 只在该前缀下列举并做文件名模糊匹配。

**ID 规则**：

- `file_id`（`app/utils/excel_utils.py::generate_file_id`）：`YYYYMMDDHHMMSS` + UUID 前 8 位，如 `20260529092730_9d5e94b4`。
- 向量主键 ID（`generate_18_digit_id`，在 `vector_service.py` 与 `excel_service.py` 中各定义一份）：14 位时间戳 + 从 UUID 提取的 4 位数字（不足用随机数补齐），共 18 位纯数字，写入时 `int()` 转换。
- 单条 QA 的 `file_id`：`single_{YYYYMMDDHHMMSS}_{uuid前8位}`。

### 6.4 metadata 内容

- **Excel 导入**：先写入 `description`、`tags`、`source_type="excel"`、`excel_columns=list(df.columns)`，再把该行其余列合并进去；其中 `*答案` 列映射为 `metadata["content"]`，其他列以原列名作为键、值转字符串。
- **单条 QA**：`metadata` 请求字段是「JSON 对象字符串」（`InsertQaRequest` / `UpdateQaRequest` 用 `field_validator` 校验），解析后强制写入 `meta_dict["content"] = answer`。
- **语义搜索结果**：`content` 字段取 `hit.get('metadata', {}).get('content', '')`。

### 6.5 Excel 列映射

`ExcelUploadService.upload_and_process_excel()` 用 `pd.read_excel(io.BytesIO(file_content))` 解析：

1. `dropna(how='all')` 去掉全空行，`fillna("")` 填空值；
2. 必须存在 `*标准问题` 列，否则跳过该行；该列去空白后作为 `text`（向量化输入）；
3. 其余列写入 `metadata`（`*答案` → `content`）；
4. 空行、空文本行跳过；`rows_processed` 为有效行数。

仓库内 `my_test_unit/hybrid_test/knowledge.xlsx` 是 8 行 × 7 列的真实知识样例，列为：

```
*分类 | *标准问题 | 相似问题 | *答案 | 查询sql/接口 | 问题判断方法 | 通用知识
```

`my_test_unit/minio_test/files_test/test00.xlsx`（及 `upload/test01~03.xlsx`）列为 `*标准问题 | 相似问题 | *答案 | 附加1 | 附加2`，用于纯文件接口测试。

---

## 7. API 参考

**通用约定**：除 `/`、`/health`、`/docs`、`/redoc` 外，所有业务接口前缀为 `/api/v1`；Swagger 标签分为 `minio Domain`、`milvus Domain`、`hybrid Domain` 及各自子标签。文件上传使用 `multipart/form-data`，其余请求体为 JSON。响应模型由 Pydantic 定义，FastAPI 自动在 `/docs` 中生成完整 Schema。

### 7.1 根路径与健康检查

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/` | 返回服务名、版本、描述、`embedding_api`、`milvus_client` 与 `endpoints` 提示 |
| `GET` | `/health` | 聚合 MinIO / Milvus / Embedding API 健康检查，见 4.5 |

> 注意：`/` 返回的 `endpoints` 中列出的 `/milvus/stats`、`/api/v1/upload/excel`、`/api/v1/search/`、`/api/v1/files/` 与实际注册路由并不一致，**请以 `/docs` 和本文 7.2–7.6 为准**。

### 7.2 存储桶：`/api/v1/minio_op/buckets`

| 方法 | 路径 | 参数 | 响应 |
| --- | --- | --- | --- |
| `GET` | `/` | — | `List[BucketInfo]`：`name`、`creation_date` |
| `GET` | `/names` | — | `List[str]` 桶名 |
| `POST` | `/{bucket_name}` | Query `location`（可选） | `{"message", "created"}`；已存在返回 `created=False` |
| `DELETE` | `/{bucket_name}` | Query `force=false` | `{"message"}`；`force=true` 先清空对象再删桶 |
| `PUT` | `/{bucket_name}/ensure` | — | `{"bucket_name", "already_exists", "message"}` |
| `GET` | `/{bucket_name}/exists` | — | `{"bucket_name", "exists"}` |

`BucketService._is_valid_bucket_name()` 当前只校验长度 3–63（注释描述 S3 完整规则但未实现字符校验）。

### 7.3 文件：`/api/v1/minio_op/files`

| 方法 | 路径 | 关键参数 | 响应 |
| --- | --- | --- | --- |
| `GET` | `/` | Query `prefix=""`、`recursive=true`、`bucket` | `List[FileInfo]`：`name`、`size`、`last_modified`、`etag`、`is_dir`、`content_type`、`metadata` |
| `POST` | `/upload` | Multipart `file`；Query `filename`（可自定义对象名）、`bucket` | `UploadResult`：`filename`、`bucket`、`etag`、`version_id`、`content_type`、`size` |
| `POST` | `/upload-multiple` | Multipart `files`（列表）；Query `bucket` | `List[UploadResult]`，逐文件收集异常 |
| `POST` | `/download` | JSON `FileOperationRequest`：`filename`（完整对象键）、`bucket` | `StreamingResponse`，`Content-Disposition: attachment`，按 8192 字节分块 |
| `POST` | `/info` | 同上 | `FileInfo` |
| `POST` | `/delete` | 同上 | `{"message": "File '...' deleted successfully"}` |
| `POST` | `/presigned-url` | `PresignedURLRequest`：`filename`、`bucket`、`expires=3600` | `PresignedURL`：`filename`、`url`、`expires_in_seconds`、`bucket` |

`AsyncMinioClient` 在 `_run_in_thread` 中用线程池执行同步 SDK 调用；`download_file_stream` 返回异步生成器并在 `finally` 中关闭/释放连接；上传超过 `MAX_UPLOAD_SIZE` 由 `FileService` 抛出 `ValueError` → 400。

### 7.4 集合与分区：`/api/v1/milvus_op/collections`

| 方法 | 路径 | 关键参数 | 响应 |
| --- | --- | --- | --- |
| `GET` | `/` | — | `List[str]` 集合名 |
| `POST` | `/` | `CollectionCreateRequest`：`name`、`description`、`fields`、`indexes`、`enable_dynamic_field=true` | 201 + `MessageResponse`：`message`、`schema_fields`、`indexes_created` |
| `DELETE` | `/{collection_name}` | Query `partition_name`（省略则删整个集合）、`force=false` | `MessageResponse` |
| `GET` | `/{collection_name}/stats` | Query `partition_name` | `Dict`：含 `exists`、`type`、`description`（集合）、`statistics`、`partition_name` |
| `GET` | `/{collection_name}/partitions` | — | `List[str]` |
| `POST` | `/{collection_name}/query` | `QueryRequest`：`partition_name`、`page>=1`、`page_size=100 (1~1000)`、`output_fields`、`expr` | `QueryResponse`：`data`、`page`、`page_size`、`has_next`、`total_count`、`partition` |

分页查询的实现细节：`query_collection_paginated()` 内部通过 `asyncio.to_thread` 使用**同步** `pymilvus.Collection` + `connections.connect(alias="default", uri=MILVUS_URI)` 执行 `query(expr, limit, offset)`，并尝试用 `get_collection_or_partition_stats` 的 `row_count` 生成 `total_count`；`has_next` 由「本页是否满 `page_size`」推断。

错误码：已存在 → 409；参数/校验错误 → 400；含 `not found` 的 `ValueError` → 404；其余 → 500。

### 7.5 向量与 QA：`/api/v1/milvus_op/vectors`

| 方法 | 路径 | 请求体 | 响应 |
| --- | --- | --- | --- |
| `POST` | `/insert_qa` | `InsertQaRequest`：`query`(必填)、`answer`(必填)、`id`、`region_num`、`collection_name`、`metadata`(JSON 对象字符串) | `{"status","message","ids","count"}` |
| `POST` | `/delete_qa` | `DeleteRequest`：`ids`(至少 1)、`collection_name`、`region_num` | `{"status":"success","message","data"}`，`data` 含 `deleted_count`、`ids`、`message` |
| `POST` | `/query_by_ids` | `QueryByIdsRequest`：`ids`(至少 1)、`collection_name`、`region_num` | `{"status","message","data","count"}` |
| `POST` | `/update_qa` | `UpdateQaRequest`：`id`(必填)、`query`、`answer`、`region_num`、`collection_name`、`metadata` | `{"status":"success","message","data"}`；`data` 可能为 `{"status":"skipped","reason":"ID not found","id":...}` |
| `POST` | `/semantic_search` | `SearchRequest`：`query`、`top_k=10 (1~100)`、`score_threshold=0.0 (0~1)`、`region_nums`、`collection_name` | `SearchResponseData` |

`SearchResponseData`：

```json
{
  "query": "用户输入的查询文本",
  "results": [
    {
      "id": "123456789012345678",
      "file_id": "20260529092730_9d5e94b4",
      "file_path": "uploaded_files/20260529092730_9d5e94b4/knowledge.xlsx",
      "text": "标准问题文本",
      "content": "答案内容（metadata.content）",
      "metadata": {},
      "similarity_score": 0.8765,
      "distance": 0.8765,
      "source": "region_test/region999"
    }
  ],
  "total": 1,
  "search_time_ms": 12.34
}
```

搜索流程：查询文本 → `AsyncEmbeddingAPI.get_embedding` → `MyAsyncMilvusClient.search(collection_name, data=[vector], filter="", limit=top_k, output_fields=[...], partition_names=[...], search_params={"metric_type":"COSINE","params":{"nprobe":10}})` → 应用层用 `distance` 作为 `similarity_score` 并按 `score_threshold` 过滤 → 记录服务端耗时。

### 7.6 混合文档操作：`/api/v1/hybrid_op/document_op`

这是「MinIO + Milvus + Embedding」三者联动的业务入口。

| 方法 | 路径 | 关键参数 | 响应 |
| --- | --- | --- | --- |
| `POST` | `/document_upload` | Multipart `file`；Form `description`、`tags`(逗号分隔)、`region_num`、`collection_name`、`partition_name`、`bucket_name` | 202 + `UploadResponse`：`file_id`、`filename`、`status`、`message`、`created_at` |
| `GET` | `/status/{file_id}` | 路径 `file_id` | `TaskStatusResponse`：`file_id`、`status`、`progress`、`message`、`result`、`error` |
| `GET` | `/tasks` | Query `limit=20`、`skip=0` | `{"total","limit","skip","tasks":[...]}`，按 `created_at` 倒序 |
| `GET` | `/documents_search` | Query `filename_query`；`bucket_name`（声明为 `Form`） | `FileListResponse`：`query`、`count`、`files[]`（`file_id`、`filename`、`object_name`、`size`、`last_modified`） |
| `DELETE` | `/{file_id}` | Query `collection_name`、`bucket_name` | `DeleteResponse`：`success`、`message`、`file_id`、`deleted_from_minio`、`deleted_from_milvus` |

**上传任务状态机**（`UploadStatusEnum`）：`pending` → `processing`（`progress=30`，消息 `Parsing Excel and generating embeddings...`）→ `completed`（`progress=100`）或 `failed`（`progress=0`）。`result` 包含 `minio_path`、`rows_processed`、`vectors_created`；`error` 携带失败原因。任务信息保存在模块级内存字典 `upload_tasks: Dict[str, Any]`。

**`upload_and_process_excel()` 六步**：

1. 确定集合（缺省 `MILVUS_DEFAULT_COLLECTION`）；
2. 上传原始文件到 `{MINIO_FILE_PREFIX}/{file_id}/{filename}`，Content-Type 固定为 `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`；
3. Pandas 解析，按 6.5 规则构造 `rows_data`；
4. `AsyncEmbeddingAPI.get_embeddings_batch()` 分批并发生成向量；
5. 检查集合存在性，按 `partition_name` 或 `region_num` 确保分区存在；
6. 组装 `milvus_data_entries` 批量 `insert`，返回 `rows_processed` / `vectors_created`。

任何步骤抛出未捕获异常时，会尝试删除已上传的 MinIO 原始文件做清理，并返回 `{"success": false, "error", "message"}`（后台任务据此标记 `failed`）。

**`delete_file_and_vectors()`**：按 `.../{file_id}` 前缀逐个删除 MinIO 对象（全部成功或本就无对象时 `minio_deleted=True`），再在目标集合存在时以表达式 `file_id == "{file_id}"` 删除 Milvus 向量（无匹配也视为成功）；返回 `{"minio_deleted", "milvus_deleted"}`，两个都为 `False` 时路由返回 500。

---

## 8. 典型工作流与调用示例

以下示例使用 `http://localhost:33333`（测试脚本中的默认地址）。

### 8.1 Excel 知识库导入 → 轮询状态 → 检索

```bash
# 1) 上传（multipart + Form）
curl -X POST "http://localhost:33333/api/v1/hybrid_op/document_op/document_upload" \
  -F "file=@my_test_unit/hybrid_test/knowledge.xlsx;type=application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" \
  -F "description=知识库导入" \
  -F "tags=test,automation,excel" \
  -F "collection_name=region_test" \
  -F "partition_name=region999" \
  -F "bucket_name=yybucket"
# => 202 {"file_id": "...", "status": "pending", ...}

# 2) 轮询任务状态
curl "http://localhost:33333/api/v1/hybrid_op/document_op/status/<file_id>"
# completed 时 result = {"minio_path": "...", "rows_processed": 8, "vectors_created": 8}

# 3) 按文件名模糊检索 MinIO 中的归档文件
curl "http://localhost:33333/api/v1/hybrid_op/document_op/documents_search?filename_query=knowledge"

# 4) 语义检索
curl -X POST "http://localhost:33333/api/v1/milvus_op/vectors/semantic_search" \
  -H "Content-Type: application/json" \
  -d '{"query": "超长期未竣工宽带无法撤单", "top_k": 5, "score_threshold": 0.01, "region_nums": ["999"], "collection_name": "region_test"}'
```

### 8.2 单条 QA 维护

```bash
curl -X POST "http://localhost:33333/api/v1/milvus_op/vectors/insert_qa" \
  -H "Content-Type: application/json" \
  -d '{"query":"如何重置密码？","answer":"前往设置页面点击忘记密码。","region_num":"999","collection_name":"region_test","metadata":"{\"source\":\"manual\"}"}'

curl -X POST "http://localhost:33333/api/v1/milvus_op/vectors/query_by_ids" \
  -H "Content-Type: application/json" -d '{"ids":["<id>"],"collection_name":"region_test"}'

curl -X POST "http://localhost:33333/api/v1/milvus_op/vectors/update_qa" \
  -H "Content-Type: application/json" \
  -d '{"id":"<id>","query":"新问法","answer":"新答案","collection_name":"region_test"}'

curl -X POST "http://localhost:33333/api/v1/milvus_op/vectors/delete_qa" \
  -H "Content-Type: application/json" -d '{"ids":["<id>"],"collection_name":"region_test"}'
```

### 8.3 自定义集合与文件管理

```bash
# 动态建集合（自定义 Schema + HNSW 索引）
curl -X POST "http://localhost:33333/api/v1/milvus_op/collections/" \
  -H "Content-Type: application/json" \
  -d '{"name":"yyknowledge","description":"demo","enable_dynamic_field":false,
       "fields":[{"name":"id","dtype":"INT64","is_primary":true,"auto_id":true},
                 {"name":"doc_title","dtype":"VARCHAR","max_length":200},
                 {"name":"content_vector","dtype":"FLOAT_VECTOR","dim":1024}],
       "indexes":[{"field_name":"content_vector","index_type":"HNSW","metric_type":"COSINE",
                   "params":{"M":16,"efConstruction":200}}]}'

# 分页查询集合数据
curl -X POST "http://localhost:33333/api/v1/milvus_op/collections/region_test/query" \
  -H "Content-Type: application/json" \
  -d '{"page":1,"page_size":100,"output_fields":["id","text","metadata"],"expr":""}'

# 纯文件接口
curl -X POST "http://localhost:33333/api/v1/minio_op/files/upload?bucket=yybucket&filename=test00.xlsx" \
  -F "file=@my_test_unit/minio_test/files_test/test00.xlsx"

curl -X POST "http://localhost:33333/api/v1/minio_op/files/presigned-url" \
  -H "Content-Type: application/json" -d '{"filename":"test00.xlsx","bucket":"yybucket","expires":3600}'
```

### 8.4 联动删除

```bash
curl -X DELETE \
  "http://localhost:33333/api/v1/hybrid_op/document_op/<file_id>?collection_name=region_test&bucket_name=yybucket"
```

---

## 9. 测试脚本

`my_test_unit/` 下是**可直接运行的 requests 脚本**，不是 pytest 用例：每个脚本有 `if __name__ == "__main__": main()`、命令行参数与中文控制台输出，统一使用 `BASE_URL = "http://localhost:33333"`。共 27 个 Python 测试脚本 + 5 个 `.xlsx` 样例文件。

| 分组 | 脚本 | 覆盖内容 |
| --- | --- | --- |
| `hybrid_test/` | `excel_upload_test.py`、`documents_search_test.py`、`document_delete_test.py` | 上传并轮询任务状态、文件名搜索、按 file_id 联动删除；`knowledge.xlsx` 为知识样例 |
| `milvus_test/collections_test/` | `collection_create_test.py`、`collection_data_query_test.py`、`collection_delete_test.py`、`collection_status_test.py`、`collections_list_test.py`、`partitions_list_test.py` | 动态 Schema 建集合、分页查询、删除、统计、列举集合/分区 |
| `milvus_test/vectors_test/` | `vector_insert_test.py`、`vector_search_test.py`、`vector_query_test.py`、`vector_update_test.py`、`vector_delete_test.py` | QA 插入/搜索/查询/更新/删除全链路 |
| `minio_test/buckets_test/` | `bucket_create_test.py`、`bucket_delete_test.py`、`bucket_ensure_test.py`、`bucket_exists_test.py`、`buckets_list_test.py`、`buckets_names_list_test.py` | 桶增删改查 |
| `minio_test/files_test/` | `file_upload_test.py`、`file_upload_multiple_test.py`、`file_download_test.py`、`file_info_get_test.py`、`file_delete_test.py`、`file_presigned_url_test.py`、`files_list_test.py` | 文件全链路；`test00.xlsx` 与 `upload/test01~03.xlsx` 为样例 |

示例（在对应目录下运行，脚本默认读取同目录样例文件）：

```bash
cd my_test_unit/hybrid_test
python excel_upload_test.py knowledge.xlsx "自动化测试上传文件" "test,automation,excel" region_test region999 yybucket

cd ../milvus_test/vectors_test
python vector_search_test.py "查询文本" 5 0.01 999 region_test
```

删除类脚本（`document_delete_test.py`、`bucket_delete_test.py` 等）会操作真实数据，部分带交互确认，请在测试环境执行。

---

## 10. 注意事项与已知限制

以下内容均基于当前源码的实际状态，部署与二次开发前建议逐项确认：

1. **缺少工程化配套**：仓库无依赖清单、无 README/LICENSE（本文件为新增）、无 Dockerfile、无 CI、无自动化测试用例框架；安装依赖需按 4.2 手动推断。
2. **`.env` 随仓库提交且含明文凭据**：包含 MinIO 的 `minioadmin` 级账号口令与内网服务地址；`config.py` 中也内置了内网示例 Embedding 地址。生产环境应改用环境变量/密钥管理，并避免把真实凭据入库。`.idea/deployment.xml` 还记录了远程部署映射信息。
3. **上传任务状态是进程内内存**：`upload_tasks` 为模块级字典（源码注释也写明「生产环境最好替换为 Redis」），服务重启后任务状态丢失，多 worker / 多实例部署时状态不共享。
4. **根路径的 `endpoints` 提示过期**：`/` 返回的 `/milvus/stats`、`/api/v1/upload/excel`、`/api/v1/search/`、`/api/v1/files/` 均未注册，实际路径见第 7 节。
5. **CORS 全开**：`allow_origins=["*"]` 与 `allow_credentials=True` 同时使用，源码注释已提示生产环境应限制来源。
6. **启动自检失败不阻断服务**：`lifespan` 中三路健康检查、桶初始化、集合初始化整体被 `try/except` 包裹，异常只记录 warning，服务仍会对外提供接口；应通过 `/health` 主动确认依赖状态。
7. **配置项存在「预留未用」**：`ALLOWED_EXTENSIONS`、`MAX_ROWS_PER_FILE`、`SEARCH_TOP_K`、`SEARCH_SCORE_THRESHOLD`、`MAX_WORKERS`、`MILVUS_TIMEOUT`、`MILVUS_SEARCH_PARAM`、`EMBEDDING_RETRY_DELAY` 在业务代码中未被引用；实际行为由 `validate_excel_file()`、路由默认值和硬编码搜索参数决定。
8. **扩展名与解析引擎**：`validate_excel_file()` 允许 `.xlsx` / `.xls`，但 `pd.read_excel` 依赖对应引擎，且上传时 Content-Type 固定写成 xlsx 类型；`ALLOWED_EXTENSIONS` 中的 `csv` 并未生效。
9. **GET 请求中的 Form 参数**：`GET /documents_search` 把 `bucket_name` 声明为 `Form(None)`，而 `documents_search_test.py` 用 `requests.get(..., params=...)` 传 query（脚本注释也提到此差异）；实际使用时建议以 `/docs` 展示的参数位置为准，或不传 `bucket_name` 走默认桶。
10. **`UploadResult` 无 `error` 字段**：`file_service.py` 在「文件过大」或批量上传异常时构造 `UploadResult(..., error=...)`，但该 Pydantic 模型未定义 `error`，默认配置下额外字段会被忽略，错误信息可能不会出现在响应体中。
11. **Embedding 容错策略**：批量向量化时单条失败会填入 `MILVUS_VECTOR_DIMENSION` 维零向量占位；维度与配置不一致时仅记录 warning，不中断流程；`get_embedding` 会 `strip()` 并把超过 8000 字符的文本截断。
12. **相似度语义**：`semantic_search` 直接把 COSINE 的 `distance` 当作 `similarity_score` 并用 `score_threshold` 过滤，且 `search_params` 使用 `{"metric_type":"COSINE","params":{"nprobe":10}}`（与 HNSW 索引及 `MILVUS_SEARCH_PARAM` 的 `ef` 不一致），调参前需结合 Milvus 版本确认。
13. **混合客户端模型**：`AsyncMinioClient` 用 `asyncio.get_event_loop()` + `ThreadPoolExecutor` 包装同步 SDK；`query_collection_paginated` 又在线程里使用同步 `Collection` 与 `connections.connect`；`AsyncEmbeddingAPI` 使用 `aiohttp` + 信号量 + `backoff` 重试。三类并发模型并存，压测时需分别关注线程池大小、连接数与 `MAX_CONCURRENT_REQUESTS`。
14. **删除语义偏宽松**：`delete_file_and_vectors` 在「MinIO 无匹配对象」「Milvus 无匹配向量」「集合不存在」等情况下也会把对应布尔值置为 `True`，路由随即返回 `success=True`；调用方应结合 `deleted_from_minio` / `deleted_from_milvus` 与日志判断实际清理情况。
15. **`MINIO_ENDPOINT` 端口**：仓库 `.env` 中 `MINIO_ENDPOINT` 使用 `39000` 端口，`MILVUS_URI` 使用 `19530` 端口，`MINIO_SECURE=false`；凭据为代码默认值（见第 2 条）。仓库中不含 Embedding 服务的实现，三路 `/health` 中这一路需由外部服务提供。详见 4.3 / 4.6.2 / 4.6.5。
16. **单机编排的能力边界**：`standalone` + 单实例 etcd/MinIO + `MQ_TYPE=woodpecker` 面向本地开发与功能验证，不提供高可用；`version: '3.5'` 为旧式 Compose 声明，现代 `docker compose` 会忽略它。compose 的容器级 healthcheck 与 App 的 `/health` 是两层检查，且 `lifespan` 自检失败不阻断启动（第 6 条），需在编排健康后再启动 App。

---

## 11. 文档说明

- 本文件有两类依据：① 仓库 `master` 分支源码归档包（解压后共 71 个文件）中的实际代码、`.env`、`.idea` 配置与测试脚本，用于描述**项目实现**；② 用户随附的 `docker-compose.yml`（单机 Milvus 部署编排），用于描述**基础设施部署环境**，集中整理在 4.6 节并交叉标注到 1.2、4.1、4.3、5.1、5.2 与第 10 节。该编排文件**不属于源码包体**。
- 仓库 `.env` 中 `MINIO_ENDPOINT` 的端口为 `39000`；相关配置标注在 4.3、4.6.2、5.1 与第 10 节第 15 条。
- 第 1.2 节的依赖列表、第 4 节的启动命令、4.6 节的部署/验证命令与第 8 节的调用示例属于基于上述材料的**使用建议**；仓库本身未提供依赖清单、Dockerfile 或部署脚本。
- 接口字段以 `/docs` 自动生成的 Pydantic Schema 为最终参考；若代码或编排变更，请以对应文件为准同步更新本文档。
