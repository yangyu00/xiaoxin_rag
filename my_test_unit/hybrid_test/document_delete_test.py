import requests
import sys

# ================= 配置区域 =================
BASE_URL = "http://localhost:33333"
ROUTER_PREFIX = "/api/v1/hybrid_op/document_op"

# 默认测试参数 (请根据实际情况修改 file_id)
DEFAULT_FILE_ID = "20260529092730_9d5e94b4"
DEFAULT_BUCKET_NAME = "yybucket"
DEFAULT_COLLECTION_NAME = "region_test"


# ===========================================


def delete_document(file_id, bucket_name=None, collection_name=None):
    """
    执行文档删除请求 (delete_document_by_id)
    对应接口：DELETE /{file_id}?bucket_name=xxx&collection_name=xxx
    """
    url = f"{BASE_URL}{ROUTER_PREFIX}/{file_id}"

    # 构造查询参数字典 (params)
    params = {}
    if bucket_name:
        params['bucket_name'] = bucket_name
    if collection_name:
        params['collection_name'] = collection_name

    print(f"\n{'=' * 60}")
    print(f"🗑️  测试场景：删除文档 (delete_document_by_id) - [Query 模式]")
    print(f"请求 URL: {url}")
    print(f"请求方法: DELETE")

    # 构造完整的带参 URL 用于显示
    display_url = url
    if params:
        query_str = "&".join([f"{k}={v}" for k, v in params.items()])
        display_url += f"?{query_str}"

    print(f"完整请求: {display_url}")
    print(f"{'=' * 60}")

    try:
        # 使用 params 参数发送 Query String
        # 注意：这里不再使用 data 参数
        response = requests.delete(url, params=params if params else None, timeout=10)

        print(f"响应状态码：{response.status_code}")

        if response.status_code == 200:
            resp_data = response.json()
            success = resp_data.get('success', False)
            message = resp_data.get('message', '')
            deleted_minio = resp_data.get('deleted_from_minio', False)
            deleted_milvus = resp_data.get('deleted_from_milvus', False)

            if success:
                print(f"✅ [成功] 删除操作完成")
                print(f"   消息：{message}")
                print(f"   MinIO 文件已删除：{deleted_minio}")
                print(f"   Milvus 向量已删除：{deleted_milvus}")
            else:
                print(f"⚠️ [部分成功/异常] 操作返回成功状态但 success 字段为 False")
                print(f"   消息：{message}")

            return resp_data
        elif response.status_code == 404:
            print(f"❌ [失败] 未找到资源 (404 Not Found)")
            try:
                detail = response.json().get('detail', '未知错误')
                print(f"   错误详情：{detail}")
            except:
                print(f"   原始响应：{response.text}")
            return None
        elif response.status_code == 400:
            print(f"❌ [失败] 请求参数错误 (400 Bad Request)")
            try:
                detail = response.json().get('detail', '未知错误')
                print(f"   错误详情：{detail}")
            except:
                print(f"   原始响应：{response.text}")
            return None
        else:
            print(f"❌ [失败] 删除请求被拒绝 (Status: {response.status_code})")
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
    # 用法: python documents_delete_test.py [file_id] [bucket_name] [collection_name]

    args_count = len(sys.argv)

    if args_count == 1:
        # 至少应该有脚本名，如果没有额外参数
        file_id = DEFAULT_FILE_ID
        bucket_name = DEFAULT_BUCKET_NAME
        collection_name = DEFAULT_COLLECTION_NAME
        print("ℹ️  未提供参数，使用默认配置。")
        print(f"⚠️  警告：默认 file_id '{file_id}' 可能不存在，请确保传入有效的 ID。")
    else:
        file_id = sys.argv[1]
        bucket_name = sys.argv[2] if args_count > 2 else DEFAULT_BUCKET_NAME
        collection_name = sys.argv[3] if args_count > 3 else DEFAULT_COLLECTION_NAME

    print(f"\n🔧 测试配置:")
    print(f"   目标 File ID: {file_id}")
    print(f"   目标桶名：{bucket_name}")
    print(f"   目标集合：{collection_name if collection_name else '默认'}")

    # 确认提示
    confirm = input(f"\n❓ 确定要删除文件 ID 为 '{file_id}' 的数据吗？(输入 yes 继续): ")
    if confirm.lower() != 'yes':
        print("🛑 用户取消操作。")
        return

    # 执行删除
    result = delete_document(file_id, bucket_name, collection_name)

    if result is None:
        print("\n🛑 测试终止：请求失败。")
        return

    # 简单验证逻辑
    if isinstance(result, dict):
        if result.get('success'):
            print(f"\n✅ 验证通过：删除流程执行成功。")
            if result.get('deleted_from_minio') and result.get('deleted_from_milvus'):
                print("   所有关联资源均已清理。")
            else:
                print("   部分资源可能未被删除或原本不存在。")
        else:
            print(f"\n❌ 验证失败：操作报告未成功。")

    print(f"\n{'=' * 60}")
    print("🏁 测试执行完毕")
    print(f"{'=' * 60}\n")


if __name__ == "__main__":
    main()
