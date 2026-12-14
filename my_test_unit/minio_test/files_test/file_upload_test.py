import os
import sys
import requests


# 基础配置
base_url = "http://localhost:33333"
endpoint = "/api/v1/minio_op/files/upload"  # 接口路径
bucket_name = "yybucket"

if __name__ == "__main__":
    url = f"{base_url}{endpoint}"
    file_path = "test00.xlsx"

    if len(sys.argv) > 1:
        bucket_name = sys.argv[1]

    # 检查文件是否存在
    if not os.path.exists(file_path):
        print(f"文件不存在: {file_path}")

    # 获取文件信息
    file_size = os.path.getsize(file_path)
    original_name = os.path.basename(file_path)

    print(f"准备上传文件:")
    print(f"  源文件: {file_path}")
    print(f"  目标文件名: {original_name}")
    print(f"  文件大小: {file_size:,} bytes")

    # 构建查询参数
    params = {"bucket": bucket_name, "filename": original_name}

    # 构建请求头
    headers = {
        "Accept": "application/json"
    }

    try:
        mime_type = "application/octet-stream"

        # 读取并发送文件
        with open(file_path, "rb") as f:
            files = {
                "file": (original_name, f, mime_type)
            }

            response = requests.post(
                url,
                params=params,
                files=files,
                headers=headers,
                timeout=100
            )

        # 打印详细信息
        print(f"\n状态码: {response.status_code}")
        print(f"请求URL: {response.url}")

        if response.status_code == 200:
            result = response.json()
            print(f"上传成功!")
            print(f"返回结果: {result}")
        else:
            print(f"上传失败: {response.text}")

    except requests.exceptions.ConnectionError:
        print("连接失败，请检查服务器是否运行")
    except requests.exceptions.Timeout:
        print("请求超时")
    except requests.exceptions.RequestException as e:
        print(f"请求异常: {e}")
    except Exception as e:
        print(f"其他异常: {e}")
