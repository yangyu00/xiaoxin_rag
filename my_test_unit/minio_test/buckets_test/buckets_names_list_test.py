import requests

# 基础配置
base_url = "http://localhost:33333"
endpoint = "/api/v1/minio_op/buckets/names"  # /names 接口路径

if __name__ == "__main__":
    url = f"{base_url}{endpoint}"

    try:
        response = requests.get(url)

        # 打印响应状态和信息
        print(f"状态码: {response.status_code}")

        if response.status_code == 200:
            bucket_names = response.json()
            print("请求成功!")
            print(f"返回的存储桶名称列表: {bucket_names}")

            # 格式化输出存储桶名称
            if bucket_names and len(bucket_names) > 0:
                print(f"\n共找到 {len(bucket_names)} 个存储桶:")
                for i, name in enumerate(bucket_names, 1):
                    print(f"{i}. {name}")
            else:
                print("没有找到存储桶")
        else:
            print(f"请求失败，错误信息: {response.text}")

    except requests.exceptions.ConnectionError:
        print("连接错误: 无法连接到服务器，请检查服务器是否运行")
    except requests.exceptions.Timeout:
        print("请求超时: 服务器响应时间过长")
    except Exception as e:
        print(f"发生未知错误: {str(e)}")