# file_presigned_url_test.py (修正版)
import sys
import requests
import json

base_url = "http://localhost:33333"
EXPIRES_SECONDS = 3600
DEFAULT_BUCKET = "yybucket"
DEFAULT_FILENAME = "test02.xlsx"

if __name__ == "__main__":
    bucket_name = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_BUCKET
    filename = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_FILENAME

    url = f"{base_url}/api/v1/minio_op/files/presigned-url"
    payload = {
        "filename": filename,
        "bucket": bucket_name,
        "expires": EXPIRES_SECONDS
    }

    print(f"🔗 请求预签名 URL...")
    print(f"目标接口: {url}")
    print(f"请求体: {json.dumps(payload, indent=2, ensure_ascii=False)}")
    print("-" * 40)

    try:
        response = requests.post(url, json=payload, timeout=5)
        if response.status_code == 200:
            data = response.json()
            print("\n✅ 生成成功!")
            print("返回数据:")
            print(json.dumps(data, indent=2, ensure_ascii=False))
            generated_url = data.get("url", "")
            if generated_url:
                print("\n" + "=" * 50)
                print("📋 可直接访问的链接:")
                print(generated_url)
                print("=" * 50)
        elif response.status_code == 422:
            print(f"\n❌ 参数验证失败 (422)")
            print(json.dumps(response.json(), indent=2, ensure_ascii=False))
        else:
            print(f"\n❌ 请求失败! 状态码: {response.status_code}")
            print(response.text)
    except Exception as e:
        print(f"\n❌ 错误: {e}")
