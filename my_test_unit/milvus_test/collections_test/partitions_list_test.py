import sys

import requests
import json

# 配置基础 URL 和 接口路径
# 假设集合名称为 "test_collection"，实际使用时可修改或作为参数传入
base_url = "http://localhost:33333"
DEFAULT_COLLECTION_NAME = "region_test"


if __name__ == "__main__":
    collection_name = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_COLLECTION_NAME

    endpoint = f"/api/v1/milvus_op/collections/{collection_name}/partitions"
    url = f"{base_url}{endpoint}"

    print(f"正在请求集合 [{collection_name}] 的分区列表: {url} ...")

    try:
        # 发送 GET 请求
        response = requests.get(url, timeout=10)

        # 打印响应状态和信息
        print(f"状态码: {response.status_code}")

        if response.status_code == 200:
            partitions = response.json()
            print("请求成功!")
            print(f"返回的分区列表: {partitions}")

            # 格式化输出分区信息
            # 接口定义返回 List[str]，所以 items 是字符串
            if partitions and len(partitions) > 0:
                print(f"\n共找到 {len(partitions)} 个分区:")
                for i, partition_name in enumerate(partitions, 1):
                    print(f"{i}. 分区名称: {partition_name}")
            else:
                print("当前集合下没有发现任何分区 (列表为空)")

        elif response.status_code == 404:
            error_detail = response.json().get("detail", "未找到资源")
            print(f"资源未找到 (404): {error_detail}")
            print("提示: 请检查集合名称是否正确，或者该集合是否存在。")

        elif response.status_code == 400:
            error_detail = response.json().get("detail", "请求参数错误")
            print(f"请求错误 (400): {error_detail}")

        elif response.status_code == 500:
            error_detail = response.json().get("detail", "未知服务器错误")
            print(f"服务器内部错误 (500): {error_detail}")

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
