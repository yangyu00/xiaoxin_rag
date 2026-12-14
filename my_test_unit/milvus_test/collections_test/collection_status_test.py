import requests
import json
import sys

# ================= 配置区域 =================
base_url = "http://localhost:33333"
router_prefix = "/api/v1/milvus_op/collections"

# 默认测试目标
DEFAULT_COLLECTION_NAME = "region_test"
DEFAULT_PARTITION_NAME = None  # 默认为空，表示查询集合统计


# ===========================================

def format_bytes(size):
    """辅助函数：将字节数转换为人类可读格式"""
    if size is None or not isinstance(size, (int, float)):
        return "N/A"
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if size < 1024.0:
            return f"{size:.2f} {unit}"
        size /= 1024.0
    return f"{size:.2f} PB"


def run_status_test(collection_name, partition_name=None):
    """
    执行统计信息测试
    :param collection_name: 集合名称
    :param partition_name: 分区名称 (可选)
    """
    # 构建 URL
    url = f"{base_url}{router_prefix}/{collection_name}/stats"

    # 构建查询参数
    params = {}
    if partition_name:
        params["partition_name"] = partition_name

    scope_desc = f"分区 '{partition_name}'" if partition_name else "整个集合"

    print(f"\n{'=' * 60}")
    print(f"🧪 测试场景: 获取 {scope_desc} 的统计信息")
    print(f"请求 URL: {url}")
    print(f"查询参数: {params if params else '无'}")
    print(f"{'=' * 60}")

    try:
        response = requests.get(url, params=params, timeout=10)
        print(f"响应状态码: {response.status_code}")

        # 解析 JSON
        try:
            resp_data = response.json()
        except json.JSONDecodeError:
            resp_data = {"raw_text": response.text}

        if response.status_code == 200:
            print("✅ [成功] 获取统计信息成功!")
            print("\n📊 详细统计:")

            # 动态提取关键指标，兼容不同返回结构
            row_count = resp_data.get("row_count", "N/A")
            print(f"   - 行数 (Row Count): {row_count}")

            data_size = resp_data.get("data_size", 0)
            print(f"   - 数据大小 (Data Size): {format_bytes(data_size)}")

            # 打印其他可能存在的字段 (如 index_size, memory_usage 等)
            excluded_keys = {"row_count", "data_size", "collection_name", "partition_name"}
            extra_info = {k: v for k, v in resp_data.items() if k not in excluded_keys}

            if extra_info:
                print("   - 其他信息:")
                for k, v in extra_info.items():
                    print(f"      * {k}: {v}")

            # 如果需要调试，可以取消下面这行的注释查看完整JSON
            # print(f"   - 完整原始数据:\n{json.dumps(resp_data, indent=4, ensure_ascii=False)}")

        elif response.status_code == 404:
            print("❌ [失败] 资源未找到 (404 Not Found)")
            detail = resp_data.get("detail", "未知错误")
            print(f"   错误详情: {detail}")
            if partition_name:
                print("   💡 提示: 请检查分区名是否正确，或该分区是否已被删除。")
            else:
                print("   💡 提示: 请检查集合名是否正确。")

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
    # 用法: python collection_status_test.py [collection_name] [partition_name]
    collection_name = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_COLLECTION_NAME
    partition_name = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_PARTITION_NAME

    print(f"\n🚀 开始执行 Milvus 统计信息测试")
    print(f"目标集合: {collection_name}")
    if partition_name:
        print(f"目标分区: {partition_name}")
    else:
        print("操作类型: 查询集合整体统计 (未指定分区)")

    # --- 测试用例 1: 查询集合/分区统计 ---
    run_status_test(collection_name, partition_name)

    # --- 测试用例 2: 如果未指定分区，建议用户测试分区 ---
    if not partition_name:
        print(f"\n💡 提示: 如需测试特定分区的统计信息，请提供第二个参数。")
        print(f"   用法示例: python collection_status_test.py {collection_name} my_partition_name")

    print(f"\n{'=' * 60}")
    print("🏁 测试执行完毕")
    print(f"{'=' * 60}\n")


if __name__ == "__main__":
    main()
