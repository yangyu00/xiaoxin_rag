import sys
import requests

# 基础配置
base_url = "http://localhost:33333"
endpoint_base = "/api/v1/minio_op/buckets"
bucket_name = "z-bucket"

if __name__ == "__main__":
    # 支持命令行传入 bucket_name
    if len(sys.argv) > 1:
        bucket_name = sys.argv[1]

    """测试检查存储桶是否存在 (GET /{bucket_name}/exists)"""
    # 构建 URL: {base_url}{endpoint_base}/{bucket_name}/exists
    url = f"{base_url}{endpoint_base}/{bucket_name}/exists"

    print(f"\n--- 测试检查存储桶存在性: {bucket_name} ---")
    print(f"请求 URL: {url}")

    try:
        # 发送 GET 请求
        response = requests.get(url)
        print(f"状态码: {response.status_code}")

        if response.status_code == 200:
            result = response.json()
            print("请求成功!")
            print(f"响应信息: {result}")

            # 可选：验证返回字段逻辑
            if isinstance(result, dict):
                exists = result.get("exists")
                ret_name = result.get("bucket_name")
                if ret_name == bucket_name:
                    print(f"[验证通过] 返回的桶名称一致。")
                    print(f"[结果] 桶 {'存在' if exists else '不存在'}。")
                else:
                    print(f"[验证警告] 返回的桶名称 ({ret_name}) 与请求不一致。")
        elif response.status_code == 404:
            print("未找到资源 (可能是路径错误)。")
            print(f"错误详情: {response.text}")
        else:
            print(f"请求失败: {response.text}")

    except Exception as e:
        print(f"发生异常: {str(e)}")
