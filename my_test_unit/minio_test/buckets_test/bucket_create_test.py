import sys

import requests

# 基础配置
base_url = "http://localhost:33333"
endpoint_base = "/api/v1/minio_op/buckets"
bucket_name = "z-bucket"
location = ""


if __name__ == "__main__":
    if len(sys.argv) > 1:
        bucket_name = sys.argv[1]

    """测试创建存储桶 (POST /{bucket_name})"""
    url = f"{base_url}{endpoint_base}/{bucket_name}"

    # 构建查询参数 (location 是 Query 参数)
    params = {}
    if location:
        params["location"] = location

    print(f"\n--- 测试创建存储桶: {bucket_name} ---")
    try:
        response = requests.post(url, params=params)
        print(f"状态码: {response.status_code}")

        if response.status_code in [200, 201]:
            result = response.json()
            print("创建请求成功!")
            print(f"响应信息: {result}")
        else:
            print(f"请求失败: {response.text}")

    except Exception as e:
        print(f"发生错误: {str(e)}")
