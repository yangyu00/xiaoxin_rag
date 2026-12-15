"""真机验证：确认 query(filter="id in [...]") 能否完整取回 JSON 字段。

用于决定 MILVUS_QUERY_BACKEND 是否可以从 search_hydrate 切到 direct_query。

前置条件：
    - 可连通的 Milvus 服务（--uri，默认取 .env / settings.MILVUS_URI）
    - 已安装 requirements.txt 中的 pymilvus（脚本直接调用生产用的 MilvusGateway）

注意：结论只对「运行本脚本时所连的那个 Milvus + pymilvus 组合」有效，
请在与生产一致的环境里跑。本地 .db 形式的 Milvus Lite 可用于脚本自检
（需自行 `pip install milvus-lite`），但它不支持分区、且索引能力有限，
不能作为生产切换的依据。

两种模式：
    1) 临时集合模式（默认，推荐）：自建与生产同构的集合、插入含边界值的 JSON
       metadata，跑完对比 get / query / 生产网关（MilvusGateway.query_by_filter）三种取数，最后删除临时集合。
    2) 只读模式（--collection NAME）：不写入任何数据，从既有集合抽样 id，
       对比 get 与 query 返回的 metadata 是否一致且非空。

退出码：0 = direct_query 验证通过；2 = 未通过（保持 search_hydrate）；
        1 = 连接/前置条件失败，无法得出结论。

示例：
    python tools/verify_query_backend.py --uri http://localhost:19530
    python tools/verify_query_backend.py --collection region_test --report report.json
"""

import argparse
import asyncio
import json
import logging
import os
import sys
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import settings  # noqa: E402

OUTPUT_FIELDS = ["id", "file_id", "file_path", "text", "metadata", "created_at"]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="验证 query 后端能否完整取回 JSON 字段")
    p.add_argument("--uri", default=settings.MILVUS_URI, help="Milvus URI")
    p.add_argument("--collection", default=None, help="只读模式：指定既有集合名，不写入数据")
    p.add_argument("--temp-collection", default=f"verify_query_backend_{os.getpid()}",
                   help="临时集合模式使用的集合名")
    p.add_argument("--keep", action="store_true", help="保留临时集合（调试用）")
    p.add_argument("--dim", type=int, default=16, help="临时集合向量维度")
    p.add_argument("--rows", type=int, default=1005,
                   help="临时集合插入行数；需 > 999 才能验证旧方案候选上限")
    p.add_argument("--partition", default=None, help="可选：额外验证分区限定查询")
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
    """覆盖嵌套对象、空字符串、数字、布尔、数组等 JSON 边界值。"""
    return {
        "content": f"答案-{i}",
        "nested": {"level": i % 3, "tags": ["a", "b"]},
        "empty": "",
        "count": i,
        "flag": i % 2 == 0,
    }


def _vector(i: int, dim: int) -> List[float]:
    """one-hot 向量：同余行相似度为 1，其余为 0，便于稳定复现 999 截断。"""
    return [1.0 if j == i % dim else 0.0 for j in range(dim)]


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
    ], description="temporary collection for verify_query_backend.py")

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


async def verify_temp(client, gateway, args, report: Dict[str, Any]) -> None:
    name = args.temp_collection
    if await client.has_collection(collection_name=name):
        raise RuntimeError(f"临时集合 {name} 已存在，请换 --temp-collection，避免误删数据")

    print(f"创建临时集合 {name}（dim={args.dim}, rows={args.rows}）并插入边界 JSON 数据 ...")
    await build_temp_collection(client, name, args.dim, args.rows)
    all_ids = list(range(1, args.rows + 1))

    # 1) 演示 999 候选上限：用第 1 行的向量搜，limit=999
    from app.constants import build_search_params
    missing_by_search: List[int] = []
    try:
        hits = await client.search(
            collection_name=name,
            data=[_vector(1, args.dim)],
            filter="",
            limit=999,
            output_fields=["id", "metadata"],
            search_params=build_search_params(999),
        )
        hit_ids = {int(h["id"]) for h in (hits[0] if hits else [])}
        missing_by_search = sorted(set(all_ids) - hit_ids)
        report["search_limit_999"] = len(hit_ids)
        report["search_999_missed_ids"] = missing_by_search[:20]
        report["search_999_missed_count"] = len(missing_by_search)
        print(f"  [search limit=999] 命中 {len(hit_ids)} 条，漏掉 {len(missing_by_search)} 个 id "
              f"（样例 {missing_by_search[:5]}）——这些正是 _hydrate_metadata 会静默回填为空的记录")
    except Exception as e:
        report["search_999_error"] = f"{type(e).__name__}: {e}"
        print(f"  [search limit=999] 不可用（不影响 get/query 主结论）: {type(e).__name__}: {str(e)[:120]}")

    # 2) 挑一组含「被 999 截断」的 id 做 get vs query 对比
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

    # 3) 走生产代码路径（MilvusGateway.query_by_filter）
    prod_rows = await gateway.query_by_filter(collection_name=name, ids=[str(i) for i in targets])
    prod_ok = _check_rows(prod_rows, expected, "gateway", report)

    report["get_ok"] = get_ok
    report["direct_query_ok"] = query_ok and prod_ok

    if args.partition:
        await verify_partition(client, gateway, args, report, name)


async def verify_partition(client, gateway, args, report: Dict[str, Any], collection: str) -> None:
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
        rows = await gateway.query_by_filter(
            collection_name=collection, ids=[str(i) for i in part_ids], partition_name=pid,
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


async def verify_readonly(client, gateway, args, report: Dict[str, Any]) -> None:
    """只读模式：抽样既有集合的 id，对比 get 与 query 的 metadata 是否一致且非空。"""
    name = args.collection
    sample = await client.query(
        collection_name=name, filter="", output_fields=["id", "metadata"], limit=20,
    )
    if not sample:
        raise RuntimeError(f"集合 {name} 抽样为空，无法判断；请改用临时集合模式")
    ids = [int(r["id"]) for r in sample]
    report["target_ids"] = ids

    get_rows = await client.get(collection_name=name, ids=ids, output_fields=OUTPUT_FIELDS)
    query_rows = await client.query(
        collection_name=name,
        filter=f"id in [{', '.join(str(i) for i in ids)}]",
        output_fields=OUTPUT_FIELDS,
    )
    prod_rows = await gateway.query_by_filter(collection_name=name, ids=[str(i) for i in ids])

    def nonempty_usable(rows: List[Dict[str, Any]]) -> bool:
        if {int(r["id"]) for r in rows if "id" in r} != set(ids):
            return False
        return all(isinstance(_metadata(r.get("metadata")), dict) and _metadata(r.get("metadata"))
                   for r in rows)

    get_ok, query_ok, prod_ok = nonempty_usable(get_rows), nonempty_usable(query_rows), nonempty_usable(prod_rows)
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
    print(f"  抽样 {len(ids)} 条：get 可用={get_ok}，query 可用={query_ok}，"
          f"生产网关可用={prod_ok}，两者 metadata 一致={agree}")


async def run(args: argparse.Namespace) -> int:
    from app.core.milvus_client import MilvusGateway

    # pymilvus 在 import 时会重设自己的 logger 级别，需在导入之后压制
    logging.getLogger("pymilvus").setLevel(logging.CRITICAL)
    settings.MILVUS_URI = args.uri
    gateway = MilvusGateway()
    client = gateway  # MilvusGateway 继承 AsyncMilvusClient，可直接调用 SDK 方法
    report: Dict[str, Any] = {
        "uri": args.uri,
        "mode": "readonly" if args.collection else "temp",
        "collection": args.collection or args.temp_collection,
        "pymilvus_version": None,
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
            await verify_readonly(client, gateway, args, report)
        else:
            created = True
            await verify_temp(client, gateway, args, report)

        ok = bool(report.get("direct_query_ok"))
        report["recommended_backend"] = "direct_query" if ok else "search_hydrate"
        print("\n结论：")
        print(f"  get 完整取回 JSON：{'是' if report.get('get_ok') else '否'}")
        print(f"  query(filter=id in [...]) 完整取回 JSON（含生产网关）：{'是' if ok else '否'}")
        if ok:
            print("  => 可设置 MILVUS_QUERY_BACKEND=direct_query，"
                  "并在确认稳定后删除 VectorService._hydrate_metadata 及 search_hydrate 分支。")
        else:
            print("  => 保持 MILVUS_QUERY_BACKEND=search_hydrate（当前默认值），"
                  "先升级/核对 Milvus 与 pymilvus 版本后再验证。")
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
