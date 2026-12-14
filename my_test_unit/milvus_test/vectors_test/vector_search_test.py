import requests
import json
import sys
import time

# ================= 配置区域 =================
base_url = "http://localhost:33333"
router_prefix = "/api/v1/milvus_op/vectors"  # 与 delete 测试保持一致的路由前缀

# 默认测试数据
DEFAULT_COLLECTION_NAME = "region_test"
DEFAULT_QUERY = "..."  # 模拟搜索问题
DEFAULT_TOP_K = 5
DEFAULT_SCORE_THRESHOLD = 0.01
DEFAULT_REGION_NUMS = ["999"]  # 对应分区 region999


# ===========================================

def run_semantic_search_test(
        query,
        top_k=None,
        score_threshold=None,
        region_nums=None,
        collection_name=None
):
    """
    执行 semantic_search 接口测试
    :param query: 搜索查询文本 (str)
    :param top_k: 返回结果数量 (int, 可选)
    :param score_threshold: 相似度阈值 (float, 可选)
    :param region_nums: 区域编号列表 (List[str], 可选)
    :param collection_name: 集合名称 (str, 可选)
    """
    # 构建 URL
    url = f"{base_url}{router_prefix}/semantic_search"

    # 构建请求体 (Payload)
    payload = {
        "query": query
    }

    # 只有当参数不为 None 时才加入 payload，以测试后端的默认值逻辑
    if top_k is not None:
        payload["top_k"] = top_k
    if score_threshold is not None:
        payload["score_threshold"] = score_threshold
    if region_nums:
        payload["region_nums"] = region_nums
    if collection_name:
        payload["collection_name"] = collection_name

    scope_desc = f"集合 '{collection_name}'" if collection_name else "默认集合"
    if region_nums:
        scope_desc += f" (分区: {[f'region{n}' for n in region_nums]})"

    print(f"\n{'=' * 60}")
    print(f"🔍 测试场景: 语义搜索 QA 向量数据")
    print(f"目标范围: {scope_desc}")
    print(f"查询内容: {query}")
    print(f"请求 URL: {url} (POST)")
    print(f"请求数据: {json.dumps(payload, ensure_ascii=False)}")
    print(f"{'=' * 60}")

    try:
        start_time = time.time()
        response = requests.post(url, json=payload, timeout=15)
        print({"raw_text": response.text})
        elapsed_time = (time.time() - start_time) * 1000

        print(f"响应状态码: {response.status_code}")
        print(f"耗时: {elapsed_time:.2f} ms")

        # 解析 JSON
        try:
            resp_data = response.json()
        except json.JSONDecodeError:
            resp_data = {"raw_text": response.text}

        if response.status_code == 200:
            print("✅ [成功] 搜索执行成功!")

            # 提取关键信息
            # 根据后端定义，成功返回的是 SearchResponseData 结构
            results = resp_data.get("results", [])
            total = resp_data.get("total", 0)
            search_time = resp_data.get("search_time_ms", 0)
            model_info = resp_data.get("embedding_model_info", {})

            print(f"   - 匹配总数: {total}")
            print(f"   - 服务端耗时: {search_time} ms")
            print(f"   - 嵌入模型: {model_info.get('model_name', 'Unknown')}")

            if results:
                print(f"\n   📋 顶部结果预览 (Top {len(results)}):")
                for i, item in enumerate(results):
                    print(f"      [{i + 1}] ID: {item.get('id')} | 分数: {item.get('similarity_score')}")
                    print(f"          内容: {item.get('text')[:50]}...")
                    print(f"          来源: {item.get('source')}")
            else:
                print("   ⚠️ 未找到匹配的结果。")

        elif response.status_code == 400:
            print("❌ [失败] 请求参数错误 (400 Bad Request)")
            detail = resp_data.get("detail", "未知错误")
            print(f"   错误详情: {detail}")
            if "empty" in str(detail).lower():
                print("   💡 提示: Query 不能为空。")
            if "threshold" in str(detail).lower():
                print("   💡 提示: 检查阈值范围是否在 0.0-1.0 之间。")

        elif response.status_code == 404:
            print("❌ [失败] 资源未找到 (404 Not Found)")
            detail = resp_data.get("detail", "未知错误")
            print(f"   错误详情: {detail}")
            print("   💡 提示: 请检查集合名称是否正确。")

        elif response.status_code == 500:
            print("💥 [错误] 服务器内部错误 (500 Internal Server Error)")
            detail = resp_data.get("detail", "未知错误")
            print(f"   错误详情: {detail}")
            print("   💡 提示: 可能是 Milvus 连接问题或 Embedding 服务不可用。")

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
    # 用法: python vector_search_test.py "查询文本" [top_k] [threshold] [region1,region2] [collection_name]

    args_count = len(sys.argv) - 1

    # 1. Query (必填，但有默认值)
    query = sys.argv[1] if args_count >= 1 else DEFAULT_QUERY

    # 2. Top K
    top_k_str = sys.argv[2] if args_count >= 2 else str(DEFAULT_TOP_K)
    try:
        top_k = int(top_k_str) if top_k_str.lower() != "null" else None
    except ValueError:
        print("⚠️ Top K 参数格式错误，使用默认值。")
        top_k = DEFAULT_TOP_K

    # 3. Score Threshold
    threshold_str = sys.argv[3] if args_count >= 3 else str(DEFAULT_SCORE_THRESHOLD)
    try:
        score_threshold = float(threshold_str) if threshold_str.lower() != "null" else None
    except ValueError:
        print("⚠️ Threshold 参数格式错误，使用默认值。")
        score_threshold = DEFAULT_SCORE_THRESHOLD

    # 4. Region Nums (逗号分隔)
    region_nums_str = sys.argv[4] if args_count >= 4 else ",".join(DEFAULT_REGION_NUMS)
    if region_nums_str.lower() in ["null", "none", ""]:
        region_nums = None
    else:
        region_nums = [x.strip() for x in region_nums_str.split(",") if x.strip()]

    # 5. Collection Name
    collection_name = sys.argv[5] if args_count >= 5 else DEFAULT_COLLECTION_NAME
    if collection_name.lower() in ["null", "none", ""]:
        collection_name = None

    print(f"\n🚀 开始执行 Vector Semantic Search 测试")
    print(f"查询语句: {query}")
    if top_k: print(f"返回数量: {top_k}")
    if score_threshold is not None: print(f"分数阈值: {score_threshold}")
    if region_nums: print(f"指定区域: {region_nums}")
    if collection_name: print(f"指定集合: {collection_name}")

    # --- 执行测试 ---
    status_code = run_semantic_search_test(
        query=query,
        top_k=top_k,
        score_threshold=score_threshold,
        region_nums=region_nums,
        collection_name=collection_name
    )

    # --- 后续建议 ---
    if status_code == 200:
        print(f"\n💡 下一步建议:")
        print(f"   1. 验证返回结果的 'similarity_score' 是否符合预期阈值。")
        print(f"   2. 检查 'text' 内容是否与查询语义相关。")
        print(f"   3. 尝试调整 'top_k' 或 'threshold' 观察结果变化。")

    print(f"\n{'=' * 60}")
    print("🏁 测试执行完毕")
    print(f"{'=' * 60}\n")


if __name__ == "__main__":
    main()
