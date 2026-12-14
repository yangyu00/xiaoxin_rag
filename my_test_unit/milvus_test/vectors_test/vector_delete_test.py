import requests
import json
import sys
import time

# ================= 配置区域 =================
base_url = "http://localhost:33333"
router_prefix = "/api/v1/milvus_op/vectors"  # 假设向量操作的路由前缀，需与 insert 测试保持一致

# 默认测试数据
# 注意：实际使用时请替换为真实存在的 ID，或者先运行 insert 测试获取 ID
DEFAULT_COLLECTION_NAME = "region_test"
DEFAULT_REGION_NUM = "999"  # 对应分区 region999
DEFAULT_IDS = ["464566534516137426", "464566534516137427"]  # 模拟要删除的 ID 列表


# ===========================================

def run_delete_qa_test(
        ids,
        collection_name=None,
        region_num=None
):
    """
    执行 delete_qa 接口测试
    :param ids: 要删除的向量 ID 列表 (List[str])
    :param collection_name: 集合名称 (可选)
    :param region_num: 区域编号 (可选，用于指定分区)
    """
    # 构建 URL
    url = f"{base_url}{router_prefix}/delete_qa"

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
    print(f"🧪 测试场景: 删除 QA 向量数据")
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
        except json.JSONDecodeError:
            resp_data = {"raw_text": response.text}

        if response.status_code == 200:
            print("✅ [成功] 数据删除成功!")

            # 提取关键信息
            status = resp_data.get("status", "")
            message = resp_data.get("message", "")
            data = resp_data.get("data", {})

            print(f"   - 状态: {status}")
            print(f"   - 消息: {message}")
            print(f"   - 详细结果: {json.dumps(data, ensure_ascii=False, indent=2)}")

        elif response.status_code == 400:
            print("❌ [失败] 请求参数错误 (400 Bad Request)")
            detail = resp_data.get("detail", "未知错误")
            print(f"   错误详情: {detail}")
            if "empty" in str(detail).lower():
                print("   💡 提示: IDs 列表不能为空。")
            if "exist" in str(detail).lower():
                print("   💡 提示: 集合可能不存在。")

        elif response.status_code == 404:
            print("❌ [失败] 资源未找到 (404 Not Found)")
            detail = resp_data.get("detail", "未知错误")
            print(f"   错误详情: {detail}")
            print("   💡 提示: 请检查集合名称是否正确。")

        elif response.status_code == 500:
            print("💥 [错误] 服务器内部错误 (500 Internal Server Error)")
            detail = resp_data.get("detail", "未知错误")
            print(f"   错误详情: {detail}")
            print("   💡 提示: 可能是 Milvus 连接问题或 ID 格式不匹配。")

        else:
            print(f"❓ [未知] 收到未预期的状态码: {response.status_code}")
            print(f"   响应内容: {resp_data}")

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
    # 用法: python vector_delete_test.py [id1,id2,...] [collection_name] [region_num]
    # 为了简化，如果参数不足，使用默认值

    args_count = len(sys.argv) - 1

    # 处理 IDs 参数 (支持逗号分隔的字符串)
    ids_str = sys.argv[1] if args_count >= 1 else ",".join(DEFAULT_IDS)
    ids = [x.strip() for x in ids_str.split(",") if x.strip()]

    collection_name = sys.argv[2] if args_count >= 2 else DEFAULT_COLLECTION_NAME
    region_num = sys.argv[3] if args_count >= 3 else DEFAULT_REGION_NUM

    # 特殊处理：如果用户传入 "null" 或 "None" 字符串，视为不传该参数
    if collection_name in ["null", "None", ""]: collection_name = None
    if region_num in ["null", "None", ""]: region_num = None

    print(f"\n🚀 开始执行 Vector Delete QA 测试")
    print(f"待删除 IDs: {ids}")
    if collection_name: print(f"指定集合: {collection_name}")
    if region_num: print(f"指定区域: {region_num}")

    # --- 执行测试 ---
    status_code = run_delete_qa_test(
        ids=ids,
        collection_name=collection_name,
        region_num=region_num
    )

    # --- 后续建议 ---
    if status_code == 200:
        print(f"\n💡 下一步建议:")
        print(f"   1. 使用搜索接口验证刚才删除的数据是否已不可检索。")
        print(f"   2. 再次运行删除测试确认幂等性或错误处理（如果后端支持）。")

    print(f"\n{'=' * 60}")
    print("🏁 测试执行完毕")
    print(f"{'=' * 60}\n")


if __name__ == "__main__":
    main()
