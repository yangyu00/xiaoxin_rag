import sys

import requests
import os
from pathlib import Path

# 配置部分
base_url = "http://localhost:33333"
endpoint = f"/api/v1/minio_op/files/upload-multiple"
bucket_name = "yybucket"

# 指定要上传的文件名列表
FILE_NAMES = ["test01.xlsx", "test02.xlsx", "test03.xlsx"]


if __name__ == "__main__":
    url = f"{base_url}{endpoint}"
    if len(sys.argv) > 1:
        bucket_name = sys.argv[1]

    # 1. 确定文件路径
    # 获取当前脚本所在的绝对路径
    current_dir = Path(__file__).parent.resolve()
    upload_dir = current_dir / "upload"

    # 准备 files 参数列表
    # requests 库接受一个列表来发送多个同名文件字段 (files=[('files', ...), ('files', ...)])
    files_to_upload = []

    print(f"📂 正在扫描目录: {upload_dir}")

    for filename in FILE_NAMES:
        file_path = upload_dir / filename

        if not file_path.exists():
            print(f"⚠️ 警告: 文件未找到，跳过: {file_path}")
            continue

        try:
            # 以二进制模式打开文件
            f = open(file_path, 'rb')
            # 元组格式: (field_name, (filename, file_object, content_type))
            # field_name 必须与 FastAPI 定义的一致，即 "files"
            files_to_upload.append(
                ("files", (filename, f, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))
            )
            print(f"✅ 准备上传: {filename} ({os.path.getsize(file_path)} bytes)")
        except Exception as e:
            print(f"❌ 读取文件失败 {filename}: {e}")

    if not files_to_upload:
        print("❌ 没有文件可上传，退出测试。")

    # 2. 准备查询参数 (Query Params)
    params = {"bucket": bucket_name}

    print(f"\n🚀 开始发送请求到: {url}")
    if params:
        print(f"   参数: bucket={bucket_name}")
    print("-" * 30)

    try:
        # 3. 发送 POST 请求
        # 注意：不要手动设置 Content-Type，requests 会在发送 multipart 时自动设置包含 boundary 的 header
        response = requests.post(url, files=files_to_upload, params=params)

        # 4. 处理响应
        print(f"HTTP 状态码: {response.status_code}")

        if response.status_code == 200:
            print("\n✅ 请求成功，服务端返回结果:")
            results = response.json()

            for i, res in enumerate(results):
                filename = res.get("filename", "Unknown")
                error = res.get("error")

                if error:
                    print(f"   [{i + 1}] {filename}: ❌ 失败 - {error}")
                else:
                    etag = res.get("etag", "")[:10] + "..." if res.get("etag") else "N/A"
                    size = res.get("size", 0)
                    print(f"   [{i + 1}] {filename}: ✅ 成功 (Size: {size}, ETag: {etag})")

        else:
            print(f"\n❌ 请求失败 (Status: {response.status_code})")
            try:
                detail = response.json().get("detail", response.text)
                print(f"错误详情: {detail}")
            except:
                print(f"原始响应: {response.text}")

    except requests.exceptions.ConnectionError:
        print("\n❌ 连接错误: 无法连接到服务器，请检查服务是否启动 (http://127.0.0.1:8000)")
    except requests.exceptions.RequestException as e:
        print(f"\n❌ 请求发生异常: {e}")
    finally:
        # 5. 关闭所有打开的文件句柄
        for _, (_, f_obj, _) in files_to_upload:
            f_obj.close()
        print("\n🏁 测试结束，文件句柄已关闭。")
