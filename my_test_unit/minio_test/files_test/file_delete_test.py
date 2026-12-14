import sys
import requests
import json

base_url = "http://localhost:33333"
DEFAULT_BUCKET = "yybucket"
DEFAULT_FILENAME = "test01.xlsx"

if __name__ == "__main__":
    bucket_name = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_BUCKET
    filename = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_FILENAME

    url = f"{base_url}/api/v1/minio_op/files/delete"
    payload = {"filename": filename, "bucket": bucket_name}

    print("⚠️ 即将执行删除操作...")
    print(f"文件: {filename}")
    print(f"桶: {bucket_name}")
    print(f"请求体: {json.dumps(payload, indent=2, ensure_ascii=False)}")
    print("-" * 40)

    try:
        response = requests.post(url, json=payload, timeout=5)
        if response.status_code == 200:
            print("\n✅ 删除成功!")
            print(json.dumps(response.json(), indent=2, ensure_ascii=False))
        elif response.status_code == 404:
            print("\n⚠️ 文件未找到 (404)")
            print(response.text)
        else:
            print(f"\n❌ 删除失败! 状态码: {response.status_code}")
            print(response.text)
    except Exception as e:
        print(f"\n❌ 错误: {e}")
