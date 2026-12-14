import sys
import os
from pathlib import Path
import requests
import json

base_url = "http://localhost:33333"
DEFAULT_BUCKET = "yybucket"
DEFAULT_FILENAME = "test00.xlsx"

if __name__ == "__main__":
    bucket_name = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_BUCKET
    filename = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_FILENAME

    url = f"{base_url}/api/v1/minio_op/files/download"
    payload = {"filename": filename, "bucket": bucket_name}

    current_dir = Path(__file__).parent.resolve()
    download_dir = current_dir / "download"
    download_dir.mkdir(exist_ok=True)

    print(f"📥 准备下载文件: {filename} (桶: {bucket_name})")

    try:
        with requests.post(url, json=payload, stream=True, timeout=10) as resp:
            if resp.status_code != 200:
                print(f"❌ 下载失败: {resp.status_code}")
                print(resp.text[:300])
                exit(1)

            # 从 Content-Disposition 提取文件名
            cd = resp.headers.get("content-disposition", "")
            if 'filename="' in cd:
                downloaded_name = cd.split('filename="')[1].split('"')[0]
            else:
                downloaded_name = filename

            save_path = download_dir / downloaded_name
            counter = 1
            stem, suffix = save_path.stem, save_path.suffix
            while save_path.exists():
                save_path = save_path.with_name(f"{stem}_{counter}{suffix}")
                counter += 1

            total = 0
            with open(save_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
                        total += len(chunk)

            print(f"✅ 下载完成! 保存至: {save_path}")
            print(f"大小: {total} 字节 ({total / 1024:.2f} KB)")

    except Exception as e:
        print(f"❌ 下载出错: {e}")
