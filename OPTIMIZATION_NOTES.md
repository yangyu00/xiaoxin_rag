# 优化记录：落地顺序 2 / 3 / 4

基准为 `master` 分支的 codeload tar.gz 包（第一条取数地址命中，HTTP 200、gzip 合法、71 个条目）。本次只做「建议落地顺序」中的第 2、3、4 项；第 1 项（`direct_query` 切换并删除兼容后端）需要 `tools/verify_query_backend.py` 在目标环境真机验证，因此**保留两套后端与默认 `search_hydrate`**，仅把它们收拢到独立模块。

## 2. 上传流水线分块化 + 批量上传去重 / 限并发

- `app/utils/excel.py`：`parse_knowledge_sheet` 的 `rows` 改为惰性生成器；合并了空行判定与重复的 `str(value)` 转换，每行只构造一次 metadata。
- `app/utils/chunks.py`（新）：`iter_chunks` 把可迭代对象切成有界块。
- `app/services/documents.py`：Excel 导入改为「归档 → 惰性解析 → 按 `EMBEDDING_INSERT_CHUNK_SIZE`（默认 200 行）分块向量化/入库」流水线；集合与分区检查只在流水线开始前做一次；失败时除删除归档文件外，还会按 `file_id` 清理已写入的分块向量。
- `app/services/tasks.py`：任务表按 `TASK_STORE_MAX_SIZE` 淘汰最旧的终态任务（进行中任务不淘汰），避免内存与排序开销单调增长。
- `app/core/minio_client.py`：`ensure_bucket_exists` 增加进程内缓存，批量上传不再逐文件 `bucket_exists`；提供 `invalidate_bucket_cache()`；流式下载块从 8KB 提到 `MINIO_DOWNLOAD_CHUNK_SIZE`（默认 256KB），响应释放合并为 `_close_response`；`close()` 的阻塞式 `shutdown` 放进线程。
- `app/services/files.py`：批量上传复用 `upload_file`（含大小校验），用 `asyncio.Semaphore(MINIO_UPLOAD_CONCURRENCY)` 限制「读取 + 上传」同时在途数，并按请求顺序返回结果。
- `app/core/embeddings.py`：重试总预算 `max_time` 配置化为 `EMBEDDING_RETRY_MAX_TIME`；维度检查短路、零向量改为共享只读对象、日志降为 debug 汇总。
- `app/services/collections.py`：分页查询的查询与统计并行；`include_total` 可关闭额外统计往返（默认 `true` 保持兼容）；启动期分区创建并发化。

## 3. 收敛网关边界与错误处理体系

- `app/core/query_backends.py`（新）：`IdQueryBackend` 协议 + `DirectQueryBackend` / `SearchHydrateBackend` + `build_id_query_backend` 工厂。这是唯一的配置分支点；`VectorService` 不再感知 `MILVUS_QUERY_BACKEND`，也不再持有 `_hydrate_metadata`。
- 回填逻辑顺带修正：按 text 分组只做一次 search、按 id 建索引回填（原为 O(N×候选数) 扫描），`metadata` 同时兼容 hit 顶层与 `entity` 子字典两种返回形态；候选上限改为 `MILVUS_HYDRATE_SEARCH_LIMIT`。
- `app/core/milvus_client.py`：移除与 JSON 兼容相关的 `query_by_ids` / `query_by_filter`（已迁入策略模块），网关回到「连接、健康检查、通用封装」职责；`delete_by_ids` 保留。
- `app/dependencies.py` / `app/main.py`：策略对象在 lifespan 创建一次并挂到 `app.state`，由依赖注入传入服务。
- `app/errors.py`：兜底 handler 不再返回 `error` 字段，统一 `{"detail": ...}`；改用 `logger.exception` 与惰性日志。
- `app/core/minio_client.py`：新增 `map_s3_error()`，把 15 处重复的 `except S3Error` 文案收敛为按错误码映射（`NoSuchKey` / `NoSuchBucket` 等 → `NotFoundError`，其余 → `UpstreamError`）；删除服务层把一切异常压成 404 的兜底。
- `app/services/collections.py`：`not found` 用 `NotFoundError`，上游异常不再被压成 `BadRequestError`。
- `app/services/documents.py` / `app/services/tasks.py`：错误改由异常表达，删除 `{"success": False}` 与 `if result["success"]` 双轨；后台任务集中翻译成任务状态。
- `app/services/vectors.py`：删除 5 处「记录日志再原样 raise」的冗余包装；`semantic_search` 统一 hit 解析口径，`content` 与 `metadata` 现在取同一来源。
- `tools/verify_query_backend.py`：改用 `DirectQueryBackend` 走生产代码路径，候选上限与插入行数跟随配置；报告字段改为 `search_hydrate_*`。

## 4. 风格统一

- 55 处 f-string 日志改为惰性 `%s`，异常链统一 `raise ... from e`；计时统一 `time.perf_counter()`。
- 魔法值配置化：候选上限、重试预算、下载块大小、上传并发、入库分块、任务表容量。
- 清理未使用导入；`app/api/files.py` 的 docstring 归位；`app/api/documents.py` 的 GET `bucket_name` 由 `Form` 改为 `Query` 并去掉冗余异常分支。
- `app/api/system.py` 根路径 `endpoints` 与 `app/api/router.py` 一致；README、how_to_run.txt 同步架构、配置表、默认值、约束与 openapi 路径数（29）口径。

## 行为与契约变化（部署前请确认）

1. `upload_and_process_excel` 成功结果不再含 `success` 字段，失败改为抛异常（HTTP 接口与任务状态响应不变）。
2. `MilvusGateway.query_by_ids` / `query_by_filter` 已移除；如有外部代码直接调用，请改用 `app.core.query_backends`。
3. 桶存在性在进程内缓存，桶被外部删除后需调用 `invalidate_bucket_cache()` 或重启。
4. 旧任务状态可能被淘汰，查询过期 `file_id` 返回 404。
5. 分页查询默认仍返回 `total_count`；传 `include_total=false` 可省掉统计往返，此时为 `null`。
6. `QueryRequest` 新增 `include_total` 字段；`/` 的 `endpoints` 内容已换成真实前缀。

## 验证记录

在装有 `requirements.txt` 依赖的沙盒中执行，未连接外部 MinIO / Milvus / Embedding 服务：

- `python -m compileall -q app tools` 通过；`create_app()` 成功，OpenAPI 路径集合与原始包逐项一致（29 个）。
- 用 pandas/openpyxl 造样例表验证惰性行、metadata 与 `iter_chunks`。
- 用 AsyncMock 验证分块流水线：分块 insert 次数、行数/向量计数、第二块失败时异常传播 + 文件与已写向量回滚。
- 验证 `map_s3_error` 错误码映射、策略工厂三个分支、任务淘汰边界、`semantic_search` 的 hit/metadata/得分换算。
- AST 静态检查：f-string 日志 0 处、`time.time()` 0 处、未使用导入 0 处，路由与请求模型参数符合预期。

## 追加修复：临时集合验证的假阳性（direct_query 丢 metadata）

**现象**：`verify_query_backend.py --uri ... --report report.json` 在 pymilvus 2.6.5 上三个取数路径全部「通过」、`report.json` 给出 `recommended_backend: direct_query`；但切到 `direct_query` 后用 `vector_query_test.py` 查 `region_test` 的真实数据，`metadata` 变成 `null`，其余字段（`id`/`text`/`file_id`/`file_path`/`created_at`）完全正常；切回 `search_hydrate` 则 `metadata` 完整。

**根因**：默认「临时集合模式」验证的是脚本刚新建、刚 insert 的集合（`enable_dynamic_field` 未开启、dim=16、metadata 是简单小 dict）。生产集合 `region_test` 按 `DocumentSchemaManager.get_schema()` 建（`enable_dynamic_field=True`、dim=1024），是长期写入、可能已 seal/compact 的历史数据，metadata 含中文键与长文本。在这类数据上 Milvus 的 `query(filter="id in [...]")` 取不到 JSON 列（返回 `null`），而 `get` / `search` 正常——所以 `get` + `search` 回填的旧后端反而正确。验证结论不能跨集合/数据形态外推，脚本的 `只读模式 --collection` 才是覆盖生产集合的路径。

**处理**：
1. 立即改回 `MILVUS_QUERY_BACKEND=search_hydrate` 并重启（`.env` 只在启动时读一次）。
2. 复验：`python tools/verify_query_backend.py --uri http://<milvus-host>:19530 --collection region_test --report readonly.json`，预期 `query 可用=false`、退出码 2、`recommended_backend: search_hydrate`。
3. 代码层：
   - `DirectQueryBackend` 增加可选的 `fallback`，只对 `metadata` 为 `null` 的行用 `SearchHydrateBackend` 重新取数并打 warning；常规路径仍是一次 query。验证脚本刻意不注入 fallback，以观测裸 `query` 的行为。
   - 临时集合改为按生产 Schema 创建（`enable_dynamic_field=True`），`_row_meta` 增加中文键与长文本。
   - 只读模式新增 `query_null_metadata_ids` / `query_null_metadata_count` 与 `switch_ready` 字段；临时集合模式的结论文案改为「仅证明组合可行，切换前必须做只读复验」。
   - README 把「对目标集合跑只读模式」写成切换的硬性前置。
4. 验证（沙盒 mock，不连外部服务）：模拟「get 正常、query 返回 null metadata」的集合，`verify_readonly` 判定 `direct_query_ok=false`、退出码 2；无 fallback 时保留 null 供脚本观测，有 fallback 时只补齐缺失行，兜底失败不影响主结果，正常路径零额外往返。

## 追加：条件化 hydrate 与验证覆盖面增强

真机证据收敛：`--collection region_test` 只读模式抽样 20 条 `get_ok/query_ok/gateway_ok=true`、`query_null_metadata_count=0`；对已知 id `202606051838119546` 定向复验（切到 `direct_query` 后）`metadata` 完整、耗时 95ms。结合 `get_query_metadata_agree=true`，说明这套 pymilvus 2.6.5 + Milvus 组合上 `get` 能完整读 JSON，历史「get 反序列化不全」的 bug 不复现；之前那次 `null` 更像切换窗口期的瞬时状态。

**改动**：
1. `SearchHydrateBackend._hydrate_metadata` 改为条件化：先筛出 `metadata` 为空的行，只对这些行按 `text` 分组做 embedding + search（同 text 一次），且只在拿到有效 metadata 时覆盖；`get` 完整时退化为一次 get，零外部调用，同时摆脱 999 候选上限对正常路径的影响。日志从 warning 降为 info。
2. `tools/verify_query_backend.py` 只读模式新增 `--ids`（定向复验，跳过抽样，须配合 `--collection`）、`--sample-limit`（默认 20）、`--strata`（默认 4，按 id 数值区间分层抽样，id 为时间戳编码即覆盖不同写入批次）、`--probe-limit`（默认 200，估计范围）。不用异步客户端不支持的 `offset`，分层只用标准 filter 表达式；单层失败记入 `strata_errors` 并降级，全部失败回落到探针样本。报告新增 `target_source`、`strata`、`probe_ids`。`switch_ready` 语义明确为「取样覆盖到的行通过」，`--ids` 通过时结论文案会提示再跑分层抽样扩大覆盖面。
3. 配置口径理顺：`config.py` 的代码默认值保持 `search_hydrate`（不动，避免破坏线上正在跑的 `direct_query` 部署），README / `.env.example` 明确「部署决定写 `.env` 或 `docker run -e`，不要改代码默认值」，并把切换前置改成只读复验命令。

**验证（沙盒 mock）**：
- 条件化 hydrate：全部完整 → 1 次 get、0 次 embedding、0 次 search；部分缺失 → 2 个不同 text 各一次回填、完整行不动；无有效 text → 零外部调用；`direct_query` 的 fallback 缺失行通过一次 get 修复、不触发 search。
- 验证脚本：`--ids` 解析去重/非法值/空值；4 层抽样覆盖 4 个区间共 20 个 id；单层失败、全部失败降级；`_collect_target_ids` 三分支；`--ids` 定向复验在「get 正常 / query null」时仍判不可切换（退出码 2），全正常时 `direct_query_ok=true`；`--ids` 缺 `--collection` 在连接前被拒；新参数解析默认值正确。

## 后续（第 1 项，仍待真机验证）

对**每一个要用的集合**跑只读模式，退出码 0 且 `switch_ready=true` 后才可设置 `MILVUS_QUERY_BACKEND=direct_query`；确认稳定后可删除 `SearchHydrateBackend`、`MILVUS_HYDRATE_SEARCH_LIMIT`、`build_id_query_backend` 的分支与 fallback、验证脚本，并考虑把 `MilvusGateway` 的继承改为组合式窄接口。
