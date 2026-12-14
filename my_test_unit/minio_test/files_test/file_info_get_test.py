import sys
import requests
import json

base_url = "http://localhost:33333"
DEFAULT_BUCKET = "yybucket"
DEFAULT_FILENAME = "test02.xlsx"

if __name__ == "__main__":
    bucket_name = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_BUCKET
    filename = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_FILENAME

    url = f"{base_url}/api/v1/minio_op/files/info"
    payload = {"filename": filename, "bucket": bucket_name}

    print(f"正在请求文件信息: {url}")
    print(f"请求体: {json.dumps(payload, indent=2, ensure_ascii=False)}")

    try:
        response = requests.post(url, json=payload, timeout=5)
        if response.status_code == 200:
            print("\n✅ 请求成功!")
            print("返回数据:")
            print(json.dumps(response.json(), indent=2, ensure_ascii=False))
        else:
            print(f"\n❌ 请求失败! 状态码: {response.status_code}")
            print(response.text)
    except Exception as e:
        print(f"\n❌ 错误: {e}")
