# -*- coding: utf-8 -*-
"""把 docs/index.html 上传到腾讯云 COS 静态网站（香港节点，免备案）。

环境变量：
  COS_SECRET_ID / COS_SECRET_KEY  访问密钥
  COS_BUCKET                      存储桶，形如 om-1250000000
  COS_REGION                      地域，香港为 ap-hongkong
  COS_SETUP_WEBSITE=1             首次部署时顺带配置静态网站默认首页
"""
import os
import sys

from qcloud_cos import CosConfig, CosS3Client


def env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit("缺少环境变量 " + name)
    return value


def main():
    bucket = env("COS_BUCKET")
    region = env("COS_REGION")
    config = CosConfig(Region=region, SecretId=env("COS_SECRET_ID"),
                       SecretKey=env("COS_SECRET_KEY"))
    client = CosS3Client(config)

    path = os.environ.get("DEPLOY_FILE") or "docs/index.html"
    with open(path, "rb") as fh:
        body = fh.read()

    client.put_object(Bucket=bucket, Body=body, Key="index.html",
                      ContentType="text/html; charset=utf-8",
                      CacheControl="no-cache", ACL="public-read")
    print("uploaded", path, len(body), "bytes ->", bucket, region)

    if os.environ.get("COS_SETUP_WEBSITE") == "1":
        client.put_bucket_website(Bucket=bucket, WebsiteConfiguration={
            "IndexDocument": {"Suffix": "index.html"},
            "ErrorDocument": {"Key": "index.html"},
        })
        print("website index document set to index.html")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
