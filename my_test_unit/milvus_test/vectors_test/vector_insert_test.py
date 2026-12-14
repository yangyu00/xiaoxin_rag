import requests
import json
import sys
import time

# ================= 配置区域 =================
base_url = "http://localhost:33333"
router_prefix = "/api/v1/milvus_op/vectors"

# 默认测试数据
DEFAULT_COLLECTION_NAME = "region_test"
DEFAULT_REGION_NUM = "999"
DEFAULT_QUERY = "测试动态字段"
DEFAULT_ANSWER = "您可以前往设置页面，点击忘记密码，按照邮件指引进行重置。"
DEFAULT_METADATA = '{"source": "test_script", "version": "1.0"}'


# ===========================================

def run_insert_qa_test(
        query,
        answer,
        collection_name=None,
        region_num=None,
        metadata_str=None
):
    """
    执行 insert_qa 接口测试
    :param query: 问题文本
    :param answer: 回答文本
    :param collection_name: 集合名称 (可选)
    :param region_num: 区域编号 (可选，用于生成分区名)
    :param metadata_str: JSON 格式的元数据字符串 (可选)
    """
    # 构建 URL
    url = f"{base_url}{router_prefix}/insert_qa"

    # 构建请求体 (Payload)
    payload = {
        "query": query,
        "answer": answer
    }

    # 只有当参数不为 None 时才加入 payload，以测试后端的默认值逻辑
    if collection_name:
        payload["collection_name"] = collection_name
    if region_num:
        payload["region_num"] = region_num
    if metadata_str:
        payload["metadata"] = metadata_str

    scope_desc = f"集合 '{collection_name}'" if collection_name else "默认集合"
    if region_num:
        scope_desc += f" (分区: region{region_num})"

    print(f"\n{'=' * 60}")
    print(f"🧪 测试场景: 插入 QA 向量数据")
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
            print("✅ [成功] 数据插入成功!")

            # 提取关键信息
            ids = resp_data.get("ids", [])
            count = resp_data.get("count", 0)
            message = resp_data.get("message", "")

            print(f"   - 消息: {message}")
            print(f"   - 插入数量: {count}")
            print(f"   - 生成的 ID(s): {ids}")

            if not ids:
                print("   ⚠️ 警告: 返回成功但未获取到 ID 列表")

        elif response.status_code == 400:
            print("❌ [失败] 请求参数错误 (400 Bad Request)")
            detail = resp_data.get("detail", "未知错误")
            print(f"   错误详情: {detail}")
            if "JSON" in str(detail):
                print("   💡 提示: 请检查 metadata 字段是否为合法的 JSON 对象字符串。")
            if "Embedding" in str(detail):
                print("   💡 提示: 嵌入服务可能不可用或输入文本过长。")

        elif response.status_code == 404:
            print("❌ [失败] 资源未找到 (404 Not Found)")
            detail = resp_data.get("detail", "未知错误")
            print(f"   错误详情: {detail}")
            print("   💡 提示: 请检查集合名称是否正确，或集合是否已创建。")

        elif response.status_code == 500:
            print("💥 [错误] 服务器内部错误 (500 Internal Server Error)")
            detail = resp_data.get("detail", "未知错误")
            print(f"   错误详情: {detail}")
            print("   💡 提示: 可能是 Milvus 连接问题或数据库 Schema 不匹配。")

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
    # 用法: python vector_insert_test.py [query] [answer] [collection_name] [region_num] [metadata_json]
    # 为了简化，如果参数不足，使用默认值

    args_count = len(sys.argv) - 1

    query = sys.argv[1] if args_count >= 1 else DEFAULT_QUERY
    answer = sys.argv[2] if args_count >= 2 else DEFAULT_ANSWER
    collection_name = sys.argv[3] if args_count >= 3 else DEFAULT_COLLECTION_NAME
    region_num = sys.argv[4] if args_count >= 4 else DEFAULT_REGION_NUM
    metadata_str = sys.argv[5] if args_count >= 5 else DEFAULT_METADATA

    # 特殊处理：如果用户传入 "null" 或 "None" 字符串，视为不传该参数
    if collection_name in ["null", "None", ""]: collection_name = None
    if region_num in ["null", "None", ""]: region_num = None
    if metadata_str in ["null", "None", ""]: metadata_str = None

    print(f"\n🚀 开始执行 Vector Insert QA 测试")
    print(f"问题: {query[:30]}...")
    print(f"回答: {answer[:30]}...")
    if collection_name: print(f"指定集合: {collection_name}")
    if region_num: print(f"指定区域: {region_num}")
    if metadata_str: print(f"元数据: {metadata_str}")

    # --- 执行测试 ---
    status_code = run_insert_qa_test(
        query=query,
        answer=answer,
        collection_name=collection_name,
        region_num=region_num,
        metadata_str=metadata_str
    )

    # --- 后续建议 ---
    if status_code == 200:
        print(f"\n💡 下一步建议:")
        print(f"   1. 使用搜索接口验证刚才插入的数据是否可被检索。")
        print(f"   2. 使用 delete 接口测试清理数据 (如果需要)。")

    print(f"\n{'=' * 60}")
    print("🏁 测试执行完毕")
    print(f"{'=' * 60}\n")


if __name__ == "__main__":
    main()
