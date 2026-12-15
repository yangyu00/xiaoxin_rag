"""真机验证：确认 query(filter="id in [...]") 能否完整取回 JSON 字段。

用于决定 MILVUS_QUERY_BACKEND 是否可以从 search_hydrate 切到 direct_query。

前置条件：
    - 可连通的 Milvus 服务（--uri，默认取 .env / settings.MILVUS_URI）
    - 已安装 requirements.txt 中的 pymilvus（脚本直接调用生产用的 MilvusGateway）

注意：结论只对「运行本脚本时所连的那个 Milvus + pymilvus 组合 + 被验证的集合/数据」有效。
**临时集合模式验证的是刚写入的新集合，不构成对既有业务集合的切换依据**：
历史数据（开启动态字段、已 seal/compact 的 segment、含中文键/长文本的 JSON）
上 query 可能返回 null metadata，而 get / search 正常。**切换前必须对目标集合跑只读模式**。
本地 .db 形式的 Milvus Lite 可用于脚本自检（需自行 `pip install milvus-lite`），
但它不支持分区、且索引能力有限，不能作为生产切换的依据。

两种模式：
    1) 临时集合模式（默认）：自建与生产同构（含 enable_dynamic_field=True）的集合、
       插入含边界值的 JSON metadata，对比 get / query / 生产后端三种取数，最后删除临时集合。
       仅证明客户端/服务端组合可行，切换前仍需 --collection 复验。
    2) 只读模式（--collection NAME，切换的硬性前置）：不写入任何数据，
       对比 get 与 query 返回的 metadata 是否一致且非空。默认按 id 数值区间
       分层抽样（--strata 4 层，覆盖不同写入批次/segment）；--ids 可指定确切
       id 做定向复验，--sample-limit 控制各层合计条数。

退出码：0 = direct_query 验证通过；2 = 未通过（保持 search_hydrate）；
        1 = 连接/前置条件失败，无法得出结论。

示例：
    python tools/verify_query_backend.py --uri http://localhost:19530
    # 切换前必须对目标集合做只读复验（分层抽样）
    python tools/verify_query_backend.py --uri http://localhost:19530 \
        --collection region_test --sample-limit 40 --report readonly.json
    # 对已知出问题的 id 做定向复验
    python tools/verify_query_backend.py --uri http://localhost:19530 \
        --collection region_test --ids 202606051838119546 --report spot.json
"""

import argparse
import asyncio
import json
import logging
import math
import os
import sys
from typing import Any, Dict, List

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import settings  # noqa: E402
from app.core.query_backends import DirectQueryBackend, ID_QUERY_FIELDS  # noqa: E402

OUTPUT_FIELDS = ID_QUERY_FIELDS


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="验证 query 后端能否完整取回 JSON 字段")
    p.add_argument("--uri", default=settings.MILVUS_URI, help="Milvus URI")
    p.add_argument("--collection", default=None, help="只读模式：指定既有集合名，不写入数据")
    p.add_argument("--temp-collection", default=f"verify_query_backend_{os.getpid()}",
                   help="临时集合模式使用的集合名")
    p.add_argument("--keep", action="store_true", help="保留临时集合（调试用）")
    p.add_argument("--dim", type=int, default=16, help="临时集合向量维度")
    p.add_argument("--rows", type=int, default=settings.MILVUS_HYDRATE_SEARCH_LIMIT + 6,
                   help="临时集合插入行数；需 > MILVUS_HYDRATE_SEARCH_LIMIT 才能演示旧方案候选上限")
    p.add_argument("--partition", default=None, help="可选：额外验证分区限定查询")
    p.add_argument("--ids", default=None,
                   help="只读模式定向复验：逗号分隔的 id 列表，跳过抽样（须配合 --collection）")
    p.add_argument("--sample-limit", type=int, default=20,
                   help="只读模式抽样条数（默认 20；分层抽样时各层合计约为此值）")
    p.add_argument("--strata", type=int, default=4,
                   help="按 id 数值区间分层抽样的层数，覆盖不同写入批次/segment；0 或 1 = 关闭分层")
    p.add_argument("--probe-limit", type=int, default=200,
                   help="分层前用于估计 id 数值范围的探针条数")
    p.add_argument("--report", default=None, help="把结构化结论写入 JSON 文件")
    return p.parse_args()


def _metadata(value: Any) -> Any:
    """pymilvus 不同版本可能把 JSON 字段返回成 dict 或 JSON 字符串。"""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _same(a: Any, b: Any) -> bool:
    return json.dumps(_metadata(a), ensure_ascii=False, sort_keys=True, default=str) == \
        json.dumps(_metadata(b), ensure_ascii=False, sort_keys=True, default=str)


def _row_meta(i: int) -> Dict[str, Any]:
    """覆盖嵌套对象、中文键、长文本、数字、布尔、数组等真实 JSON 形态。"""
    return {
        "content": f"答案-{i}。" + "如果用户为跨账期停机，在接口数据的基础上加上业务说明。" * 20,
        "nested": {"level": i % 3, "tags": ["a", "b"]},
        "归属地域": "全省" if i % 2 else "济南",
        "一级分类": "个人业务",
        "查询sql/接口": f"接口-YYSY_{i}",
        "生效时间": 1787760000000 + i,
        "attachment_exists": i % 2 == 0,
        "empty": "",
        "count": i,
        "flag": i % 2 == 0,
    }


def _vector(i: int, dim: int) -> List[float]:
    """one-hot 向量：同余行相似度为 1，其余为 0，便于稳定复现候选上限截断。"""
    return [1.0 if j == i % dim else 0.0 for j in range(dim)]


def _parse_explicit_ids(raw: str) -> List[int]:
    """解析 --ids，去重保序；非法值直接报错，不静默丢弃。"""
    ids: List[int] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        value = int(part)  # ValueError 由 main() 统一转成退出码 1
        if value not in ids:
            ids.append(value)
    if not ids:
        raise ValueError("--ids 未提供任何有效 id")
    return ids


def _dedup(ids: List[int]) -> List[int]:
    return list(dict.fromkeys(ids))


async def _stratified_sample(client, name: str, args, report: Dict[str, Any]) -> List[int]:
    """按 id 数值区间分层抽样：id 是时间戳编码，区间等价于覆盖不同写入批次。

    不依赖异步客户端不支持的 offset，只使用标准 filter 表达式；任一层失败
    都会记录并降级，不影响其余层的结论。
    """
    probe = await client.query(
        collection_name=name, filter="", output_fields=["id"], limit=args.probe_limit,
    )
    bounds = _dedup([int(r["id"]) for r in probe if "id" in r])
    report["probe_ids"] = len(bounds)
    if len(bounds) < 2 or bounds[0] == bounds[-1]:
        report["strata"] = []
        return bounds[:args.sample_limit]

    lo, hi = min(bounds), max(bounds)
    edges = [lo + round((hi - lo) * i / args.strata) for i in range(args.strata + 1)]
    edges[-1] = hi
    per_stratum = max(1, math.ceil(args.sample_limit / args.strata))
    ids: List[int] = []
    strata_info: List[Dict[str, Any]] = []
    for i in range(args.strata):
        left, right = edges[i], edges[i + 1]
        expr = f"id >= {left} and id <= {right}"
        try:
            rows = await client.query(
                collection_name=name, filter=expr, output_fields=["id"], limit=per_stratum,
            )
        except Exception as e:
            report.setdefault("strata_errors", []).append(
                f"[{left},{right}]: {type(e).__name__}: {e}")
            continue
        got = [int(r["id"]) for r in rows if "id" in r]
        ids.extend(got)
        strata_info.append({"range": [left, right], "sampled": len(got)})
    report["strata"] = strata_info
    result = _dedup(ids)
    if not result:
        report.setdefault("strata_errors", []).append("all strata empty; falling back to probe")
        return bounds[:args.sample_limit]
    return result


async def _collect_target_ids(client, name: str, args, report: Dict[str, Any]) -> List[int]:
    """只读模式的取样入口：显式 --ids > 分层抽样 > 单批次抽样。"""
    if args.ids:
        ids = _parse_explicit_ids(args.ids)
        report["target_source"] = "explicit_ids"
        print(f"  定向复验 {len(ids)} 个 id（--ids，跳过抽样）")
        return ids
    if args.strata > 1:
        ids = await _stratified_sample(client, name, args, report)
        report["target_source"] = "stratified_sample"
        if report.get("strata"):
            print(f"  分层抽样 {args.strata} 层，共 {len(ids)} 个 id"
                  f"（探针 {report.get('probe_ids', 0)} 条）")
        else:
            print(f"  分层抽样退化为单批次抽样，共 {len(ids)} 个 id")
        return ids
    sample = await client.query(
        collection_name=name, filter="", output_fields=["id"], limit=args.sample_limit,
    )
    report["target_source"] = "plain_sample"
    return _dedup([int(r["id"]) for r in sample if "id" in r])


def _check_rows(rows: List[Dict[str, Any]], expected: Dict[int, Dict[str, Any]],
                label: str, report: Dict[str, Any]) -> bool:
    by_id = {int(r["id"]): r for r in rows if "id" in r}
    missing = sorted(set(expected) - set(by_id))
    meta_bad: List[int] = []
    for i, want in expected.items():
        row = by_id.get(i)
        if row is None:
            continue
        if not _same(row.get("metadata"), want):
            meta_bad.append(i)
    ok = not missing and not meta_bad
    report[f"{label}_ok"] = ok
    report[f"{label}_returned"] = len(rows)
    report[f"{label}_expected"] = len(expected)
    report[f"{label}_missing_ids"] = missing[:20]
    report[f"{label}_metadata_mismatch_ids"] = meta_bad[:20]
    print(f"  [{label}] 返回 {len(rows)}/{len(expected)} 条，"
          f"缺 id {len(missing)} 个，metadata 不符 {len(meta_bad)} 个 -> {'通过' if ok else '未通过'}")
    return ok


async def build_temp_collection(client, name: str, dim: int, rows: int) -> None:
    from pymilvus import CollectionSchema, FieldSchema, DataType

    schema = CollectionSchema(fields=[
        FieldSchema(name="id", dtype=DataType.INT64, is_primary=True, auto_id=False),
        FieldSchema(name="file_id", dtype=DataType.VARCHAR, max_length=255),
        FieldSchema(name="file_path", dtype=DataType.VARCHAR, max_length=500),
        FieldSchema(name="text", dtype=DataType.VARCHAR, max_length=65535),
        FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=dim),
        FieldSchema(name="metadata", dtype=DataType.JSON),
        FieldSchema(name="created_at", dtype=DataType.INT64),
    ], description="temporary collection for verify_query_backend.py",
       enable_dynamic_field=True)  # 与 DocumentSchemaManager.get_schema() 一致

    try:
        index_params = client.prepare_index_params()
        index_params.add_index(
            field_name="embedding", index_type="HNSW", metric_type="COSINE",
            params={"M": 16, "efConstruction": 200},
        )
    except Exception as e:
        print(f"  (prepare_index_params 不可用，改用 IndexParams: {e})")
        from pymilvus.milvus_client.index import IndexParams
        index_params = IndexParams()
        index_params.add_index(
            field_name="embedding", index_type="HNSW", metric_type="COSINE",
            params={"M": 16, "efConstruction": 200},
        )

    try:
        await client.create_collection(collection_name=name, schema=schema, index_params=index_params)
    except Exception as e:
        # 部分形态不支持异步等待建索引的 RPC；
        # 注意集合此刻可能已建成功，只是索引等待失败，不能盲目重建。
        print(f"  (带 index_params 建集合失败，降级处理: {type(e).__name__}: {str(e)[:120]})")
        if not await client.has_collection(collection_name=name):
            await client.create_collection(collection_name=name, schema=schema)
        try:
            await client.create_index(collection_name=name, index_params=index_params)
        except Exception as e2:
            print(f"  (单独建索引也失败，search 演示可能不可用: {type(e2).__name__})")

    data = [{
        "id": i,
        "file_id": f"f{i}",
        "file_path": "no file",
        "text": f"问题-{i}",
        "embedding": _vector(i, dim),
        "metadata": _row_meta(i),
        "created_at": 1700000000000 + i,
    } for i in range(1, rows + 1)]
    # 分批插入，避免单批过大
    for start in range(0, len(data), 200):
        await client.insert(collection_name=name, data=data[start:start + 200])
    try:
        await client.load_collection(collection_name=name)
    except Exception as e:
        print(f"  (load_collection 提示: {e})")
    # 等增量数据可见
    await asyncio.sleep(1.0)


async def verify_temp(client, backend, args, report: Dict[str, Any]) -> None:
    name = args.temp_collection
    if await client.has_collection(collection_name=name):
        raise RuntimeError(f"临时集合 {name} 已存在，请换 --temp-collection，避免误删数据")

    print(f"创建临时集合 {name}（dim={args.dim}, rows={args.rows}）并插入边界 JSON 数据 ...")
    await build_temp_collection(client, name, args.dim, args.rows)
    all_ids = list(range(1, args.rows + 1))

    # 1) 演示 search_hydrate 候选上限：用第 1 行的向量搜
    from app.constants import build_search_params
    limit = settings.MILVUS_HYDRATE_SEARCH_LIMIT
    missing_by_search: List[int] = []
    try:
        hits = await client.search(
            collection_name=name,
            data=[_vector(1, args.dim)],
            filter="",
            limit=limit,
            output_fields=["id", "metadata"],
            search_params=build_search_params(limit),
        )
        hit_ids = {int(h["id"]) for h in (hits[0] if hits else [])}
        missing_by_search = sorted(set(all_ids) - hit_ids)
        report["search_hydrate_limit"] = limit
        report["search_hydrate_hits"] = len(hit_ids)
        report["search_hydrate_missed_ids"] = missing_by_search[:20]
        report["search_hydrate_missed_count"] = len(missing_by_search)
        print(f"  [search limit={limit}] 命中 {len(hit_ids)} 条，漏掉 {len(missing_by_search)} 个 id "
              f"（样例 {missing_by_search[:5]}）——这些正是 SearchHydrateBackend 会静默回填为空的记录")
    except Exception as e:
        report["search_hydrate_error"] = f"{type(e).__name__}: {e}"
        print(f"  [search limit={limit}] 不可用（不影响 get/query 主结论）: {type(e).__name__}: {str(e)[:120]}")

    # 2) 挑一组含「被候选上限截断」的 id 做 get vs query 对比
    targets = sorted(set(all_ids[:3] + missing_by_search[:3] + all_ids[-3:]))
    expected = {i: _row_meta(i) for i in targets}
    report["target_ids"] = targets
    int_ids = ", ".join(str(i) for i in targets)

    print("对比三种取数方式的 metadata 完整性：")
    get_rows = await client.get(collection_name=name, ids=targets, output_fields=OUTPUT_FIELDS)
    get_ok = _check_rows(get_rows, expected, "get", report)

    query_rows = await client.query(
        collection_name=name, filter=f"id in [{int_ids}]", output_fields=OUTPUT_FIELDS,
    )
    query_ok = _check_rows(query_rows, expected, "query", report)

    # 3) 走生产代码路径（DirectQueryBackend）
    prod_rows = await backend.fetch(ids=[str(i) for i in targets], collection=name, partition=None)
    prod_ok = _check_rows(prod_rows, expected, "gateway", report)

    report["get_ok"] = get_ok
    report["direct_query_ok"] = query_ok and prod_ok

    if args.partition:
        await verify_partition(client, backend, args, report, name)


async def verify_partition(client, backend, args, report: Dict[str, Any], collection: str) -> None:
    """验证 direct_query 的分区限定与原 get_qa_by_ids 的 region_num 语义一致。"""
    dim = args.dim
    pid = args.partition
    try:
        if not await client.has_partition(collection_name=collection, partition_name=pid):
            await client.create_partition(collection_name=collection, partition_name=pid)
        base = args.rows
        part_ids = [base + 1, base + 2]
        await client.insert(collection_name=collection, partition_name=pid, data=[{
            "id": i, "file_id": f"p{i}", "file_path": "no file", "text": f"分区问题-{i}",
            "embedding": _vector(i, dim), "metadata": _row_meta(i), "created_at": 1700000000000 + i,
        } for i in part_ids])
        await asyncio.sleep(1.0)
        rows = await backend.fetch(
            ids=[str(i) for i in part_ids], collection=collection, partition=pid,
        )
        ok = {int(r["id"]) for r in rows} == set(part_ids) and all(
            _same(next(r for r in rows if int(r["id"]) == i).get("metadata"), _row_meta(i))
            for i in part_ids
        )
        report["partition_ok"] = ok
        report["partition_returned_ids"] = [int(r["id"]) for r in rows]
        print(f"  [partition {pid}] 返回 {len(rows)} 条，限定与 metadata -> {'通过' if ok else '未通过'}")
    except Exception as e:
        report["partition_ok"] = False
        report["partition_error"] = str(e)
        print(f"  [partition {pid}] 验证异常（不影响主结论）: {e}")


async def verify_readonly(client, backend, args, report: Dict[str, Any]) -> None:
    """只读模式：抽样既有集合的 id，对比 get 与 query 的 metadata 是否一致且非空。"""
    name = args.collection
    ids = await _collect_target_ids(client, name, args, report)
    if not ids:
        raise RuntimeError(f"集合 {name} 取样为空，无法判断；请改用 --ids 或临时集合模式")
    report["target_ids"] = ids

    get_rows = await client.get(collection_name=name, ids=ids, output_fields=OUTPUT_FIELDS)
    query_rows = await client.query(
        collection_name=name,
        filter=f"id in [{', '.join(str(i) for i in ids)}]",
        output_fields=OUTPUT_FIELDS,
    )
    prod_rows = await backend.fetch(ids=[str(i) for i in ids], collection=name, partition=None)

    def nonempty_usable(rows: List[Dict[str, Any]]) -> bool:
        if {int(r["id"]) for r in rows if "id" in r} != set(ids):
            return False
        return all(isinstance(_metadata(r.get("metadata")), dict) and _metadata(r.get("metadata"))
                   for r in rows)

    get_ok, query_ok, prod_ok = nonempty_usable(get_rows), nonempty_usable(query_rows), nonempty_usable(prod_rows)

    def null_metadata_ids(rows: List[Dict[str, Any]]) -> List[int]:
        return [int(r["id"]) for r in rows if "id" in r and not _metadata(r.get("metadata"))]

    report["query_null_metadata_ids"] = null_metadata_ids(query_rows)[:20]
    report["query_null_metadata_count"] = len(null_metadata_ids(query_rows))
    report["gateway_null_metadata_ids"] = null_metadata_ids(prod_rows)[:20]
    report["gateway_null_metadata_count"] = len(null_metadata_ids(prod_rows))
    agree = all(
        _same(next((r for r in query_rows if int(r.get("id", -1)) == i), {}).get("metadata"),
              r.get("metadata"))
        for i, r in ((int(x["id"]), x) for x in get_rows)
    ) if get_rows and query_rows else False

    report["get_ok"] = get_ok
    report["query_ok"] = query_ok
    report["gateway_ok"] = prod_ok
    report["get_query_metadata_agree"] = agree
    report["direct_query_ok"] = query_ok and prod_ok and (agree or not get_ok)
    print(f"  取样 {len(ids)} 条（{report['target_source']}）：get 可用={get_ok}，"
          f"query 可用={query_ok}，生产网关可用={prod_ok}，两者 metadata 一致={agree}")
    if report["query_null_metadata_count"]:
        print(f"  ⚠ query 有 {report['query_null_metadata_count']} 条返回 null metadata"
              f"（样例 id: {report['query_null_metadata_ids'][:5]}）——"
              f"这个集合不能切 direct_query")


async def run(args: argparse.Namespace) -> int:
    from app.core.milvus_client import MilvusGateway

    # pymilvus 在 import 时会重设自己的 logger 级别，需在导入之后压制
    logging.getLogger("pymilvus").setLevel(logging.CRITICAL)
    if args.ids and not args.collection:
        raise ValueError("--ids 需要同时指定 --collection，才能定位目标集合")
    settings.MILVUS_URI = args.uri
    gateway = MilvusGateway()
    client = gateway  # MilvusGateway 继承 AsyncMilvusClient，可直接调用 SDK 方法
    # 刻意不注入 fallback：验证要观测裸 query 的真实行为，兜底会掩盖 null metadata
    backend = DirectQueryBackend(gateway)
    report: Dict[str, Any] = {
        "uri": args.uri,
        "mode": "readonly" if args.collection else "temp",
        "collection": args.collection or args.temp_collection,
        "pymilvus_version": None,
        "switch_ready": False,
    }
    try:
        import pymilvus
        report["pymilvus_version"] = getattr(pymilvus, "__version__", "unknown")
    except Exception:
        pass

    created = False
    try:
        print(f"连接 {args.uri}（pymilvus {report['pymilvus_version']}）...")
        cols = await client.list_collections()
        print(f"  连通，现有集合 {len(cols)} 个")

        if args.collection:
            if args.collection not in cols:
                raise RuntimeError(f"集合 {args.collection} 不存在")
            await verify_readonly(client, backend, args, report)
        else:
            created = True
            await verify_temp(client, backend, args, report)

        ok = bool(report.get("direct_query_ok"))
        report["recommended_backend"] = "direct_query" if ok else "search_hydrate"
        report["switch_ready"] = bool(ok and args.collection)
        print("\n结论：")
        print(f"  验证模式: {report['mode']}（集合: {report['collection']}"
              f"，取样: {report.get('target_source', 'temp_collection')}）")
        print(f"  get 完整取回 JSON：{'是' if report.get('get_ok') else '否'}")
        print(f"  query(filter=id in [...]) 完整取回 JSON（含生产后端）：{'是' if ok else '否'}")
        if ok and args.collection is None:
            print("  ⚠ 临时集合模式只能证明客户端/服务端组合可行，不能外推到既有业务集合。")
            print("    => 切换前必须执行只读模式复验：")
            print(f"       python tools/verify_query_backend.py --uri {args.uri} "
                  f"--collection <目标集合> --report readonly.json")
            print("    复验通过（退出码 0 且 switch_ready=true）后才可设置 "
                  "MILVUS_QUERY_BACKEND=direct_query。")
        elif ok:
            print("  => 目标集合只读复验通过，可设置 MILVUS_QUERY_BACKEND=direct_query；"
                  "确认稳定后再删除 SearchHydrateBackend 与 fallback 分支。")
            if report.get("target_source") == "explicit_ids":
                print("    ⚠ --ids 只覆盖指定 id，建议再跑一次分层抽样扩大覆盖面：")
                print(f"       python tools/verify_query_backend.py --uri {args.uri} "
                      f"--collection {args.collection} --sample-limit 40")
        else:
            print("  => 保持 MILVUS_QUERY_BACKEND=search_hydrate（当前默认值）；"
                  "不要切换，先核对 Milvus / pymilvus 版本与集合数据形态。")
        if args.report:
            with open(args.report, "w", encoding="utf-8") as f:
                json.dump(report, f, ensure_ascii=False, indent=2)
            print(f"  报告已写入 {args.report}")
        return 0 if ok else 2
    finally:
        if created and not args.keep:
            try:
                await client.drop_collection(collection_name=args.temp_collection)
                print(f"  已清理临时集合 {args.temp_collection}")
            except Exception as e:
                print(f"  清理临时集合失败（请手动删除）：{e}")
        await client.close()


def main() -> int:
    args = parse_args()
    # pymilvus 会对预期内的降级/重试打印整段 traceback，压低它以保持结论可读
    logging.getLogger("pymilvus").setLevel(logging.CRITICAL)
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        print("已中断", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"验证无法完成：{type(e).__name__}: {e}", file=sys.stderr)
        print("请确认 Milvus 可达、pymilvus 版本与集合加载状态；"
              "脚本不会据此推荐切换后端。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
