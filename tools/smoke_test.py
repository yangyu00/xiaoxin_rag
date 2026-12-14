"""接口冒烟测试 CLI（替代原先 27 个重复的 requests 脚本）。

用法：
    python tools/smoke_test.py --list
    python tools/smoke_test.py <场景名> [key=value ...] [--base-url URL]

场景名对应原 my_test_unit 下的脚本名（去掉 _test 后缀、下划线转连字符），
所有请求都经过同一个 Client，输出格式统一。删除类场景会二次确认。
"""

import argparse
import json
import os
import sys
import time

import requests

BASE_URL = "http://localhost:33333"
API = "/api/v1"
SAMPLES = os.path.join(os.path.dirname(__file__), "samples")

# name -> (method, path, 简短说明)
SCENARIOS = {
    # --- hybrid ---
    "excel-upload": ("POST", f"{API}/hybrid_op/document_op/document_upload", "上传 Excel 并轮询任务状态"),
    "documents-search": ("GET", f"{API}/hybrid_op/document_op/documents_search", "按文件名模糊检索 MinIO 归档"),
    "document-delete": ("DELETE", f"{API}/hybrid_op/document_op/{{file_id}}", "按 file_id 联动删除文件与向量"),
    # --- milvus collections ---
    "collection-create": ("POST", f"{API}/milvus_op/collections/", "自定义 Schema 动态建集合"),
    "collection-data-query": ("POST", f"{API}/milvus_op/collections/{{collection_name}}/query", "分页查询集合数据"),
    "collection-delete": ("DELETE", f"{API}/milvus_op/collections/{{collection_name}}", "删除集合或分区"),
    "collection-status": ("GET", f"{API}/milvus_op/collections/{{collection_name}}/stats", "集合/分区统计"),
    "collections-list": ("GET", f"{API}/milvus_op/collections/", "列举所有集合"),
    "partitions-list": ("GET", f"{API}/milvus_op/collections/{{collection_name}}/partitions", "列举分区"),
    # --- milvus vectors ---
    "vector-insert": ("POST", f"{API}/milvus_op/vectors/insert_qa", "插入单条 QA"),
    "vector-search": ("POST", f"{API}/milvus_op/vectors/semantic_search", "语义检索"),
    "vector-query": ("POST", f"{API}/milvus_op/vectors/query_by_ids", "按 ID 查询"),
    "vector-update": ("POST", f"{API}/milvus_op/vectors/update_qa", "按 ID 更新 QA"),
    "vector-delete": ("POST", f"{API}/milvus_op/vectors/delete_qa", "按 ID 列表删除"),
    # --- minio buckets ---
    "bucket-create": ("POST", f"{API}/minio_op/buckets/{{bucket_name}}", "创建存储桶"),
    "bucket-delete": ("DELETE", f"{API}/minio_op/buckets/{{bucket_name}}", "删除存储桶"),
    "bucket-ensure": ("PUT", f"{API}/minio_op/buckets/{{bucket_name}}/ensure", "确保存储桶存在"),
    "bucket-exists": ("GET", f"{API}/minio_op/buckets/{{bucket_name}}/exists", "检查存储桶存在性"),
    "buckets-list": ("GET", f"{API}/minio_op/buckets/", "列举存储桶详情"),
    "buckets-names-list": ("GET", f"{API}/minio_op/buckets/names", "列举存储桶名称"),
    # --- minio files ---
    "file-upload": ("POST", f"{API}/minio_op/files/upload", "上传单个文件"),
    "file-upload-multiple": ("POST", f"{API}/minio_op/files/upload-multiple", "批量上传文件"),
    "file-download": ("POST", f"{API}/minio_op/files/download", "流式下载文件"),
    "file-info-get": ("POST", f"{API}/minio_op/files/info", "查询文件信息"),
    "file-delete": ("POST", f"{API}/minio_op/files/delete", "删除文件"),
    "file-presigned-url": ("POST", f"{API}/minio_op/files/presigned-url", "生成预签名 URL"),
    "files-list": ("GET", f"{API}/minio_op/files/", "列举文件"),
}

DEFAULTS = {
    "bucket_name": "z-bucket",
    "collection_name": "region_test",
    "partition_name": "region999",
    "region_num": "999",
    "filename": "uploaded_files/demo/test00.xlsx",
    "filename_query": "knowledge",
    "query": "超长期未竣工宽带无法撤单",
    "top_k": "5",
    "score_threshold": "0.01",
    "page": "1",
    "page_size": "100",
    "expires": "3600",
    "description": "自动化测试上传文件",
    "tags": "test,automation,excel",
    "answer": "前往设置页面点击忘记密码。",
}


class Client:
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    def request(self, method: str, path: str, **kwargs):
        url = self.base_url + path
        print(f"\n{'=' * 60}\n{method} {url}\n{'=' * 60}")
        try:
            response = requests.request(method, url, timeout=30, **kwargs)
        except requests.exceptions.ConnectionError:
            print("💥 连接错误：无法连接到服务器。")
            return None
        except requests.exceptions.Timeout:
            print("⏳ 请求超时。")
            return None
        print(f"状态码: {response.status_code}")
        try:
            print(json.dumps(response.json(), ensure_ascii=False, indent=2))
        except ValueError:
            print(response.text[:2000])
        return response


def overrides(items):
    result = DEFAULTS.copy()
    explicit = set()
    for item in items:
        if "=" not in item:
            raise SystemExit(f"参数需为 key=value 形式: {item}")
        key, value = item.split("=", 1)
        result[key] = value
        explicit.add(key)
    return result, explicit


def sample(name):
    return os.path.join(SAMPLES, name)


def multipart(path, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"):
    if not os.path.exists(path):
        raise SystemExit(f"❌ 样例文件不存在: {path}")
    return {"file": (os.path.basename(path), open(path, "rb"), content_type)}


def confirm(message):
    return input(f"⚠️  {message} [y/N] ").strip().lower() == "y"


def build(name, opts, explicit, client):
    """返回 (path, kwargs)；某些场景在此直接完成多步流程并返回 None。"""
    method, path, _ = SCENARIOS[name]
    if "{file_id}" in path and "file_id" not in explicit:
        raise SystemExit("该场景需要显式参数 file_id=<任务ID>")
    path = path.format(**opts)
    kwargs = {}

    if name == "excel-upload":
        files = multipart(opts.get("file", sample("knowledge.xlsx")))
        data = {
            "description": opts["description"],
            "tags": opts["tags"],
            "collection_name": opts["collection_name"],
            "partition_name": opts["partition_name"],
            "bucket_name": opts.get("bucket_name", "yybucket"),
        }
        response = client.request(method, path, files=files, data=data)
        if not response or response.status_code != 202:
            return None
        file_id = response.json()["file_id"]
        status_path = f"{API}/hybrid_op/document_op/status/{file_id}"
        for attempt in range(30):
            status = client.request("GET", status_path)
            if not status or status.status_code != 200:
                return None
            body = status.json()
            print(f"[{attempt + 1}/30] {body.get('status')} | {body.get('progress')}% | {body.get('message')}")
            if body.get("status") in ("completed", "failed"):
                break
            time.sleep(0.2)
        client.request("GET", f"{API}/hybrid_op/document_op/tasks?limit=3")
        return None

    if name == "document-delete":
        if not confirm(f"将删除 MinIO 文件与 Milvus 向量 (file_id={opts['file_id']})，确认？"):
            print("已取消")
            return None
        kwargs["params"] = {k: opts[k] for k in ("collection_name", "bucket_name") if k in explicit}
        return path, kwargs

    if name == "file-upload":
        kwargs["files"] = multipart(opts.get("file", sample("test00.xlsx")))
        kwargs["params"] = {"filename": opts.get("object_name", opts["filename"])}
    elif name == "file-upload-multiple":
        kwargs["files"] = [
            ("files", (os.path.basename(p), open(p, "rb"), "application/octet-stream"))
            for p in opts.get("files", ";".join([
                sample("upload/test01.xlsx"), sample("upload/test02.xlsx"), sample("upload/test03.xlsx")
            ])).split(";")
        ]
    elif name in ("file-download", "file-info-get", "file-delete"):
        kwargs["json"] = {"filename": opts["filename"]}
        if "bucket" in opts:
            kwargs["json"]["bucket"] = opts["bucket"]
    elif name == "file-presigned-url":
        kwargs["json"] = {"filename": opts["filename"], "expires": int(opts["expires"])}
    elif name == "files-list":
        kwargs["params"] = {k: opts[k] for k in ("prefix", "recursive", "bucket") if k in explicit}
    elif name == "collection-create":
        kwargs["json"] = {
            "name": opts.get("name", "yyknowledge"),
            "description": opts.get("description", "demo"),
            "enable_dynamic_field": False,
            "fields": [
                {"name": "id", "dtype": "INT64", "is_primary": True, "auto_id": True},
                {"name": "doc_title", "dtype": "VARCHAR", "max_length": 200},
                {"name": "content_vector", "dtype": "FLOAT_VECTOR", "dim": 1024},
            ],
            "indexes": [{"field_name": "content_vector", "index_type": "HNSW",
                         "metric_type": "COSINE", "params": {"M": 16, "efConstruction": 200}}],
        }
    elif name == "collection-data-query":
        kwargs["json"] = {"page": int(opts["page"]), "page_size": int(opts["page_size"]),
                          "output_fields": ["id", "text", "metadata"], "expr": opts.get("expr", "")}
    elif name in ("collection-delete", "collection-status"):
        allowed = ("partition_name", "force") if name == "collection-delete" else ("partition_name",)
        kwargs["params"] = {k: opts[k] for k in allowed if k in explicit}
    elif name == "vector-insert":
        kwargs["json"] = {"query": opts["query"], "answer": opts["answer"],
                          "region_num": opts["region_num"], "collection_name": opts["collection_name"]}
        if opts.get("metadata"):
            kwargs["json"]["metadata"] = opts["metadata"]
        if opts.get("id"):
            kwargs["json"]["id"] = opts["id"]
    elif name == "vector-search":
        kwargs["json"] = {"query": opts["query"], "top_k": int(opts["top_k"]),
                          "score_threshold": float(opts["score_threshold"]),
                          "region_nums": opts.get("region_nums", "999").split(","),
                          "collection_name": opts["collection_name"]}
    elif name in ("vector-query", "vector-delete"):
        body = {"ids": opts.get("ids", "").split(","), "collection_name": opts["collection_name"]}
        if opts.get("region_num"):
            body["region_num"] = opts["region_num"]
        kwargs["json"] = body
    elif name == "vector-update":
        kwargs["json"] = {"id": opts.get("id", ""), "query": opts["query"],
                          "answer": opts["answer"], "collection_name": opts["collection_name"]}
    elif name == "bucket-create":
        kwargs["params"] = {"location": opts["location"]} if opts.get("location") else {}
    elif name == "bucket-delete":
        kwargs["params"] = {"force": opts.get("force", "false")}
    elif name == "documents-search":
        kwargs["params"] = {"filename_query": opts["filename_query"]}

    return path, kwargs


def main():
    parser = argparse.ArgumentParser(description="xiaoxin_rag 接口冒烟测试")
    parser.add_argument("scene", nargs="?", help="场景名，见 --list")
    parser.add_argument("params", nargs="*", help="覆盖参数 key=value")
    parser.add_argument("--base-url", default=BASE_URL)
    parser.add_argument("--list", action="store_true", help="列出全部场景")
    args = parser.parse_args()

    if args.list or not args.scene:
        for name, (method, path, note) in SCENARIOS.items():
            print(f"{name:24} {method:7} {path:70} {note}")
        return
    if args.scene not in SCENARIOS:
        raise SystemExit(f"未知场景: {args.scene}，用 --list 查看")

    method, _, _ = SCENARIOS[args.scene]
    opts, explicit = overrides(args.params)
    client = Client(args.base_url)
    built = build(args.scene, opts, explicit, client)
    if built:
        path, kwargs = built
        response = client.request(method, path, **kwargs)
        if args.scene == "file-download" and response is not None and response.status_code == 200:
            out = opts.get("out", "downloaded_file")
            with open(out, "wb") as f:
                f.write(response.content)
            print(f"已保存: {out}")


if __name__ == "__main__":
    main()
