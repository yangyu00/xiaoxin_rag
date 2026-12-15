# xiaoxin_rag

基于 FastAPI 的 RAG 知识库后端：**MinIO 存原始文件、Milvus 存向量、外部 Embedding API 负责文本向量化**。以 Excel 知识表批量导入为核心入口，同时提供 QA 对维护、语义检索、集合/分区/存储桶管理等 HTTP 接口。

本项目为原仓库的一次**保持接口契约不变**的彻底重构：对外 HTTP 接口（路径、方法、参数位置与默认值、状态码、响应字段、tags）保持一致，仅重排内部结构、消除冗余并补齐工程化配套。相对原实现的少量对外可见差异见「与原实现的契约差异」。

## 架构

```
app/main.py          应用工厂：lifespan、CORS、异常处理器、路由挂载
app/dependencies.py  依赖注入：从 app.state 取客户端，构造服务
app/api/             HTTP 路由层（router.py 集中定义全部挂载关系）
app/services/        业务编排层（扁平、按域分文件）
app/core/            第三方 SDK 适配层（MinIO / Milvus / Embedding / 分页）
app/schemas/         全部 Pydantic 请求与响应模型
app/utils/           无状态工具（ID 生成、Excel 解析与校验）
app/config.py        Settings，只读全局配置
app/errors.py        领域异常 + 全局异常映射
app/constants.py     全局常量
```

依赖方向单向向下：`api → services → core`，模型定义在 `schemas`，无反向引用。三个外部客户端在 `lifespan` 中**各创建一次**并挂到 `app.state`，关闭时统一释放；服务层通过构造函数接收依赖，不存在手写单例或隐式全局状态。

路由总前缀 `settings.API_PREFIX`（默认 `/api/v1`），完整挂载关系见 `app/api/router.py`；`/health` 与 `/` 挂在应用根上。

## 目录

```
xiaoxin_rag/
├── app/                     应用源码（见上）
├── tools/
│   ├── smoke_test.py        接口冒烟测试 CLI（替代原先 27 个重复脚本）
│   └── samples/             5 个 .xlsx 样例
├── .env                     当前环境配置（沿用原仓库，含明文凭据，勿提交）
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

外部依赖：MinIO、Milvus（支持 `AsyncMilvusClient`）、一个 OpenAI 兼容 `/v1/embeddings` 服务（输出维度需与 `MILVUS_VECTOR_DIMENSION` 一致）。启动时会自动做三路健康检查、确保业务桶与业务集合/分区存在；自检失败只记 warning，不阻断启动，请用 `/health` 复核。

```bash
curl http://localhost:33333/
curl http://localhost:33333/health
# 文档： http://localhost:33333/docs
```

## 配置

`pydantic-settings` 读取顺序：环境变量 > 项目根 `.env` > `app/config.py` 默认值，大小写敏感。完整字段见 `app/config.py`；常用项：

| 分组 | 变量 |
| --- | --- |
| MinIO | `MINIO_ENDPOINT`、`MINIO_ACCESS_KEY`、`MINIO_SECRET_KEY`、`MINIO_SECURE`、`MINIO_BUCKET_NAME`、`MINIO_FILE_PREFIX` |
| Milvus | `MILVUS_URI`、`MILVUS_DEFAULT_COLLECTION`、`MILVUS_VECTOR_DIMENSION`、`MILVUS_COLLECTION_NAMES`、`MILVUS_PARTITION_NAMES`、`MILVUS_SEARCH_EF`、`MILVUS_QUERY_BACKEND` |
| Embedding | `EMBEDDING_API_URL`、`EMBEDDING_API_KEY`、`EMBEDDING_MODEL`、`EMBEDDING_API_TIMEOUT`、`EMBEDDING_API_BATCH_SIZE`、`EMBEDDING_MAX_RETRIES` |
| 运行 | `MAX_UPLOAD_SIZE`、`MAX_CONCURRENT_REQUESTS`、`THREAD_POOL_EXECUTOR_WORKERS`、`APP_TITLE`、`APP_VERSION`、`API_PREFIX` |

`MILVUS_QUERY_BACKEND` 以 `Literal["search_hydrate", "direct_query"]` 约束取值，拼错会在启动期报错而不是静默回退。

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

## 与原实现的契约差异

以下为重构时相对原始仓库仅有的几处对外可见变化；路径、方法、参数位置与默认值、状态码、响应字段均保持一致：

- `UploadResult` 新增可选 `error` 字段：`/minio_op/files/upload` 与 `/upload-multiple` 使用 `response_model_exclude_unset=True`，**成功响应不含该字段**，仅失败项会额外带上 `error`。这是 OpenAPI 组件 schema 的唯一结构差异。
- 错误 `detail` 去掉重复的包装前缀（如 `Failed to list buckets: List buckets failed: ...` 简化为后者），状态码与 `{"detail": ...}` 结构不变。
- `insert_qa` 未指定 `region_num` 时不再以 `None` 调用 `has_partition` / `create_partition`，与 Excel 导入侧逻辑统一。
- `semantic_search` 的 `distance` 由相似度副本修正为真正的余弦距离，见下节。

原实现中以下配置项均无引用、已被清理，配置了也不会生效：`ALLOWED_EXTENSIONS`、`MAX_ROWS_PER_FILE`、`SEARCH_TOP_K`、`SEARCH_SCORE_THRESHOLD`、`MAX_WORKERS`、`MILVUS_TIMEOUT`、`MILVUS_SEARCH_PARAM`、`EMBEDDING_RETRY_DELAY`。其中 `MILVUS_SEARCH_PARAM` 的 `ef:64` 语义已由 `MILVUS_SEARCH_EF` 重新落地并真正生效；实际行为由 `validate_excel_file()`、路由默认值与 `build_search_params()` 决定。

## 冒烟测试

```bash
pip install -r requirements-dev.txt
python tools/smoke_test.py --list
python tools/smoke_test.py excel-upload
python tools/smoke_test.py vector-search query="宽带无法撤单" top_k=5
python tools/smoke_test.py document-delete file_id=<任务ID>
```

参数以 `key=value` 覆盖默认值，`--base-url` 可切换服务地址；删除类场景需交互确认。

## 检索参数与得分语义

业务集合索引为 **HNSW + COSINE**（`M=16, efConstruction=200`），查询参数是 `ef` 而非 `nprobe`（后者属于 IVF 族索引，传入会被忽略或触发参数错误）。`app/constants.py` 的 `build_search_params(limit)` 返回 `{"metric_type":"COSINE","params":{"ef": ...}}`，取 `max(MILVUS_SEARCH_EF, limit)` 并夹到上限 `32768`，由 `MILVUS_SEARCH_EF`（默认 64）调节；`semantic_search` 按 `top_k` 构造，回填分支按 `limit=999` 构造，始终保证 `ef >= limit`。调大 `ef` 可提升召回，但延迟大致线性上升，建议压测后再改。

- `similarity_score`：Milvus COSINE 返回的归一化余弦相似度，`[-1,1]`，**越大越相似**。
- `distance`：`round(1 - similarity_score, 4)`，余弦距离 `[0,2]`，**越小越近**；与 `similarity_score` 互补且两者之和为 1。结果按相似度降序，因此天然也是距离升序。字段名保留，数值语义已修正；下游若曾按「distance 越小越近」做排序或计算，现在与常识一致。
- `score_threshold`：相似度下限 `[0,1]`，低于该值的结果被过滤；负相似度结果默认仍被过滤，实际返回的 `distance` 一般在 `[0,1]`。

## 查询后端真机验证与切换

`get_qa_by_ids` 默认走历史实现（`get` + `search` 回填 `metadata`），有 2N 次外部调用与 999 条候选上限。项目提供 `direct_query` 后端，用一次 `query(filter="id in [...]")` 精确取回全部字段；**切换前必须先在目标环境验证 JSON 字段完整性**：

```bash
# 临时集合模式：自建同构集合、插入边界 JSON 数据、跑完自动清理
python tools/verify_query_backend.py --uri http://<milvus-host>:19530 --report report.json

# 只读模式：不写入任何数据，抽样既有集合对比 get 与 query
python tools/verify_query_backend.py --collection region_test --report report.json
```

脚本对比 `get`、`query`、生产 `MilvusGateway.query_by_filter` 三种取数，并演示 `limit=999` 会漏掉哪些 id。退出码 `0` = 可切换、`2` = 未通过、`1` = 环境不可用无法下结论。结论只对运行时所连的那套 Milvus + pymilvus 组合有效，请在与生产一致的环境里跑；本地 `.db` 形式的 Milvus Lite 仅适合脚本自检（需 `pip install milvus-lite`），不支持分区、索引能力有限，不能作为切换依据。

验证通过后设置 `MILVUS_QUERY_BACKEND=direct_query` 并重启即可，调用方无需改动：

| | `search_hydrate`（默认） | `direct_query` |
| --- | --- | --- |
| 请求数 | 1 次 get + N 次 embedding + N 次 search | 1 次 query |
| 依赖 | Milvus + Embedding 服务 | 仅 Milvus |
| 结果上限 | search `limit=999`，超出会静默漏 metadata | 无此上限 |
| 分区 | 回填 search 未限定分区 | 按 `region_num` 精确限定 |

确认稳定运行后，可删除 `VectorService._hydrate_metadata` 与 `search_hydrate` 分支，把 `direct_query` 固化为唯一路径。

## 已知约束

这些是原仓库的已知约束或历史契约，为保证业务功能不变而原样保留，后续可单独评估：

- 上传任务状态是**进程内内存**，重启丢失、多实例不共享；`UploadTaskStore` 已把状态封装成可替换对象，接 Redis 只需实现同一组方法。
- `GET /documents_search` 的 `bucket_name` 仍是 `Form` 参数（历史契约），不传即走默认桶。
- `/` 返回的 `endpoints` 含历史路径提示，为兼容既有调用方保留，实际路径见上表。
- CORS 为 `allow_origins=["*"]` + `allow_credentials=True`，生产环境应限制来源；启动自检失败只记 warning、不阻断启动，请用 `/health` 复核。
- `delete_file_and_vectors` 采用宽松成功语义：MinIO 侧无匹配对象、Milvus 侧无匹配向量都算对应侧成功。
- Embedding 单条失败时以**零向量占位**（`get_embeddings_batch` 与输入等长），输入文本超长会截断到 `MAX_EMBEDDING_TEXT_LENGTH=8000` 字符。
- `.env` 沿用原仓库内容（含内网地址与明文开发口令），仅新增 `.env.example` 与 `.gitignore` 提示，部署前请替换并改用密钥管理。
- `get_qa_by_ids` 默认仍保留 `search` 回填 `metadata` 的绕法（见上节），未经真机验证不要切换 `MILVUS_QUERY_BACKEND`。
