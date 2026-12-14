import sys

import requests

# 基础配置
base_url = "http://localhost:33333"
endpoint_base = "/api/v1/minio_op/buckets"
bucket_name = "z-bucket"
force = False


if __name__ == "__main__":
    if len(sys.argv) > 1:
        bucket_name = sys.argv[1]
    if len(sys.argv) > 2:
        force = sys.argv[2]
        if force.lower() == "true":
            force = True

    """测试删除存储桶 (DELETE /{bucket_name})"""
    url = f"{base_url}{endpoint_base}/{bucket_name}"

    # 构建查询参数 (force 是 Query 参数)
    params = {"force": force}

    print(f"\n--- 测试删除存储桶: {bucket_name} (force={force}) ---")
    try:
        response = requests.delete(url, params=params)
        print(f"状态码: {response.status_code}")

        if response.status_code == 200:
            result = response.json()
            print("删除请求成功!")
            print(f"响应信息: {result}")
        elif response.status_code == 400:
            print(f"请求被拒绝 (可能是桶不存在或不为空且未强制): {response.text}")
        else:
            print(f"请求失败: {response.text}")

    except Exception as e:
        print(f"发生错误: {str(e)}")
