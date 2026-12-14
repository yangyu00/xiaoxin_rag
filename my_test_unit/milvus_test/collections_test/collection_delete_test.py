import requests
import json
import sys

# ================= 配置区域 =================
base_url = "http://localhost:33333"
router_prefix = "/api/v1/milvus_op/collections"

# 默认测试目标
DEFAULT_COLLECTION_NAME = "region_test"
DEFAULT_FORCE_FLAG = True


# ===========================================

def run_test_case(description, url, params=None, expected_status_codes=None):
    """
    通用测试执行函数
    :param description: 测试用例描述
    :param url: 请求URL
    :param params: 查询参数字典
    :param expected_status_codes: 预期的状态码列表
    """
    print(f"\n{'=' * 60}")
    print(f"🧪 测试用例: {description}")
    print(f"请求 URL: {url}")
    print(f"查询参数: {params}")
    print(f"{'=' * 60}")

    if expected_status_codes is None:
        expected_status_codes = [200, 400, 404, 500]

    try:
        response = requests.delete(url, params=params, timeout=10)
        print(f"响应状态码: {response.status_code} (预期: {expected_status_codes})")

        # 尝试解析 JSON 响应
        try:
            resp_data = response.json()
        except json.JSONDecodeError:
            resp_data = {"raw_text": response.text}

        # 状态码判断
        if response.status_code in expected_status_codes:
            status_icon = "✅" if response.status_code == 200 else "⚠️" if response.status_code in [400, 404] else "💥"
            print(f"{status_icon} 结果符合预期范围。")

            # 详细输出
            if response.status_code == 200:
                msg = resp_data.get("message", "无消息")
                print(f"   📝 服务器消息: {msg}")
            elif response.status_code in [400, 404]:
                detail = resp_data.get("detail", "未知错误")
                print(f"   ❌ 错误详情: {detail}")
                if "loaded" in str(detail).lower() and not (params and params.get("force")):
                    print("   💡 提示: 集合可能处于加载状态，请尝试设置 force=True。")
            elif response.status_code == 500:
                detail = resp_data.get("detail", "未知错误")
                print(f"   💥 服务器内部错误: {detail}")
        else:
            print(f"❓ [警告] 收到未预期的状态码: {response.status_code}")

        return response.status_code, resp_data

    except requests.exceptions.ConnectionError:
        print("💥 连接错误: 无法连接到服务器，请检查服务是否启动。")
        return None, None
    except requests.exceptions.Timeout:
        print("⏳ 请求超时: 服务器响应时间过长。")
        return None, None
    except Exception as e:
        print(f"❗ 发生未知异常: {str(e)}")
        return None, None


def main():
    # 解析命令行参数
    collection_name = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_COLLECTION_NAME
    force_flag = DEFAULT_FORCE_FLAG
    partition_name = None

    # 解析 force 参数
    if len(sys.argv) > 2:
        force_arg = sys.argv[2]
        if isinstance(force_arg, str) and force_arg.lower() == 'true':
            force_flag = True
        elif isinstance(force_arg, bool):
            force_flag = force_arg

    # 解析 partition_name 参数 (可选)
    if len(sys.argv) > 3:
        partition_name = sys.argv[3]

    print(f"\n🚀 开始执行 Milvus 集合/分区删除测试")
    print(f"目标集合: {collection_name}")
    print(f"Force 模式: {force_flag}")
    if partition_name:
        print(f"目标分区: {partition_name}")
    else:
        print("操作类型: 删除整个集合")

    if partition_name:
        url_partition = f"{base_url}{router_prefix}/{collection_name}"
        params_partition = {
            "partition_name": partition_name,
            "force": force_flag
        }

        run_test_case(
            description=f"删除特定分区 '{partition_name}'",
            url=url_partition,
            params=params_partition
        )
    else:
        url_collection = f"{base_url}{router_prefix}/{collection_name}"
        params_collection = {
            "force": force_flag  # 确保 force 参数传进去
        }
        run_test_case(
            description=f"删除整个集合 '{collection_name}'",
            url=url_collection,
            params=params_collection
        )

        print("\n💡 提示: 如需测试分区删除，请提供第三个参数作为分区名。")
        print(f"   用法示例: python collection_delete_test.py {collection_name} true my_partition")

    print(f"\n{'=' * 60}")
    print("🏁 测试执行完毕")
    print(f"{'=' * 60}\n")


if __name__ == "__main__":
    main()
