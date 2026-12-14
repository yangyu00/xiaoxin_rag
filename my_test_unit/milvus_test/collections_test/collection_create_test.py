import requests
import json
import sys

# ================= 配置区域 =================
base_url = "http://localhost:33333"
router_prefix = "/api/v1/milvus_op/collections"

# 默认测试集合名称
default_collection_name = "yyknowledge"
default_collection_description = "这是一个通过自动化测试创建的集合 (包含完整Schema)"

# 定义集合 Schema (对应后端的 CollectionCreateRequest.fields)
# 注意：这里的结构必须严格匹配后端 Pydantic 模型定义的字段名
schema_fields = [
    {
        "name": "id",
        "dtype": "INT64",  # 对应后端枚举或字符串
        "is_primary": True,
        "auto_id": True,
        # "description": "Primary ID" # 可选
    },
    {
        "name": "doc_title",
        "dtype": "VARCHAR",
        "max_length": 200,  # VARCHAR 类型通常需要 max_length
        "description": "Title of the document"
    },
    {
        "name": "content_vector",
        "dtype": "FLOAT_VECTOR",
        "dim": 1024,  # 向量维度必须指定
        "description": "Embedding vector based on BERT"
    }
]

# 定义索引参数 (对应后端的 CollectionCreateRequest.indexes)
index_params = [
    {
        "field_name": "content_vector",
        "index_type": "HNSW",
        "metric_type": "COSINE",
        "params": {
            "M": 16,
            "efConstruction": 200
        }
    }
]


# ===========================================

def build_payload(name, description):
    """
    构建符合后端 CollectionCreateRequest 模型的完整 Payload
    """
    return {
        "name": name,
        "description": description,
        "enable_dynamic_field": False,  # 根据需求设置，通常显式指定为 False 以强制 Schema 约束
        "fields": schema_fields,
        "indexes": index_params
    }


def main():
    # 解析命令行参数
    collection_name = sys.argv[1] if len(sys.argv) > 1 else default_collection_name
    collection_description = sys.argv[2] if len(sys.argv) > 2 else default_collection_description

    url = f"{base_url}{router_prefix}"
    payload = build_payload(collection_name, collection_description)

    print(f"\n{'=' * 50}")
    print(f"🚀 开始测试创建集合接口 (POST {url})")
    print(f"{'=' * 50}")
    print(f"📦 集合名称: {collection_name}")
    print(f"📝 描述: {collection_description}")
    print(f"🔢 字段数量: {len(payload['fields'])}")
    print(f"🔍 索引数量: {len(payload['indexes']) if payload['indexes'] else 0}")

    # 打印详细 Payload (调试用，生产环境可注释)
    # print(f"\n📄 请求体详情:\n{json.dumps(payload, indent=2, ensure_ascii=False)}")

    try:
        # 发送 POST 请求
        # headers = {"Content-Type": "application/json"} # requests.json 会自动设置
        response = requests.post(url, json=payload, timeout=30)  # 增加超时时间，因为创建索引可能耗时

        print(f"\n📡 响应状态码: {response.status_code}")

        # 尝试解析 JSON
        try:
            resp_data = response.json()
        except json.JSONDecodeError:
            resp_data = {"raw_text": response.text}

        # --- 状态码处理逻辑 ---

        if response.status_code == 201:
            print("\n✅ [成功] 集合创建成功! (201 Created)")
            msg = resp_data.get("message", "无消息")
            print(f"   📢 服务器消息: {msg}")

            # 简单验证
            if collection_name in str(msg) or "success" in str(msg).lower():
                print("   ✅ 验证通过：响应内容符合预期。")
            return 0

        elif response.status_code == 409:
            print("\n⚠️  [冲突] 集合已存在 (409 Conflict)")
            detail = resp_data.get("detail", "未知错误")
            print(f"   ❌ 错误详情: {detail}")
            print("   💡 建议: 请更换集合名称或先删除旧集合。")
            return 1

        elif response.status_code == 422:
            print("\n❌ [验证失败] 请求参数无效 (422 Unprocessable Entity)")
            detail = resp_data.get("detail", "未知错误")
            print(f"   ❌ 错误详情: {detail}")
            print("   💡 建议:")
            print("      1. 检查 'fields' 中是否缺少必填项 (如 dtype, dim for vector)。")
            print("      2. 检查 'dtype' 枚举值是否正确 (INT64, VARCHAR, FLOAT_VECTOR 等)。")
            print("      3. 检查 'max_length' 是否针对 VARCHAR 类型提供。")
            # 打印具体的验证错误树 (如果是 FastAPI 默认的 detail 格式)
            if isinstance(detail, list):
                for err in detail:
                    loc = err.get("loc", [])
                    m = err.get("msg", "")
                    print(f"         -> 字段 {'.'.join(map(str, loc))}: {m}")
            return 2

        elif response.status_code == 400:
            print("\n❌ [请求错误] 业务逻辑错误 (400 Bad Request)")
            detail = resp_data.get("detail", "未知错误")
            print(f"   ❌ 错误详情: {detail}")
            return 3

        elif response.status_code == 500:
            print("\n💥 [服务器错误] 内部服务异常 (500 Internal Server Error)")
            detail = resp_data.get("detail", "未知错误")
            print(f"   ❌ 错误详情: {detail}")
            print("   💡 建议: 检查后端日志，可能是 Milvus 连接失败或 Schema 定义不被底层支持。")
            return 4

        else:
            print(f"\n❓ [未知] 收到未预期的状态码: {response.status_code}")
            print(f"   📄 响应内容: {resp_data}")
            return 5

    except requests.exceptions.ConnectionError:
        print("\n💥 连接错误: 无法连接到服务器。")
        print(f"   目标地址: {url}")
        print("   💡 请确认后端服务已启动且端口正确。")
        return -1
    except requests.exceptions.Timeout:
        print("\n⏳ 请求超时: 服务器响应时间过长 (超过 30 秒)。")
        print("   💡 创建集合并构建索引可能需要时间，但如果超时，请检查网络或服务器负载。")
        return -2
    except Exception as e:
        print(f"\n❗ 发生未知异常: {type(e).__name__} - {str(e)}")
        return -3

    finally:
        print(f"\n{'=' * 50}")
        print("🏁 测试结束")
        print(f"{'=' * 50}\n")


if __name__ == "__main__":
    sys.exit(main())
