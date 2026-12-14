import requests
import json

base_url = "http://localhost:33333"
endpoint = "/api/v1/milvus_op/collections"

if __name__ == "__main__":
    url = f"{base_url}{endpoint}"

    print(f"正在请求 Milvus 集合列表: {url} ...")

    try:
        response = requests.get(url, timeout=10)

        # 打印响应状态和信息
        print(f"状态码: {response.status_code}")

        if response.status_code == 200:
            collections = response.json()
            print("请求成功!")
            print(f"返回的集合列表: {collections}")

            # 格式化输出集合信息
            # 注意：接口定义返回 List[str]，所以 items 是字符串而不是字典
            if collections and len(collections) > 0:
                print(f"\n共找到 {len(collections)} 个 Milvus 集合:")
                for i, collection_name in enumerate(collections, 1):
                    print(f"{i}. 集合名称: {collection_name}")
            else:
                print("当前没有发现任何集合 (列表为空)")

        elif response.status_code == 500:
            error_detail = response.json().get("detail", "未知错误")
            print(f"服务器内部错误: {error_detail}")
        else:
            print(f"请求失败，状态码: {response.status_code}, 错误信息: {response.text}")

    except requests.exceptions.ConnectionError:
        print("连接错误: 无法连接到服务器，请检查服务器是否运行 (地址: {})".format(url))
    except requests.exceptions.Timeout:
        print("请求超时: 服务器响应时间过长 (超过 10 秒)")
    except json.JSONDecodeError:
        print("解析错误: 服务器返回的数据不是有效的 JSON 格式")
    except Exception as e:
        print(f"发生未知错误: {str(e)}")
