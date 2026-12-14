import requests
import sys
import os

# ================= 配置区域 =================
BASE_URL = "http://localhost:33333"
ROUTER_PREFIX = "/api/v1/hybrid_op/document_op"

# 默认测试参数
DEFAULT_FILENAME_QUERY = "knowledge"
DEFAULT_BUCKET_NAME = "yybucket"


# ===========================================


def search_documents(filename_query, bucket_name=None):
    """
    执行文档搜索请求 (documents_search)
    对应接口：GET /documents_search?filename_query=xxx&bucket_name=xxx
    """
    url = f"{BASE_URL}{ROUTER_PREFIX}/documents_search"

    # 构造查询参数
    params = {
        'filename_query': filename_query
    }
    if bucket_name:
        params['bucket_name'] = bucket_name

    print(f"\n{'=' * 60}")
    print(f"🔍 测试场景：搜索文档 (documents_search)")
    print(f"请求 URL: {url}")
    print(f"查询参数: {params}")
    print(f"{'=' * 60}")

    try:
        # 注意：根据 document_op.py 定义，bucket_name 是 Form 参数，但在 GET 请求中通常作为 Query 参数传递
        # FastAPI 会自动处理 GET 请求中的非 Body 参数。如果接口严格限定为 Form，则需用 POST 或调整传参方式。
        # 此处按照常规 RESTful GET 搜索接口处理，使用 params 传递。
        response = requests.get(url, params=params, timeout=10)

        print(f"响应状态码：{response.status_code}")

        if response.status_code == 200:
            resp_data = response.json()
            count = resp_data.get('count', 0)
            files = resp_data.get('files', [])

            print(f"✅ [成功] 搜索完成")
            print(f"   查询关键词：{resp_data.get('query')}")
            print(f"   匹配文件数：{count}")

            if not files:
                print("   ⚠️ 未找到匹配的文件。请确认文件名包含关键词且桶名正确。")
            else:
                print(f"   📂 匹配结果列表:")
                for idx, file_info in enumerate(files):
                    print(f"      {idx + 1}. 文件名：{file_info.get('filename')}")
                    print(f"         对象路径：{file_info.get('object_name')}")
                    print(f"         文件 ID: {file_info.get('file_id')}")
                    print(f"         大小：{file_info.get('size')} bytes")

            return resp_data
        else:
            print(f"❌ [失败] 搜索请求被拒绝")
            try:
                detail = response.json().get('detail', '未知错误')
                print(f"   错误详情：{detail}")
            except:
                print(f"   原始响应：{response.text}")
            return None

    except requests.exceptions.ConnectionError:
        print("💥 连接错误：无法连接到服务器。")
        return None
    except Exception as e:
        print(f"❗ 发生异常：{str(e)}")
        return None


def main():
    # 解析命令行参数
    # 用法: python documents_search_test.py [filename_query] [bucket_name]

    args_count = len(sys.argv)

    if args_count < 2:
        filename_query = DEFAULT_FILENAME_QUERY
        bucket_name = DEFAULT_BUCKET_NAME
        print("ℹ️  未提供参数，使用默认配置。")
    else:
        filename_query = sys.argv[1]
        bucket_name = sys.argv[2] if args_count > 2 else DEFAULT_BUCKET_NAME

    print(f"\n🔧 测试配置:")
    print(f"   搜索关键词：{filename_query}")
    print(f"   目标桶名：{bucket_name}")

    # 执行搜索
    result = search_documents(filename_query, bucket_name)

    if result is None:
        print("\n🛑 测试终止：请求失败。")
        return

    # 简单验证逻辑
    if isinstance(result, dict):
        count = result.get('count', 0)
        if count > 0:
            print(f"\n✅ 验证通过：找到了 {count} 个相关文件。")
        else:
            print(f"\n⚠️ 验证提示：未找到文件，但这可能是正常的（如果没有匹配的文件）。")

    print(f"\n{'=' * 60}")
    print("🏁 测试执行完毕")
    print(f"{'=' * 60}\n")


if __name__ == "__main__":
    main()
