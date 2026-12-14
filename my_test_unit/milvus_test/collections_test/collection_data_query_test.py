import requests
import json
import sys

# ================= 配置区域 =================
base_url = "http://localhost:33333"
router_prefix = "/api/v1/milvus_op/collections"

# 默认测试目标
DEFAULT_COLLECTION_NAME = "region_test"
DEFAULT_PARTITION_NAME = None  # 默认为空，表示查询整个集合
DEFAULT_PAGE = 1
DEFAULT_PAGE_SIZE = 10
DEFAULT_OUTPUT_FIELDS = ["id", "text", "metadata"]  # 默认返回字段
DEFAULT_EXPR = ""  # 默认不过滤


# ===========================================

def run_query_test(
        collection_name,
        partition_name=None,
        page=1,
        page_size=10,
        output_fields=None,
        expr=""
):
    """
    执行分页查询测试
    :param collection_name: 集合名称
    :param partition_name: 分区名称 (可选)
    :param page: 页码
    :param page_size: 每页条数
    :param output_fields: 需要返回的字段列表
    :param expr: 过滤表达式
    """
    # 构建 URL
    url = f"{base_url}{router_prefix}/{collection_name}/query"

    # 构建请求体 (POST 请求)
    payload = {
        "partition_name": partition_name,
        "page": page,
        "page_size": page_size,
        "output_fields": output_fields,
        "expr": expr
    }

    # 清理 None 值 (可选，视后端是否严格校验而定，这里保留 None 让后端处理或 pydantic 处理)
    # 为了模拟真实请求，我们直接发送 pydantic 允许的格式

    scope_desc = f"分区 '{partition_name}'" if partition_name else "整个集合"
    expr_desc = f" (过滤条件: {expr})" if expr else ""

    print(f"\n{'=' * 60}")
    print(f"🧪 测试场景: 分页查询 {scope_desc} 的数据{expr_desc}")
    print(f"请求 URL: {url}")
    print(f"请求参数:")
    print(f"   - Page: {page}")
    print(f"   - Page Size: {page_size}")
    print(f"   - Output Fields: {output_fields}")
    if partition_name:
        print(f"   - Partition: {partition_name}")
    if expr:
        print(f"   - Expr: {expr}")
    print(f"{'=' * 60}")

    try:
        # 发送 POST 请求
        response = requests.post(url, json=payload, timeout=15)
        print(f"响应状态码: {response.status_code}")

        # 解析 JSON
        try:
            resp_data = response.json()
        except json.JSONDecodeError:
            resp_data = {"raw_text": response.text}

        if response.status_code == 200:
            print("✅ [成功] 查询执行成功!")

            data_list = resp_data.get("data", [])
            total_count = resp_data.get("total_count")
            has_next = resp_data.get("has_next")
            current_page = resp_data.get("page")
            page_size_ret = resp_data.get("page_size")

            print(f"\n📊 查询结果摘要:")
            print(f"   - 当前页码: {current_page}")
            print(f"   - 每页条数: {page_size_ret}")
            print(f"   - 返回条数: {len(data_list)}")
            print(f"   - 总条数 (估算): {total_count if total_count is not None else '未知'}")
            print(f"   - 是否有下一页: {has_next}")

            if data_list:
                print(f"\n📄 前 3 条数据预览:")
                for i, item in enumerate(data_list[:3]):
                    # 简单格式化输出，避免大文本刷屏
                    display_item = {}
                    for k, v in item.items():
                        if isinstance(v, str) and len(v) > 50:
                            display_item[k] = v[:50] + "..."
                        else:
                            display_item[k] = v
                    print(f"   [{i + 1}] {json.dumps(display_item, ensure_ascii=False)}")
            else:
                print("\n⚠️ 未找到任何数据。")

            # 如果需要调试，可以取消下面这行的注释查看完整JSON
            # print(f"\n   - 完整原始数据:\n{json.dumps(resp_data, indent=4, ensure_ascii=False)}")

        elif response.status_code == 400:
            print("❌ [失败] 请求参数错误 (400 Bad Request)")
            detail = resp_data.get("detail", "未知错误")
            print(f"   错误详情: {detail}")
            print("   💡 提示: 请检查集合名、分区名、页码或过滤表达式语法是否正确。")

        elif response.status_code == 404:
            print("❌ [失败] 资源未找到 (404 Not Found)")
            detail = resp_data.get("detail", "未知错误")
            print(f"   错误详情: {detail}")
            print("   💡 提示: 集合或分区可能不存在。")

        elif response.status_code == 500:
            print("💥 [错误] 服务器内部错误 (500 Internal Server Error)")
            detail = resp_data.get("detail", "未知错误")
            print(f"   错误详情: {detail}")

        else:
            print(f"❓ [未知] 收到未预期的状态码: {response.status_code}")
            print(f"   响应内容: {resp_data}")

        return response.status_code

    except requests.exceptions.ConnectionError:
        print("💥 连接错误: 无法连接到服务器，请检查服务是否启动。")
        return None
    except requests.exceptions.Timeout:
        print("⏳ 请求超时: 服务器响应时间过长。")
        return None
    except Exception as e:
        print(f"❗ 发生未知异常: {str(e)}")
        return None


def main():
    # 解析命令行参数
    # 用法:
    # 1. 基本查询: python collection_query_test.py [collection_name]
    # 2. 指定分区: python collection_query_test.py [collection_name] [partition_name]
    # 3. 指定页码和大小: python collection_query_test.py [collection_name] [partition_name] [page] [page_size]
    # 4. 带过滤条件: python collection_query_test.py [collection_name] [partition_name] [page] [page_size] [expr]

    if len(sys.argv) < 2:
        collection_name = DEFAULT_COLLECTION_NAME
        partition_name = DEFAULT_PARTITION_NAME
        page = DEFAULT_PAGE
        page_size = DEFAULT_PAGE_SIZE
        expr = DEFAULT_EXPR
    else:
        collection_name = sys.argv[1]
        partition_name = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] != "None" else DEFAULT_PARTITION_NAME

        # 尝试解析数字参数
        try:
            page = int(sys.argv[3]) if len(sys.argv) > 3 else DEFAULT_PAGE
        except ValueError:
            print("⚠️ 页码参数无效，使用默认值。")
            page = DEFAULT_PAGE

        try:
            page_size = int(sys.argv[4]) if len(sys.argv) > 4 else DEFAULT_PAGE_SIZE
        except ValueError:
            print("⚠️ 每页条数参数无效，使用默认值。")
            page_size = DEFAULT_PAGE_SIZE

        expr = sys.argv[5] if len(sys.argv) > 5 else DEFAULT_EXPR

    print(f"\n🚀 开始执行 Milvus 分页查询测试")
    print(f"目标集合: {collection_name}")
    if partition_name:
        print(f"目标分区: {partition_name}")
    else:
        print("操作类型: 查询集合整体数据")
    print(f"查询配置: Page={page}, PageSize={page_size}")
    if expr:
        print(f"过滤表达式: {expr}")

    # --- 执行测试 ---
    run_query_test(
        collection_name=collection_name,
        partition_name=partition_name,
        page=page,
        page_size=page_size,
        output_fields=DEFAULT_OUTPUT_FIELDS,
        expr=expr
    )

    print(f"\n{'=' * 60}")
    print("🏁 测试执行完毕")
    print(f"{'=' * 60}\n")

    if len(sys.argv) < 6:
        print("💡 提示: 您可以提供更多参数来定制查询。")
        print("   用法: python collection_query_test.py [集合名] [分区名(可选)] [页码] [每页条数] [过滤表达式]")
        print("   示例: python collection_query_test.py my_col part_1 2 20 \"file_id == '123'\"")


if __name__ == "__main__":
    main()
