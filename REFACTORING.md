# 重构说明

本次重构以「**不改变基础业务功能**」为硬约束：所有对外 HTTP 接口（路径、方法、参数位置与默认值、状态码、响应字段、tags）保持一致，仅重排内部结构、消除冗余与坏味道、补齐工程化配套。

在此之后又做了两轮「调用方无需改变」的检索修复：第五节解决 HNSW 检索参数错配与得分语义描述，第六节按实际调用情况把 `distance` 修正为真正的余弦距离。

## 一、取数与验证

- 从 `https://codeload.github.com/yangyu00/xiaoxin_rag/tar.gz/refs/heads/master` 取得包体：HTTP 200、`gzip -t` 通过、tar 退出码 0、解压出 71 个文件（95 个 tar 条目），命中即停，未使用第 2 条备用地址。
- 以该解压结果为唯一事实来源，未借助网页内容或推测补全代码。
- 契约验证（在安装了运行时依赖的环境中执行）：
  1. 重构前后 `app.openapi()` 对比：**29 个 path、全部 operation、info 与全部组件 schema 结构一致**（差异见第三、五节）；
  2. 用同一组假客户端跑 30 个请求场景（含 400/404/409/500 错误场景），**状态码与响应体逐项一致**；
  3. 用仓库自带的 `knowledge.xlsx` 跑完整 Excel 导入流水线，MinIO 归档路径、解析出的 8 行数据与 metadata、Milvus `insert` 数据、返回字典**逐项一致**。

## 二、异味清单与处理

| 原问题 | 处理方式 |
| --- | --- |
| 三个客户端手写 `__new__` 单例，`AsyncMinioClient` 还缓存 `asyncio.get_event_loop()` | 删除单例；由 `lifespan` 创建一次挂到 `app.state`，`dependencies.py` 统一注入；线程投递改用 `get_running_loop()` |
| 服务层在 `__init__` 里直接 new 客户端，隐式全局状态、不可替换 | 服务改为接收客户端参数的普通对象，测试可注入替身 |
| 9 个文件做路由挂载（`api/v1/__init__.py` + 3 个域 `__init__.py` + 5 个业务路由），路径与 tags 散落 | 一个 `api/router.py` 集中声明全部 prefix 与 tags；目录去掉 `v1/` 与 `_op` 后缀层级 |
| 每个路由文件重复 `try/except ValueError → 400 / Exception → 500` 模板（约 30 处），靠字符串匹配 `"already exists"`、`"not found"` 猜状态码 | 引入 `AppError` 系列领域异常 + 全局异常处理器，路由层零样板；状态码由异常类型表达 |
| 每层都 `except Exception: raise Exception(f"Failed to ...: {e}")`，异常类型丢失、错误文案层层套娃 | 适配层统一抛 `UpstreamError`，业务层抛语义化异常，全局处理器输出 `{"detail": ...}` |
| Pydantic 模型散落在 `core/minio_client.py`、`services/vector_service.py` 与各路由文件 | 全部集中到 `app/schemas/`，按域分 4 个文件；用 `model_config`、`min_length`、`Annotated[..., AfterValidator]` 等现代写法 |
| `generate_18_digit_id()` 在 `excel_service.py` 与 `vector_service.py` 中完全重复；`vector_service.py` 里 `import uuid/random/datetime` 重复两次 | 统一为 `app/utils/ids.py` 的 `generate_vector_id()` / `generate_file_id()` / `generate_single_file_id()` |
| `_collection()`、`_partition()`、`_bucket()` 一类默认值回退在每个方法里重复；metadata JSON 解析、embedding 异常处理各写两遍 | 抽成私有 helper（`_parse_metadata`、`_embed`、`_entry`、`_require_collection`、`_ensure_partition` 等） |
| `to_dict()` 兼容 pydantic v1/v2 的 helper | 统一 `model_dump(exclude_none=True)` |
| `BaseDocumentService` + `ExcelUploadService` 继承链只为共享两个客户端字段 | 合并为单一 `DocumentService`，Excel 解析抽成纯函数 `parse_knowledge_sheet()`（`pandas` 解析逻辑等价，由 `iterrows` 改为 `itertuples`） |
| 手写单例 + 模块级 `upload_tasks` 字典放在路由文件里 | 抽成 `UploadTaskStore`，同样由 `app.state` 注入，后台任务编排移至 `services/tasks.py` |
| `core/milvus_client.py` 混入业务规则（存在性检查、统计结构、分区列表语义），另有 `create_collection` 仅打日志的覆写和未被调用的 `delete_collection_or_partition` | core 只留 SDK 封装与 `health_check`；统计/分区规则归入 `CollectionService`，死代码删除 |
| 同步 `Collection` 分页查询直接埋在 `CollectionService` 方法内部，与异步客户端混用 | 隔离到 `core/pagination.py`，并注明「同步 ORM 支持 offset 分页、异步客户端无等价能力」的原因 |
| 8 个从未被引用的配置项；`upload_file_from_path` 等死代码；魔法值散落（8000 字符截断、`nprobe:10`、Excel 列名等） | 删除死配置与死方法；常量集中到 `app/constants.py` |
| 27 个 `my_test_unit` 脚本，每个重复写 `BASE_URL`、命令行解析、requests 模板与分隔线打印（约 2900 行） | 收敛为 `tools/smoke_test.py` 单 CLI：27 个场景全部保留为子命令，统一 `Client`、统一参数覆盖与确认交互；5 个样例 xlsx 移到 `tools/samples/` |
| 无依赖清单、无 `.gitignore`、`.idea/` 随仓库提交 | 新增 `requirements.txt`、`requirements-dev.txt`、`.env.example`、`.gitignore`；交付物不再包含 IDE 配置 |

**规模变化**：Python 文件 56 → 35 个（`app/` 29 → 34，测试脚本 27 → 1），Python 总行数 6926 → 3209（`app/` 4115 → 2944，测试脚本 2811 → 265），目录层级由 4~5 层降到 2~3 层。

## 三、有意变更（均为修复或工程化，不改动正常业务路径）

1. **`UploadResult` 新增可选 `error` 字段**：原 `file_service.py` 在「文件过大」「批量上传异常」时构造 `UploadResult(..., error=...)`，但模型未定义该字段，错误信息被静默丢弃。现在配合 `/upload`、`/upload-multiple` 的 `response_model_exclude_unset=True`，**成功响应与原实现完全一致**，仅失败项会额外带上 `error`。这是 OpenAPI 组件 schema 的唯一差异（多一个可选字段）。
2. **修复 `insert_qa` 未指定 `region_num` 时的分支**：原代码在 `partition_name=None` 时仍调用 `has_partition`/`create_partition` 并传入 `None`；现在仅在分区名非空时检查/创建，与 Excel 导入侧逻辑统一。
3. **错误 detail 文案去掉重复的包装前缀**（如 `Failed to list buckets: List buckets failed: ...` 简化为后者），状态码与 `{"detail": ...}` 结构不变。
4. 清理未使用的配置项：`ALLOWED_EXTENSIONS`、`MAX_ROWS_PER_FILE`、`SEARCH_TOP_K`、`SEARCH_SCORE_THRESHOLD`、`MAX_WORKERS`、`MILVUS_TIMEOUT`、`MILVUS_SEARCH_PARAM`、`EMBEDDING_RETRY_DELAY`。原实现中它们均无引用，实际行为由 `validate_excel_file()`、路由默认值与硬编码检索参数决定。其中 `MILVUS_SEARCH_PARAM` 的 `ef:64` 语义在第五节的修复中以更精确的 `MILVUS_SEARCH_EF` 重新落地并真正生效。

## 四、明确保留的既有行为

这些是原仓库的已知约束或历史契约，为不改动基础功能而**原样保留**，后续可单独评估：

- CORS 全开、启动自检失败不阻断服务；
- 上传任务状态为进程内内存（现已封装为可替换对象）；
- `/` 返回的 `endpoints` 中历史路径提示；
- `GET /documents_search` 的 `bucket_name` 仍声明为 `Form` 参数；
- `semantic_search` 响应中 `distance` 字段名保留（数值语义已在第六节修正为真正的余弦距离；检索参数在第五节修复）；
- `delete_file_and_vectors` 的宽松成功语义（无匹配对象/向量也算对应侧成功）；
- Embedding 单条失败以零向量占位、超长文本截断 8000 字符；
- `.env` 沿用原仓库内容（含内网地址与明文开发口令），仅新增 `.env.example` 与 `.gitignore` 提示，请部署时自行替换。

## 五、检索修复（调用方无需改变）

针对「`semantic_search` 用 COSINE `distance` 作 `similarity_score`、`search_params` 用 `nprobe:10` 与 HNSW 索引不一致」的二次修复。本节范围内：**请求参数、响应字段与数值语义、路径、状态码全部不变**，调用方代码一行都不用改（`distance` 的数值语义在第六节进一步修正）。

### 5.1 让 HNSW 查询参数真正生效

- `nprobe` 是 IVF 族索引的查询参数；HNSW 的查询参数是 `ef`（`ef_search`），合法范围 `[limit, 32768]`，越大召回越高、延迟大致线性增长。业务集合索引为 `HNSW + COSINE`（`M=16, efConstruction=200`），原先硬编码的 `nprobe:10` 会被 Milvus 忽略或触发参数错误，配置项 `MILVUS_SEARCH_PARAM` 里的 `ef:64` 从未进入请求。
- `constants.py` 提供 `build_search_params(limit)`，返回 `{"metric_type":"COSINE","params":{"ef": ...}}`，取 `max(MILVUS_SEARCH_EF, limit)` 并夹到上限。`VectorService` 的两处 `search` 均按各自 `limit` 构造参数：
  - `semantic_search`：`limit=top_k`（最大 100），默认 `ef=64`，`top_k=100` 时自动抬到 100，保证 `ef >= limit`；
  - `_hydrate_metadata`（为绕过 pymilvus 的 JSON 字段问题做的回填）：`limit=999` → `ef=999`，避免候选池不足导致目标 id 漏出命中列表、metadata 被回填为空。
- 新增可运维配置项 `MILVUS_SEARCH_EF`（默认 64），同步写入 `.env.example`；改它即可调召回/延迟，不再是「改了没反应」的死配置。
- 顺带把 `_hydrate_metadata` 里按文本缓存的内容从 embedding 扩到命中列表：相同 `text` 只发一次 `search`，响应不变但消除了重复请求。

### 5.2 澄清 COSINE 得分语义（不改数值）

- Milvus 的 COSINE 返回的**不是距离**，而是归一化后的余弦相似度，范围 `[-1,1]` 且越大越相似。原实现 `similarity_score = distance`、`if similarity < score_threshold: continue` 的过滤方向其实是对的，问题在于字段命名与文档误导：调用方按「distance 越小越近」做二次排序或算 `1 - distance` 会彻底反过来。
- 处理方式：内部局部变量改名为 `similarity` 并加注；`SearchResultItem.similarity_score`、`distance` 与 `SearchRequest.score_threshold` 的 `description` 改为明确写出「越大越相似」「相似度下限」「兼容字段、与 similarity_score 同值，非距离」。**字段名、字段值、取值范围、默认值、阈值范围在本轮一律不变**（`distance` 的字段值与描述在第六节修正）。
- 因此第二轮修复后的 OpenAPI 与首轮相比，paths / operations / info / schema 结构全部一致，只有上述 3 处 `description` 文字变化；对调用方是纯文档级变更，不需要任何适配。

### 5.3 影响与验证

- **必然变化**：`ef` 生效后召回率提升，`semantic_search` 的命中集合与排序可能与修复前略有不同，`query_by_ids` 的 metadata 回填更完整。这是修复目的本身；响应结构、字段和数值口径不变。
- **未改动的既有约束**：`score_threshold` 仍限制在 `[0,1]`，负相似度结果依旧被过滤；`distance` 字段名保留；`metric_type` 仍固定 COSINE。
- 验证：重新对比首轮与修复后的 `app.openapi()`（29 path / 31 operation 一致，仅 `SearchRequest.score_threshold`、`SearchResultItem.similarity_score`、`distance` 三处 `description` 文字变化，字段类型/默认值/取值范围不变）；用同一组假客户端重跑 30 个请求场景，状态码与响应体逐项一致；用自带 `knowledge.xlsx` 重跑导入流水线，产物逐项一致；另加参数断言，确认 `limit=5/100/999` 时 `ef=64/100/999`、不再出现 `nprobe`，并验证 ef 上限夹取（`MILVUS_SEARCH_EF=100000` 时被夹到 32768）与相同文本只发一次回填搜索。（以上为本轮结论；第六节修正 `distance` 数值后，30 场景中仅 `semantic_search` 的该字段出现预期差异。）

## 六、把 `distance` 修正为真正的余弦距离

经确认，使用该项目的下游项目**只读取 `distance`，不拿它参与排序、阈值或任何计算**，因此可以把它从「名不副实的相似度副本」修成正确语义，而不会破坏调用方。

### 6.1 改动

- `VectorService.semantic_search` 中，响应字段改为：
  - `similarity_score = round(similarity, 4)`（不变，仍是 COSINE 相似度，越大越相似）；
  - `distance = round(1.0 - score, 4)`（余弦距离，`[0,2]`，**越小越近**）。
- 先对相似度定精度、再做互补换算，保证展示上 `similarity_score + distance` 严格等于 1，不会出现 `0.87 / 0.1299` 这类精度错位。
- `SearchResultItem.distance` 的 `description` 改为「余弦距离 = 1 - similarity_score（[0,2]，越小越近）；距离升序等价于相似度降序」；`similarity_score`、`score_threshold` 描述不变。
- **不变**：字段名、字段类型、请求参数、`score_threshold` 的过滤逻辑（仍按相似度下限过滤）、结果顺序、`metadata`/`content`/`source` 等所有其他字段、路径与状态码。

### 6.2 效果

Milvus 返回按相似度降序，我们未改动顺序，因此修复后结果天然也是**距离升序**：现在按 `distance` 做升序排序、展示「距离越小越近」、或算 `1 - distance` 还原相似度，全部成立，与字段名和常识一致。`similarity_score` 依旧是给老逻辑用的相似度口径，两者互补，调用方愿意用哪个都行。

由于 `score_threshold` 默认 0.0 且限制在 `[0,1]`，负相似度结果仍被过滤，实际返回的 `distance` 一般在 `[0, 1]`；只有把阈值语义扩展后才可能出现 `> 1` 的距离值。

### 6.3 验证

- **OpenAPI**：与第五轮对比，29 path / 31 operation、info、全部 schema 结构一致，唯一差异是 `SearchResultItem.distance` 的 `description` 文字；字段类型、默认值、取值范围均无变化。
- **30 个请求场景**：与原始仓库对比，仅 `semantic_search` 一条出现预期差异——同一命中项的 `distance` 由 `0.87` 变为 `0.13`，`similarity_score` 仍 `0.87`，其余字段、状态码、错误场景逐项一致。
- **导入流水线**：重新跑 `knowledge.xlsx`，MinIO 路径、8 行数据、metadata、Milvus 写入数据与返回字典逐项一致；检索参数断言（`ef >= limit`、无 `nprobe`）仍通过。
- **专项断言**：构造相似度 `0.95 / 0.60 / 0.42 / -0.20` 的多个命中，确认 `similarity_score + distance == 1`、结果同时满足距离升序与相似度降序、负相似度仍被默认阈值过滤、`score_threshold=0.5` 仍按相似度过滤且 `search_params` 为 `ef:64`。

## 七、准备可切换的精确查询后端（含真机验证脚本）

针对 `get_qa_by_ids` 的「用向量检索兜底按 ID 直查」绕法，提供一条可验证、可回退的替代路径。**本轮默认行为完全不变**：`MILVUS_QUERY_BACKEND` 默认 `search_hydrate`，仍走原有 `get` + `_hydrate_metadata`（含第五轮修好的 `ef=999` 与命中缓存）；只有显式切换配置才走新路径。

### 7.1 代码改动

- `MilvusGateway.query_by_filter()`：基于 `AsyncMilvusClient.query()`，用 `filter="id in [...]"` 一次精确取回 `["id","file_id","file_path","text","metadata","created_at"]`；`ids` 强制转 `int` 以匹配 INT64 主键并杜绝表达式注入；`partition_name` 映射为 `partition_names=[...]`，与 `get_qa_by_ids` 的 `region_num` 语义对齐；异常统一包成 `UpstreamError`。
- `VectorService.get_qa_by_ids()`：按 `settings.MILVUS_QUERY_BACKEND` 二选一。`direct_query` 分支直接返回 `query_by_filter` 结果，**不调用 embedding、不调用 search、无 999 上限**；`search_hydrate` 分支原样保留（即 `_hydrate_metadata` 未删除，作为回退与对照）。
- 新增配置 `MILVUS_QUERY_BACKEND: Literal["search_hydrate","direct_query"]`，用 `Literal` 约束取值，拼错会在启动期报错而不是静默回退；同步写入 `.env.example` 与 README 配置表。
- 响应形状不变：两条路径都返回 `List[Dict]`，字段集合与 `get` 的默认 `output_fields` 一致，路由层与请求模型零改动。

### 7.2 真机验证脚本 `tools/verify_query_backend.py`

沙盒内只有假客户端，验证不了「pymilvus 的 `get` 是否真的返回完整 JSON 字段」这个前提，因此交付一个连真实 Milvus 的验证脚本，用实测结论决定是否切换：

- **临时集合模式（默认）**：自建与生产同构的集合（含 `DataType.JSON` 的 `metadata`、HNSW+COSINE 索引），插入 1005 行带嵌套对象、空字符串、数字、布尔、数组的边界 JSON，跑完自动 `drop_collection`（`--keep` 可保留）。
- **只读模式 `--collection`**：不写入任何数据，抽样 20 个既有 id，对比 `get` 与 `query` 的 metadata 是否一致且非空，适合直接在生产集合上做无损检查。
- 三种取数对比：`client.get()`、`client.query(filter=...)`、以及**生产代码路径** `MilvusGateway.query_by_filter()`；逐条比对 metadata 与插入时的期望值，记录缺失 id 与不一致 id。
- **复现 999 上限**：用 `limit=999`、`ef=999` 搜一次，列出被截断的 id；再把这些 id 放进 `get`/`query` 的目标集合，直观展示旧方案会静默回填空 metadata、新方案能完整返回。
- 可选 `--partition` 验证分区限定查询；`--report` 输出结构化 JSON；退出码 `0` 可切换 / `2` 未通过 / `1` 环境不可用，便于接 CI。
- 结论会直接给出推荐值：通过则 `MILVUS_QUERY_BACKEND=direct_query`，未通过则保持默认并提示核对 Milvus / pymilvus 版本。

### 7.3 为什么本轮不直接删掉 `_hydrate_metadata`

删除的前提是「当前 Milvus + pymilvus 组合下 `query` 能完整返回 JSON 字段」，这只能在真机确认。因此把旧路径留成可回退分支：验证不通过时什么都不用改；通过后改一行配置即可获得全部收益，观察期结束再把 `_hydrate_metadata` 与 `search_hydrate` 分支删掉、把 `direct_query` 固化为唯一路径。

### 7.4 本轮验证（沙盒侧）

- 默认 `search_hydrate`：30 个请求场景与原始仓库逐项一致（唯一预期差异仍是第六节的 `distance` 值）；OpenAPI 29 path / 31 operation、info、全部 schema 结构不变（新增的是内部配置与方法，不出现在契约里）；导入流水线产物一致；`ef >= limit`、无 `nprobe` 断言通过。
- 切到 `direct_query` 的专项断言：确认只发生一次 `query_by_filter`、`filter` 为纯整数 `id in [...]`、`partition_names` 按 `region_num` 正确映射、**零 embedding 调用、零 search 调用**，且返回字段集合与旧路径一致；非法 id 会被 `int()` 拦下并转成 `UpstreamError`。
- 脚本自身：`--help` 可用、无 Milvus 时明确报「验证无法完成」并返回 1，不会据此推荐切换；另用本地 Milvus Lite（1005 行、含边界 JSON）做了一次端到端自检，`search limit=999` 复现出 6 个被截断的 id（如 2、1001~1005），`get` / `query` / 生产网关三种取数在这 8 个目标 id 上均 8/8 完整、`metadata` 逐字段一致，脚本返回 0 并给出 `direct_query` 建议。**该结论仅证明脚本逻辑自洽，Lite 不能作为生产环境的切换依据**——真实结论仍需在目标 Milvus + pymilvus 组合上跑一次。
