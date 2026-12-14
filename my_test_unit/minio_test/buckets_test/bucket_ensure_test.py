import sys

import requests

# 基础配置
base_url = "http://localhost:33333"
endpoint_base = "/api/v1/minio_op/buckets"
bucket_name = "z-bucket"


if __name__ == "__main__":
    if len(sys.argv) > 1:
        bucket_name = sys.argv[1]

    url = f"{base_url}{endpoint_base}/{bucket_name}/ensure"

    try:
        # 发送 PUT 请求
        # ensure_bucket 接口通常不需要 body，参数都在路径中
        response = requests.put(url)

        print(f"状态码: {response.status_code}")

        if response.status_code == 200:
            result = response.json()
            print("✅ 请求成功!")
            print(f"响应数据: {result}")

            # 验证关键字段
            if "already_exists" in result:
                if result["already_exists"]:
                    print("👉 结论: 存储桶原本就存在")
                else:
                    print("👉 结论: 存储桶刚刚被创建")
            else:
                print("⚠️ 警告: 响应中缺少 'already_exists' 字段")

        elif response.status_code == 400:
            print(f"❌ 请求被拒绝 (可能是桶名不合法): {response.text}")
        else:
            print(f"❌ 请求失败: {response.text}")

    except Exception as e:
        print(f"💥 发生网络或系统错误: {str(e)}")
