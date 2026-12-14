# 文件名：vector_query_test.py
import requests
import json
import sys
import time

# ================= 配置区域 =================
base_url = "http://localhost:33333"
router_prefix = "/api/v1/milvus_op/vectors"

# 默认测试数据
# 注意：请确保这些 ID 在你的测试集合中真实存在
DEFAULT_COLLECTION_NAME = "region_test"
DEFAULT_REGION_NUM = "999"
# 模拟要查询的 ID 列表 (请替换为真实存在的 ID)
# DEFAULT_IDS = ["202606050902142407"]
DEFAULT_IDS = ["202607200736552783"]



# ===========================================

def run_query_by_ids_test(ids, collection_name=None, region_num=None):
    """
    执行 query_by_ids 接口测试
    :param ids: 要查询的向量 ID 列表 (List[str])
    :param collection_mathe: 集合名称 (可选)
    :param region_num: 区域编号 (可选，用于指定分区)
    """
    # 构建 URL (假设新增的接口名为 /query_by_ids)
    url = f"{base_url}{router_prefix}/query_by_ids"

    # 构建请求体 (Payload)
    payload = {
        "ids": ids
    }

    # 只有当参数不为 None 时才加入 payload，以测试后端的默认值逻辑
    if collection_name:
        payload["collection_name"] = collection_name
    if region_num:
        payload["region_num"] = region_num

    scope_desc = f"集合 '{collection_name}'" if collection_name else "默认集合"
    if region_num:
        scope_desc += f" (分区: region{region_num})"

    print(f"\n{'=' * 60}")
    print(f"🧪 测试场景: 根据 IDs 查询向量数据")
    print(f"目标范围: {scope_desc}")
    print(f"请求 URL: {url} (POST)")
    print(f"请求数据: {json.dumps(payload, ensure_ascii=False)}")
    print(f"{'=' * 60}")

    try:
        start_time = time.time()
        response = requests.post(url, json=payload, timeout=15)
        elapsed_time = (time.time() - start_time) * 1000

        print(f"响应状态码: {response.status_code}")
        print(f"耗时: {elapsed_time:.2f} ms")

        # 解析 JSON
        try:
            resp_data = response.json()
            print({"raw_text": response.text})
        except json.JSONDecodeError:
            resp_data = {"raw_text": response.text}

        if response.status_code == 200:
            print("✅ [成功] 数据查询成功!")
            status = resp_data.get("status", "")
            message = resp_data.get("message", "")
            data = resp_data.get("data", [])
            count = resp_data.get("count", 0)

            print(f" - 状态: {status}")
            print(f" - 消息: {message}")
            print(f" - 查询到数量: {count}")

            # 只打印前 2 条数据预览，避免输出过长
            preview_data = data[:2] if isinstance(data, list) else data
            print(f" - 数据预览: {json.dumps(preview_data, ensure_ascii=False, indent=2)}")

            if len(data) > 2:
                print(f" ... 还有 {len(data) - 2} 条数据未显示")

        elif response.status_code == 400:
            print("❌ [失败] 请求参数错误 (400 Bad Request)")
            detail = resp_data.get("detail", "未知错误")
            print(f" 错误详情: {detail}")
            if "empty" in str(detail).lower():
                print(" 💡 提示: IDs 列表不能为空。")
            if "exist" in str(detail).lower():
                print(" 💡 提示: 集合可能不存在。")

        elif response.status_code == 404:
            print("❌ [失败] 资源未找到 (404 Not Found)")
            detail = resp_data.get("detail", "未知错误")
            print(f" 错误详情: {detail}")
            print(" 💡 提示: 请检查集合名称或分区是否存在。")

        elif response.status_code == 500:
            print("💥 [错误] 服务器内部错误 (500 Internal Server Error)")
            detail = resp_data.get("detail", "未知错误")
            print(f" 错误详情: {detail}")
            print(" 💡 提示: 可能是 Milvus 连接问题、ID 格式不匹配或字段不存在。")

        else:
            print(f"❓ [未知] 收到未预期的状态码: {response.status_code}")
            print(f" 响应内容: {resp_data}")

        return response.status_code

    except requests.exceptions.ConnectionError:
        print("💥 连接错误: 无法连接到服务器，请检查服务是否启动。")
        return None
    except requests.exceptions.Timeout:
        print("⏳ 请求超时: 服务器处理时间过长 (>15s)。")
        return None
    except Exception as e:
        print(f"❗ 发生未知异常: {str(e)}")
        return None


def main():
    # 解析命令行参数
    # 用法: python vector_query_test.py [id1,id2,...] [collection_name] [region_num]
    args_count = len(sys.argv) - 1

    # 处理 IDs 参数 (支持逗号分隔的字符串)
    ids_str = sys.argv[1] if args_count >= 1 else ",".join(DEFAULT_IDS)
    ids = [x.strip() for x in ids_str.split(",") if x.strip()]

    collection_name = sys.argv[2] if args_count >= 2 else DEFAULT_COLLECTION_NAME
    region_num = sys.argv[3] if args_count >= 3 else DEFAULT_REGION_NUM

    # 特殊处理：如果用户传入 "null" 或 "None" 字符串，视为不传该参数
    if collection_name in ["null", "None", ""]:
        collection_name = None
    if region_num in ["null", "None", ""]:
        region_num = None

    print(f"\n🚀 开始执行 Vector Query 测试")
    print(f"待查询 IDs: {ids}")
    if collection_name:
        print(f"指定集合: {collection_name}")
    if region_num:
        print(f"指定区域: {region_num}")

    # --- 执行测试 ---
    status_code = run_query_by_ids_test(
        ids=ids,
        collection_name=collection_name,
        region_num=region_num
    )

    # --- 后续建议 ---
    if status_code == 200:
        print(f"\n💡 下一步建议:")
        print(f" 1. 检查返回的数据内容是否与预期一致。")
        print(f" 2. 尝试使用不存在的 ID 测试接口的容错性。")

    print(f"\n{'=' * 60}")
    print("🏁 测试执行完毕")
    print(f"{'=' * 60}\n")


if __name__ == "__main__":
    main()
