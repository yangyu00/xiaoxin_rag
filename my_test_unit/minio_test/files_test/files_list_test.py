import sys
import requests

# 基础配置
base_url = "http://localhost:33333"
endpoint = "/api/v1/minio_op/files"  # 接口路径
bucket_name = "yybucket"

if __name__ == "__main__":
    url = f"{base_url}{endpoint}"
    if len(sys.argv) > 1:
        bucket_name = sys.argv[1]

    # 构建查询参数
    params = {"prefix": "", "recursive": True, "bucket": bucket_name}

    # 构建请求头
    headers = {
        "Accept": "application/json"
    }

    try:
        # 发送GET请求
        response = requests.get(
            url,  # 根据实际路由路径修改
            params=params,
            headers=headers,
            timeout=10
        )

        # 打印详细信息
        print(f"状态码: {response.status_code}")
        print(f"请求URL: {response.url}")

        if response.status_code == 200:
            data = response.json()
            print(f"返回文件数量: {len(data)}")
            print("文件列表:")

            # 格式化输出文件信息
            for i, file_info in enumerate(data, 1):
                print(f"\n文件 {i}:")
                for key, value in file_info.items():
                    print(f"  {key}: {value}")

        else:
            print(f"请求失败: {response.text}")

    except requests.exceptions.ConnectionError:
        print("连接失败，请检查服务器是否运行")
    except requests.exceptions.Timeout:
        print("请求超时")
    except requests.exceptions.RequestException as e:
        print(f"请求异常: {e}")
