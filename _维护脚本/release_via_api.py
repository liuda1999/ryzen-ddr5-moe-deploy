# -*- coding: utf-8 -*-
"""通过 GitHub REST API 创建 Release（git 直连被证书吊销检查挡住时的通道）。

用法：
    python release_via_api.py <版本> <zip路径> [目标提交sha]

流程：git credential fill 取令牌 -> 建 tag（指向远端 main 最新提交）->
创建 Release（正文取 _维护脚本/releases/<版本>.md）-> 上传 zip 附件。
"""
import base64
import json
import netrc
import os
import subprocess
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = "liuda1999/ryzen-ddr5-moe-deploy"


def get_token():
    q = subprocess.run(
        ["git", "credential", "fill"], cwd=ROOT, input="protocol=https\nhost=github.com\n\n",
        capture_output=True, text=True)
    for line in q.stdout.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1]
    raise SystemExit("取不到凭据（git credential fill 无 password）")


def api(token, path, payload=None, raw=None, ctype=None, method=None):
    if path.startswith("/releases/"):
        # 资源上传必须走 uploads.github.com，走 api.github.com 会 404
        url = "https://uploads.github.com" + path
    else:
        url = "https://api.github.com" + path
    data = None
    headers = {"Authorization": "token " + token,
               "User-Agent": "release-via-api",
               "Accept": "application/vnd.github+json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif raw is not None:
        data = raw
        headers["Content-Type"] = ctype or "application/octet-stream"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req) as r:
            body = r.read()
            return r.status, json.loads(body) if body.startswith(b"{") else body
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:500]


def main():
    version = sys.argv[1] if len(sys.argv) > 1 else "0.4.2"
    zip_path = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
        os.path.dirname(ROOT), "llm-cpp-release",
        "ryzen-ddr5-moe-deploy-%s-no-model.zip" % version)
    token = get_token()
    tag = "v" + version

    # 目标提交：显式给出，否则取远端 main（PUSHED_HEAD 记录的 API 历史）
    if len(sys.argv) > 3:
        sha = sys.argv[3]
    else:
        head_file = os.path.join(ROOT, ".git", "info", "PUSHED_HEAD")
        sha = open(head_file).read().strip() if os.path.exists(head_file) else None
        if not sha:
            st, ref = api(token, "/repos/%s/git/ref/heads/main" % REPO)
            sha = ref["object"]["sha"]
    print("目标提交:", sha)

    # 1) 建 tag（已存在则跳过）
    st, r = api(token, "/repos/%s/git/refs/tags/%s" % (REPO, tag))
    if st == 200:
        print("tag 已存在:", tag)
    else:
        st, tagobj = api(token, "/repos/%s/git/tags" % REPO, payload={
            "tag": tag, "object": sha, "type": "commit",
            "message": "release %s" % version,
        })
        if st != 201:
            print("建 tag 失败:", st, tagobj); sys.exit(1)
        st, r = api(token, "/repos/%s/git/refs" % REPO, payload={
            "ref": "refs/tags/%s" % tag, "sha": tagobj["sha"]})
        if st != 201:
            print("挂 tag 失败:", st, r); sys.exit(1)
        print("tag 已创建:", tag, "->", tagobj["sha"])

    # 2) 创建 Release
    notes_path = os.path.join(HERE, "releases", "%s.md" % version)
    body = open(notes_path, encoding="utf-8").read() if os.path.exists(notes_path) else ""
    st, rel = api(token, "/repos/%s/releases" % REPO, payload={
        "tag_name": tag, "target_commitish": "",
        "name": "%s · 混合推理按显存自动分路（8GB+ 自动启用混合卸载）" % tag,
        "body": body, "draft": False, "prerelease": False,
    })
    if st != 201:
        print("创建 Release 失败:", st, rel); sys.exit(1)
    rid = rel["id"]
    print("Release 已创建: id=%s url=%s" % (rid, rel["html_url"]))

    # 3) 上传 zip 附件
    asset_name = os.path.basename(zip_path)
    raw = open(zip_path, "rb").read()
    st, up = api(token, "/releases/%s/assets?name=%s" % (rid, asset_name),
                 raw=raw, ctype="application/zip")
    if st != 201:
        print("上传附件失败:", st, up); sys.exit(1)
    print("附件已上传: %s（%d 字节）" % (up["name"], up["size"]))
    print("完成:", rel["html_url"])


if __name__ == "__main__":
    main()
