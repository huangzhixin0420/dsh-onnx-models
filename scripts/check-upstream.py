#!/usr/bin/env python3
"""
检查上游 Xenova 仓库的关键文件是否变化（用 sha256 指纹比对）。

模型资产是静态的，没有「上游版本号」这种可比较的标签，
所以拿**关键文件的 sha256**当指纹：指纹不变则上游权重没动，
分发包也不用重打。

用法：
    python3 scripts/check-upstream.py            # 检查全部，有变化则退出码 1
    python3 scripts/check-upstream.py --json     # 输出 JSON
"""

import argparse
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = REPO_ROOT / "manifest.json"
FINGERPRINT_PATH = REPO_ROOT / "upstream-fingerprints.json"
DEFAULT_MIRROR = "https://hf-mirror.com"
FALLBACK_ORIGIN = "https://huggingface.co"

# 指纹只取权重本体（tokenizer 小文件变了不影响向量语义，但也会带上）
KEY_FILE = "onnx/model.onnx"
KEY_FILE_EXT = "onnx/model.onnx_data"


def fetch_sha256(url):
    """取远端文件的 sha256（LFS oid 头优先，省流量）。"""
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "dsh-onnx-mirror/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            etag = response.headers.get("etag", "").strip('"')
            if len(etag) == 64 and all(c in "0123456789abcdef" for c in etag):
                return etag
            length = response.headers.get("content-length")
            return f"len:{length}" if length else None
    except Exception:  # noqa: BLE001
        pass
    # HEAD 不行就 GET 前 1 MiB 算局部哈希（够做变更检测）
    request = urllib.request.Request(url, headers={"User-Agent": "dsh-onnx-mirror/1.0", "Range": "bytes=0-1048575"})
    with urllib.request.urlopen(request, timeout=60) as response:
        digest = hashlib.sha256()
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
        return digest.hexdigest()


def current_fingerprint(spec, mirror):
    """取一个模型的当前上游指纹。"""
    parts = []
    for rel in (KEY_FILE, KEY_FILE_EXT):
        for entry in spec["files"]:
            if entry["path"] == rel:
                url = f"{mirror}/{spec['repo']}/resolve/{spec['revision']}/{rel}"
                try:
                    value = fetch_sha256(url)
                except Exception:  # noqa: BLE001
                    try:
                        value = fetch_sha256(url.replace(DEFAULT_MIRROR, FALLBACK_ORIGIN))
                    except Exception:  # noqa: BLE001
                        value = None
                parts.append(f"{rel}={value or 'unknown'}")
                break
    return ";".join(parts)


def main():
    parser = argparse.ArgumentParser(description="检查上游模型是否变化")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--mirror", default=DEFAULT_MIRROR)
    parser.add_argument("--update", action="store_true", help="把当前指纹写回指纹文件")
    args = parser.parse_args()

    with open(MANIFEST_PATH, encoding="utf-8") as handle:
        manifest = json.load(handle)

    stored = {}
    if FINGERPRINT_PATH.exists():
        with open(FINGERPRINT_PATH, encoding="utf-8") as handle:
            stored = json.load(handle)

    changed = []
    result = {}
    for spec in manifest["models"]:
        fingerprint = current_fingerprint(spec, args.mirror)
        result[spec["presetId"]] = fingerprint
        if stored.get(spec["presetId"]) != fingerprint:
            changed.append(spec["presetId"])

    if args.update:
        with open(FINGERPRINT_PATH, "w", encoding="utf-8") as handle:
            json.dump(result, handle, ensure_ascii=False, indent=2, sort_keys=True)
        print(f"指纹已更新（{len(result)} 个模型）")

    if args.json:
        print(json.dumps({"changed": changed, "fingerprints": result}, ensure_ascii=False, indent=2))
    else:
        for preset_id in sorted(result):
            mark = "🔄 变了" if preset_id in changed else "✅ 未变"
            print(f"  {mark}  {preset_id}")
        print()
        if changed:
            print(f"上游有变化：{', '.join(changed)}")
        else:
            print("上游无变化")

    return 1 if changed else 0


if __name__ == "__main__":
    sys.exit(main())
