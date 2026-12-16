# xiaoxin_rag

基于 FastAPI 的 RAG 知识库后端：**MinIO 存原始文件、Milvus 存向量、外部 Embedding API 负责文本向量化**。以 Excel 知识表批量导入为核心入口，同时提供 QA 对维护、语义检索、集合/分区/存储桶管理等 HTTP 接口。

## 架构

```
app/main.py          应用工厂：lifespan、CORS、异常处理器、路由挂载
app/dependencies.py  依赖注入：从 app.state 取客户端，构造服务
app/api/             HTTP 路由层（router.py 集中定义全部挂载关系）
app/services/        业务编排层（扁平、按域分文件；tasks.py 管上传任务状态）
app/core/            第三方 SDK 适配层（MinIO / Milvus / Embedding / 分页 / 按 ID 取数策略）
app/schemas/         全部 Pydantic 请求与响应模型
app/utils/           无状态工具（ID 生成、Excel 解析与校验、惰性分块）
app/config.py        Settings，只读全局配置
app/errors.py        领域异常 + 全局异常映射
app/constants.py     全局常量
```

依赖方向单向向下：`api → services → core`，模型定义在 `schemas`，无反向引用。三个外部客户端与按 ID 取数策略在 `lifespan` 中**各创建一次**并挂到 `app.state`，关闭时统一释放；服务层通过构造函数接收依赖，不存在手写单例或隐式全局状态。`app/core/query_backends.py` 把 `MILVUS_QUERY_BACKEND` 的两套兼容实现收拢成策略对象，`VectorService` 只依赖 `IdQueryBackend` 协议。

路由总前缀 `settings.API_PREFIX`（默认 `/api/v1`），完整挂载关系见 `app/api/router.py`；`/health` 与 `/` 挂在应用根上。

业务集合由 `DocumentSchemaManager.get_schema()` 定义，字段依次为 `id`(INT64，主键，`auto_id=False`)、`file_id`(VARCHAR 255)、`file_path`(VARCHAR 500)、`text`(VARCHAR 65535)、`embedding`(FLOAT_VECTOR，`dim=MILVUS_VECTOR_DIMENSION`)、`metadata`(JSON)、`created_at`(INT64)，`enable_dynamic_field=True`；索引为 `embedding` 上的 HNSW/COSINE（`M=16, efConstruction=200`）。Excel 导入以「*标准问题」列为 `text` 与向量化输入，其余列进 `metadata`，「*答案」列改名为 `content`；文件名后缀只允许 `.xlsx` / `.xls`。

标识符与数据契约精度（`app/utils/ids.py`、`app/constants.py`）：`generate_file_id()` 为 `%Y%m%d%H%M%S` 时间戳 + UUID 前八位（如 `20261214103000_a1b2c3d4`），`generate_vector_id()` 为 18 位纯数字（14 位时间戳 + 4 位 UUID 数字，不足随机补齐），`generate_single_file_id()` 带 `single_` 前缀；`QA_FILE_PATH="no file"` 是 QA 插入时 `file_path` 的固定值，Excel 导入时 `file_path` 为 `{MINIO_FILE_PREFIX}/{file_id}/{filename}`。`created_at` 由 `app/utils/ids.py` 的 `current_timestamp_ms()` 生成（`int(datetime.now().timestamp() * 1000)`，毫秒时间戳）。

## 目录

```
xiaoxin_rag/
├── app/                     应用源码（见上）
│   ├── core/query_backends.py   DirectQueryBackend / SearchHydrateBackend / 工厂
│   └── utils/chunks.py      iter_chunks 惰性分块
├── tools/
│   ├── smoke_test.py        接口冒烟测试 CLI
│   ├── verify_query_backend.py  查询后端真机验证
│   └── samples/             5 个 .xlsx 样例
├── .env                     当前环境配置（含明文凭据，勿提交）
├── .env.example             脱敏配置样例
├── .gitignore
├── requirements.txt
├── requirements-dev.txt
└── README.md
```

## 快速开始

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
# 按需修改 .env；首次部署可参考 .env.example
python -m app.main                 # 端口 33333
# 或： uvicorn app.main:app --host 0.0.0.0 --port 33333
```

容器编排入口：`run.sh` 默认 `all`/`serve`，用 `python3 -m uvicorn app.main:app --host 0.0.0.0 --port <PORT>` 后台启动；`PORT_VALUE` 优先级为命令行 `XIAOXIN_PORT`/`PORT` > 项目 `.env` 中的 `XIAOXIN_PORT` > 默认 33333，同一值用于 `-p` 映射与 `uvicorn --port`。`smoke`/`verify`/`shell` 为一次性模式，公共段一律带 `--user`、`--security-opt`、`-v "${PROJECT_ROOT}:/app"`、`-w /app`、`-e TZ`、`-e XIAOXIN_PORT`；端口映射 `-p` 仅 `all`/`serve` 等长驻模式带（一次性模式 `PORTS` 为空）。`Dockerfile` 的 `CMD` 与 `HEALTHCHECK` 固定 33333，换端口用 `XIAOXIN_PORT` 与 `HEALTH_CMD` 覆盖。

工程基线：`Dockerfile` 基于 `python:3.12-slim`；运行时依赖见 `requirements.txt`（`fastapi`、`uvicorn`、`pydantic`、`pydantic-settings`、`python-multipart`、`pymilvus`、`minio`、`aiohttp`、`backoff`、`pandas`、`openpyxl`、`xlrd`），冒烟测试另需 `requirements-dev.txt` 的 `requests`。容器公共段默认 `-e TZ=Asia/Shanghai`，端口默认 33333，`API_PREFIX` 默认 `/api/v1`。

外部依赖：MinIO、Milvus（支持 `AsyncMilvusClient`）、一个 OpenAI 兼容 `/v1/embeddings` 服务（输出维度需与 `MILVUS_VECTOR_DIMENSION` 一致）。启动时会自动做三路健康检查、确保业务桶与业务集合/分区存在；自检失败只记 warning，不阻断启动，请用 `/health` 复核。

外部依赖的键名、获取渠道与缺失行为（属外部依赖）：MinIO（`MINIO_ENDPOINT`、`MINIO_ACCESS_KEY`、`MINIO_SECRET_KEY`）、Milvus（`MILVUS_URI`）、Embedding 服务（`EMBEDDING_API_URL`、`EMBEDDING_API_KEY`、`EMBEDDING_MODEL`）由部署方提供，部署取值不随仓库附带（`EMBEDDING_API_URL`、`EMBEDDING_MODEL` 等键在 `app/config.py` 另有代码默认值，不注入时按默认值运行）；获取渠道占位：`<内部密钥管理或 docker run -e / --env-file 环境注入>`，责任人占位：`<部署方/运维>`，键名占位见 `.env.example`（`<minio-host>:39000`、`<access-key>` 等）。缺失行为：不设置时回落到 `app/config.py` 默认值，`lifespan` 三路健康检查失败只记 warning、不阻断启动，`/health` 返回 `degraded` 或 503，外部依赖不可达时业务接口返回 500。

```bash
curl http://localhost:33333/
curl http://localhost:33333/health
# 文档： http://localhost:33333/docs
```

## 配置

`pydantic-settings` 读取顺序：环境变量 > 项目根 `.env` > `app/config.py` 默认值，大小写敏感。完整字段见 `app/config.py`；常用项：

| 分组 | 变量 |
| --- | --- |
| MinIO | `MINIO_ENDPOINT`、`MINIO_ACCESS_KEY`、`MINIO_SECRET_KEY`、`MINIO_SECURE`、`MINIO_BUCKET_NAME`、`MINIO_FILE_PREFIX`、`MINIO_DOWNLOAD_CHUNK_SIZE`、`MINIO_UPLOAD_CONCURRENCY` |
| Milvus | `MILVUS_URI`、`MILVUS_DEFAULT_COLLECTION`、`MILVUS_VECTOR_DIMENSION`、`MILVUS_COLLECTION_NAMES`、`MILVUS_PARTITION_NAMES`、`MILVUS_SEARCH_EF`、`MILVUS_QUERY_BACKEND`、`MILVUS_HYDRATE_SEARCH_LIMIT` |
| Embedding | `EMBEDDING_API_URL`、`EMBEDDING_API_KEY`、`EMBEDDING_MODEL`、`EMBEDDING_API_TIMEOUT`、`EMBEDDING_API_BATCH_SIZE`、`EMBEDDING_MAX_RETRIES`、`EMBEDDING_RETRY_MAX_TIME`、`EMBEDDING_INSERT_CHUNK_SIZE` |
| 运行 | `MAX_UPLOAD_SIZE`、`MAX_CONCURRENT_REQUESTS`、`THREAD_POOL_EXECUTOR_WORKERS`、`TASK_STORE_MAX_SIZE`、`APP_TITLE`、`APP_VERSION`、`API_PREFIX` |

未设置且 `.env` 未覆盖时，`app/config.py` 的默认值生效：`APP_TITLE="FastAPI MinIO Milvus Service"`、`APP_VERSION="1.0.0"`、`API_PREFIX="/api/v1"`；`MINIO_ENDPOINT="localhost:9000"`、`MINIO_SECURE=False`、`MINIO_BUCKET_NAME="yybucket"`、`MINIO_REGION=None`、`MINIO_FILE_PREFIX="uploaded_files"`、`MINIO_DOWNLOAD_CHUNK_SIZE=262144`、`MINIO_UPLOAD_CONCURRENCY=10`；`MILVUS_URI="http://localhost:19530"`、`MILVUS_COLLECTION_NAMES=["region", "region_test"]`、`MILVUS_PARTITION_NAMES` 为 18 个分区名（`region999`、`region531`、`region532`、`region533`、`region534`、`region535`、`region536`、`region537`、`region538`、`region539`、`region530`、`region543`、`region546`、`region631`、`region632`、`region633`、`region634`、`region635`；见 `app/config.py`）、`MILVUS_DEFAULT_COLLECTION="region_test"`、`MILVUS_VECTOR_DIMENSION=1024`、`MILVUS_SEARCH_EF=64`、`MILVUS_QUERY_BACKEND="search_hydrate"`、`MILVUS_HYDRATE_SEARCH_LIMIT=999`；`EMBEDDING_API_TIMEOUT=120`、`EMBEDDING_API_BATCH_SIZE=10`、`EMBEDDING_MODEL="text-embedding-ada-002"`、`EMBEDDING_MAX_RETRIES=3`、`EMBEDDING_RETRY_MAX_TIME=120`、`EMBEDDING_INSERT_CHUNK_SIZE=200`；`MAX_UPLOAD_SIZE=52428800`、`MAX_CONCURRENT_REQUESTS=10`、`THREAD_POOL_EXECUTOR_WORKERS=10`、`TASK_STORE_MAX_SIZE=1000`。凭据类键 `MINIO_ACCESS_KEY`、`MINIO_SECRET_KEY`、`EMBEDDING_API_KEY` 的默认值与取值见 `app/config.py` 与部署方注入，不在本文给出明文。

`MILVUS_QUERY_BACKEND` 以 `Literal["search_hydrate", "direct_query"]` 约束取值，拼错会在启动期报错而不是静默回退。**部署侧的决定请写进 `.env` 或 `docker run -e`，不要改 `app/config.py` 的代码默认值**：后者只是没人注入时的兜底，直接改它会让"默认值"与实际部署耦合，别人按默认值推断线上行为就会出错。改完必须重启（`.env` 只在进程启动时读一次）。

> 仓库自带的 `.env` 含内网地址与开发用明文口令，部署前请替换并改用密钥管理，避免入库。

## 接口概览

所有业务接口以 `/api/v1` 开头，完整字段以 `/docs` 为准。

| 域 | 前缀 | 主要接口 |
| --- | --- | --- |
| 混合文档 | `/hybrid_op/document_op` | `POST /document_upload`（202 + 后台任务）、`GET /status/{file_id}`、`GET /tasks`、`GET /documents_search`、`DELETE /{file_id}` |
| Milvus 集合 | `/milvus_op/collections` | `GET /`、`POST /`、`DELETE /{name}`、`GET /{name}/stats`、`GET /{name}/partitions`、`POST /{name}/query` |
| Milvus 向量 | `/milvus_op/vectors` | `POST /insert_qa`、`/update_qa`、`/delete_qa`、`/query_by_ids`、`/semantic_search` |
| MinIO 桶 | `/minio_op/buckets` | `GET /`、`GET /names`、`POST /{name}`、`DELETE /{name}`、`PUT /{name}/ensure`、`GET /{name}/exists` |
| MinIO 文件 | `/minio_op/files` | `GET /`、`POST /upload`、`/upload-multiple`、`/download`、`/info`、`/delete`、`/presigned-url` |

典型流程：上传 Excel → 轮询 `/status/{file_id}` → `POST /api/v1/milvus_op/vectors/semantic_search` 检索。

`UploadResult` 含可选 `error` 字段：`/minio_op/files/upload` 与 `/upload-multiple` 使用 `response_model_exclude_unset=True`，**成功响应不含该字段**，仅失败项会额外带上 `error`；批量上传按请求顺序返回结果，并发上限为 `MINIO_UPLOAD_CONCURRENCY`。集合分页查询的 `include_total` 默认 `true`（额外一次统计往返），设为 `false` 时 `total_count` 为 `null`。错误响应统一为 `{"detail": ...}` 结构；`semantic_search` 的 `distance` 语义见「检索参数与得分语义」。

## 冒烟测试

```bash
pip install -r requirements-dev.txt
python tools/smoke_test.py --list
python tools/smoke_test.py excel-upload
python tools/smoke_test.py vector-search query="宽带无法撤单" top_k=5
python tools/smoke_test.py document-delete file_id=<任务ID>
```

参数以 `key=value` 覆盖默认值，`--base-url` 可切换服务地址；删除类场景需交互确认。

验收闭环：`tools/smoke_test.py` 以 `--base-url`（默认 `http://localhost:33333`）指向服务，`--list` 列出全部场景，场景名与请求见 `SCENARIOS`，`key=value` 覆盖 `DEFAULTS`，删除类场景会二次确认；`tools/verify_query_backend.py` 退出码 `0` = 当前验证模式通过、`2` = 未通过、`1` = 连接/前置条件失败无法下结论；只有 `--collection` 只读模式通过且报告 `switch_ready=true` 才代表 `direct_query` 可切换（见「查询后端真机验证与切换」）。服务就绪以 `/` 返回 200 判定（纯本地端点），`/health` 聚合 MinIO / Milvus / Embedding 状态，只作复核，不做存活判定。

## 检索参数与得分语义

业务集合索引为 **HNSW + COSINE**（`M=16, efConstruction=200`），查询参数是 `ef` 而非 `nprobe`（后者属于 IVF 族索引，传入会被忽略或触发参数错误）。`app/constants.py` 的 `build_search_params(limit)` 返回 `{"metric_type":"COSINE","params":{"ef": ...}}`，取 `max(MILVUS_SEARCH_EF, limit)` 并夹到上限 `32768`，由 `MILVUS_SEARCH_EF`（默认 64）调节；`semantic_search` 按 `top_k` 构造，`SearchHydrateBackend` 的回填分支按 `MILVUS_HYDRATE_SEARCH_LIMIT`（默认 999）构造，始终保证 `ef >= limit`。调大 `ef` 可提升召回，但延迟大致线性上升，建议压测后再改。

- `similarity_score`：Milvus COSINE 返回的归一化余弦相似度，`[-1,1]`，**越大越相似**。
- `distance`：`round(1 - similarity_score, 4)`，余弦距离 `[0,2]`，**越小越近**；与 `similarity_score` 互补且两者之和为 1。结果按相似度降序，因此天然也是距离升序。
- `score_threshold`：相似度下限 `[0,1]`，低于该值的结果被过滤；负相似度结果默认仍被过滤，实际返回的 `distance` 一般在 `[0,1]`。

## 查询后端真机验证与切换

`SearchHydrateBackend` 是条件化的：`get` 已返回完整 JSON 时**退化为一次 get**，零次 Embedding 调用、零次 search；只有 `metadata` 为空的行才按 `text` 分组做 embedding + search 回填（受 `MILVUS_HYDRATE_SEARCH_LIMIT` 候选上限约束，同 text 只搜一次）。项目另提供 `DirectQueryBackend`，用一次 `query(filter="id in [...]")` 精确取回全部字段；两套实现与选择工厂都在 `app/core/query_backends.py`，业务层无分支。

> **切换的硬性前置：必须对目标集合跑只读模式，只看临时集合模式的结论会误判。**
> 临时集合模式验证的是「刚写入的新集合」，不能外推到既有业务集合：历史数据（开启动态字段、已 seal/compact 的 segment、含中文键/长文本的 JSON）上，`query` 可能把 `metadata` 返回成 `null`，而 `get` / `search` 正常。此时接口其余字段都正常，只有 `metadata` 静默变空。结论只对「所连的 Milvus + pymilvus 组合 **以及** 被验证的那张集合/数据」有效。

```bash
# 步骤 1（可选）：临时集合模式，自建同构集合、插入边界 JSON 数据、跑完自动清理
#   仅证明客户端/服务端组合可行，退出码 0 不代表可切换
python tools/verify_query_backend.py --uri http://<milvus-host>:19530 --report report.json

# 步骤 2（必须）：只读复验，对每一个要用的集合执行，不写入任何数据
#   默认按 id 数值区间分 4 层抽样（id 为时间戳编码，分层即覆盖不同写入批次）
python tools/verify_query_backend.py --uri http://<milvus-host>:19530 \
    --collection region_test --sample-limit 40 --report readonly.json

# 对已知出问题的 id 做定向复验（跳过抽样）
python tools/verify_query_backend.py --uri http://<milvus-host>:19530 \
    --collection region_test --ids 202606051838119546 --report spot.json
```

只读模式取样参数：`--ids`（逗号分隔，定向复验，须配合 `--collection`）、`--sample-limit`（默认 20，分层时各层合计约为此值）、`--strata`（默认 4，按 id 数值区间分层；`0`/`1` 关闭分层退回单批次抽样）、`--probe-limit`（默认 200，分层前估计 id 范围）。不用异步客户端不支持的 `offset`，分层只用标准 filter 表达式；任一层失败会记入 `report["strata_errors"]` 并降级，报告还会写明 `target_source`（`explicit_ids` / `stratified_sample` / `plain_sample`）与 `strata` 各层区间。**`switch_ready` 只代表取样覆盖到的行通过，不是全表每一行的保证**，`--ids` 定向复验后建议再跑一次分层抽样扩大覆盖面。

脚本对比 `get`、`query`、生产 `DirectQueryBackend` 三种取数，并演示 `search limit=MILVUS_HYDRATE_SEARCH_LIMIT` 会漏掉哪些 id（临时集合默认插入 `limit+6` 行，且按生产 Schema 开启动态字段、metadata 含中文键与长文本）。只读模式会把 `query` 返回 `null metadata` 的 id 写进 `report["query_null_metadata_ids"]` 并判为未通过。退出码 `0` = 验证通过、`2` = 未通过、`1` = 环境不可用无法下结论；报告的 `switch_ready` 只有只读模式通过才为 `true`。本地 `.db` 形式的 Milvus Lite 仅适合脚本自检（需 `pip install milvus-lite`），不支持分区、索引能力有限，不能作为切换依据。

`DirectQueryBackend` 另有一层安全网：若 `query` 返回 `null metadata`，只对缺失行用 `SearchHydrateBackend` 重新取数并打 warning，常规路径仍是一次 query。日志频繁出现该告警即说明当前集合不该切 `direct_query`，应改回 `search_hydrate`。验证脚本刻意不注入该 fallback，以便观测裸 `query` 的真实行为。

**只读模式退出码 0 且 `switch_ready=true`** 后设置 `MILVUS_QUERY_BACKEND=direct_query` 并重启即可，调用方无需改动：

| | `SearchHydrateBackend`（默认） | `DirectQueryBackend` |
| --- | --- | --- |
| 请求数 | 完整时 1 次 get；仅缺失行按 text 分组做 N 次 embedding + N 次 search | 1 次 query；出现 null metadata 时仅缺失行走兜底（一次 get） |
| 依赖 | 完整时仅 Milvus；缺失行才需要 Embedding 服务 | 仅 Milvus（兜底路径需要 Embedding 服务） |
| 结果上限 | search `limit=MILVUS_HYDRATE_SEARCH_LIMIT`（默认 999），超出会静默漏 metadata | 无此上限 |
| 分区 | 回填 search 未限定分区 | 按 `region_num` 精确限定 |

## 已知约束

当前实现约束：

- 上传任务状态是**进程内内存**，重启丢失、多实例不共享；终态任务按 `TASK_STORE_MAX_SIZE`（默认 1000）淘汰最旧记录，查询过期 `file_id` 会返回 404。`UploadTaskStore` 已把状态封装成可替换对象，接 Redis 只需实现同一组方法。
- `GET /documents_search` 的 `bucket_name` 是 `Query` 参数，不传即走默认桶。
- `/` 返回的 `endpoints` 与 `app/api/router.py` 的挂载关系一致。
- CORS 为 `allow_origins=["*"]` + `allow_credentials=True`，生产环境应限制来源。
- `delete_file_and_vectors` 采用宽松成功语义：MinIO 侧无匹配对象、Milvus 侧无匹配向量都算对应侧成功。
- 已确认存在的桶在进程内缓存，避免每次上传重复 `bucket_exists` 往返；桶被外部删除后需调用 `AsyncMinioClient.invalidate_bucket_cache()` 或重启。
- Excel 导入按 `EMBEDDING_INSERT_CHUNK_SIZE`（默认 200 行）分块向量化/入库，失败时回滚已归档文件与已写入向量。
- Embedding 单条失败时以**共享的只读零向量占位**（`get_embeddings_batch` 返回与清洗后非空文本等长的列表，空文本被过滤），输入文本超长会截断到 `MAX_EMBEDDING_TEXT_LENGTH=8000` 字符；重试总预算为 `EMBEDDING_RETRY_MAX_TIME`（默认 120s）。
- 未经**目标集合的只读模式**验证不要切换 `MILVUS_QUERY_BACKEND`；临时集合模式通过不构成切换依据。若已在 `direct_query` 下发现 `metadata` 为 `null`，先改回 `search_hydrate` 并重启（`.env` 只在启动时读一次）。
