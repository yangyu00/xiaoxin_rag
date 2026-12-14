import requests
import sys
import time
import os

# ================= 配置区域 =================
BASE_URL = "http://localhost:33333"
ROUTER_PREFIX = "/api/v1/hybrid_op/document_op"

# 默认测试文件 (请确保该文件存在于当前目录或提供绝对路径)
DEFAULT_FILE_PATH = "knowledge.xlsx"
DEFAULT_DESCRIPTION = "自动化测试上传文件"
DEFAULT_TAGS = "test,automation,excel"
DEFAULT_COLLECTION_NAME = "region_test"
# 【新增】默认分区名和桶名 (根据实际业务需求可设为 None 或默认值)
DEFAULT_PARTITION_NAME = "region999"
DEFAULT_BUCKET_NAME = "yybucket"

# 轮询配置
POLL_INTERVAL = 0.2  # 秒
MAX_POLL_ATTEMPTS = 30


# ===========================================


def upload_excel_file(file_path, description, tags, collection_name, partition_name=None, bucket_name=None):
    """
    执行 Excel 文件上传请求
    【修正】增加了 partition_name 和 bucket_name 参数
    """
    if not os.path.exists(file_path):
        print(f"❌ 错误：文件 '{file_path}' 不存在。")
        return None

    url = f"{BASE_URL}{ROUTER_PREFIX}/document_upload"

    print(f"\n{'=' * 60}")
    print(f"🚀 测试场景：上传 Excel 文件")
    print(f"请求 URL: {url}")
    print(f"文件路径: {file_path}")
    print(f"描述：{description}")
    print(f"标签：{tags}")
    print(f"目标集合：{collection_name}")
    print(f"目标分区：{partition_name}")
    print(f"目标桶名：{bucket_name}")
    print(f"{'=' * 60}")

    try:
        with open(file_path, 'rb') as f:
            files = {'file': (
                os.path.basename(file_path), f, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')}

            # 【修正】构造 data 字典，包含新增的两个参数
            # 注意：如果参数为 None，Form 表单通常会忽略或传空字符串，视 FastAPI 具体配置而定
            # 这里显式传入，若为 None 则不加入 data 字典或者传 None (requests 会处理)
            data = {
                'description': description,
                'tags': tags,
                'collection_name': collection_name
            }

            if partition_name is not None:
                data['partition_name'] = partition_name
            if bucket_name is not None:
                data['bucket_name'] = bucket_name

            response = requests.post(url, files=files, data=data, timeout=30)

        print(f"响应状态码：{response.status_code}")

        if response.status_code == 202:  # Accepted
            resp_data = response.json()
            file_id = resp_data.get('file_id')
            print(f"✅ [成功] 文件已接收，任务 ID: {file_id}")
            print(f"   初始状态：{resp_data.get('status')}")
            print(f"   消息：{resp_data.get('message')}")
            return file_id
        else:
            print(f"❌ [失败] 上传请求被拒绝")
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


def check_task_status(file_id):
    """
    查询特定任务的处理状态
    """
    url = f"{BASE_URL}{ROUTER_PREFIX}/status/{file_id}"

    try:
        response = requests.get(url, timeout=10)
        if response.status_code == 200:
            return response.json()
        elif response.status_code == 404:
            return {"error": "Task not found"}
        else:
            return {"error": f"HTTP {response.status_code}", "detail": response.text}
    except Exception as e:
        return {"error": str(e)}


def poll_task_status(file_id):
    """
    轮询任务状态直到完成或失败
    """
    print(f"\n{'=' * 60}")
    print(f"⏳ 开始轮询任务状态 (ID: {file_id})")
    print(f"轮询间隔：{POLL_INTERVAL}s, 最大尝试次数：{MAX_POLL_ATTEMPTS}")
    print(f"{'=' * 60}")

    for i in range(MAX_POLL_ATTEMPTS):
        status_data = check_task_status(file_id)

        error_val = status_data.get("error")
        # 只有当 error 存在，且不为 None，且不为 "Task not found" 时，才视为真实错误
        if error_val is not None and error_val != "Task not found":
            print(f"❌ 查询状态时出错：{status_data}")
            return None

        current_status = status_data.get('status', 'unknown')
        progress = status_data.get('progress', 0)
        message = status_data.get('message', '')

        print(f"[{i + 1}/{MAX_POLL_ATTEMPTS}] 状态：{current_status.upper()} | 进度：{progress}% | 消息：{message}")

        if current_status == 'completed':
            print("\n✅ [完成] 任务处理成功!")
            result = status_data.get('result', {})
            print(f"   处理行数：{result.get('rows_processed', 'N/A')}")
            print(f"   创建向量数：{result.get('vectors_created', 'N/A')}")
            print(f"   存储路径：{result.get('minio_path', 'N/A')}")
            return status_data

        elif current_status == 'failed':
            print("\n💥 [失败] 任务处理失败!")
            error_msg = status_data.get('error', '未知错误')
            print(f"   错误信息：{error_msg}")
            return status_data

        elif current_status == 'processing':
            time.sleep(POLL_INTERVAL)
        else:
            # pending 或其他状态
            time.sleep(POLL_INTERVAL)

    print(f"\n⚠️ [超时] 等待任务完成超时 ({MAX_POLL_ATTEMPTS * POLL_INTERVAL}秒)")
    return None


def list_recent_tasks(limit=5):
    """
    列出最近的任务
    """
    url = f"{BASE_URL}{ROUTER_PREFIX}/tasks?limit={limit}"
    print(f"\n{'=' * 60}")
    print(f"📋 获取最近 {limit} 个任务列表")
    print(f"{'=' * 60}")

    try:
        response = requests.get(url, timeout=10)
        if response.status_code == 200:
            data = response.json()
            tasks = data.get('tasks', [])
            print(f"总任务数：{data.get('total')}")
            if not tasks:
                print("   (无任务记录)")
                return

            for idx, task in enumerate(tasks):
                print(
                    f"   {idx + 1}. ID: {task['file_id']} | 文件：{task['filename']} | 状态：{task['status']} | 进度：{task['progress']}%")
        else:
            print(f"❌ 获取列表失败：{response.status_code}")
    except Exception as e:
        print(f"❗ 异常：{str(e)}")


def main():
    # 解析命令行参数
    # 用法: python excel_upload_test.py [file_path] [description] [tags] [collection_name] [partition_name] [bucket_name]

    args_count = len(sys.argv)

    if args_count < 2:
        file_path = DEFAULT_FILE_PATH
        description = DEFAULT_DESCRIPTION
        tags = DEFAULT_TAGS
        collection_name = DEFAULT_COLLECTION_NAME
        partition_name = DEFAULT_PARTITION_NAME
        bucket_name = DEFAULT_BUCKET_NAME
        print("ℹ️  未提供参数，使用默认配置。")
    else:
        file_path = sys.argv[1]
        description = sys.argv[2] if args_count > 2 else DEFAULT_DESCRIPTION
        tags = sys.argv[3] if args_count > 3 else DEFAULT_TAGS
        collection_name = sys.argv[4] if args_count > 4 else DEFAULT_COLLECTION_NAME
        # 【修正】解析新增的参数
        partition_name = sys.argv[5] if args_count > 5 else DEFAULT_PARTITION_NAME
        bucket_name = sys.argv[6] if args_count > 6 else DEFAULT_BUCKET_NAME

    print(f"\n🔧 测试配置:")
    print(f"   文件：{file_path}")
    print(f"   集合：{collection_name}")
    print(f"   分区：{partition_name}")
    print(f"   桶名：{bucket_name}")

    # 1. 执行上传
    # 【修正】调用时传入新增参数
    file_id = upload_excel_file(file_path, description, tags, collection_name, partition_name, bucket_name)

    if not file_id:
        print("\n🛑 测试终止：上传失败。")
        return

    # 2. 轮询状态
    final_status = poll_task_status(file_id)

    # 3. 列出最近任务 (可选验证)
    list_recent_tasks(limit=3)

    print(f"\n{'=' * 60}")
    print("🏁 测试执行完毕")
    print(f"{'=' * 60}\n")


if __name__ == "__main__":
    main()

