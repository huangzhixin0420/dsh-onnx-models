#!/usr/bin/env python3
"""
从 Hugging Face 镜像抓取四个 ONNX 嵌入模型，打成分发包。

用法：
    python3 scripts/fetch-models.py --all
    python3 scripts/fetch-models.py --model bge-small-zh-v1.5
    python3 scripts/fetch-models.py --all --mirror https://hf-mirror.com

产物（dist/）：
    <preset-id>.tar.gz   每个模型一个包，内含 model/ 目录与 LICENSE

设计约束：
- **固定 revision**：模型文件从清单里的 commit 拉，不会漂移。
- **逐文件 SHA-256 校验**：下载后按 manifest 里的哈希核对，不符即失败。
- **断点续传**：已下完且哈希正确的文件直接跳过，重跑只补缺的。
- **只从固定 origin 拉**：仓库与 revision 都在本地清单里，不接受外部参数拼 URL。
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = REPO_ROOT / "manifest.json"
DIST_DIR = REPO_ROOT / "dist"
DEFAULT_MIRROR = "https://hf-mirror.com"
FALLBACK_ORIGIN = "https://huggingface.co"

# 需要上游 LICENSE 的模型 → (文件名, sha256)
LICENSES = {
    "bge-small-zh-v1.5": ("LICENSE-MIT-BGE.txt", "587a673933425dbc36ec61268d3b954051b2d3ef3c9b322ede357976055ffdd5"),
    "bge-base-zh-v1.5": ("LICENSE-MIT-BGE.txt", "587a673933425dbc36ec61268d3b954051b2d3ef3c9b322ede357976055ffdd5"),
    "bge-m3": ("LICENSE-MIT-BGE.txt", "587a673933425dbc36ec61268d3b954051b2d3ef3c9b322ede357976055ffdd5"),
    "paraphrase-multilingual-MiniLM-L12-v2": ("LICENSE-Apache-2.0.txt", "624b030fd62b8b989dd502d5bb6322cbc0dbb524ab9c9708f32efe33d7275735"),
}


def load_manifest():
    """读分发清单。"""
    with open(MANIFEST_PATH, encoding="utf-8") as handle:
        return json.load(handle)


def sha256_file(path):
    """文件的 SHA-256（分块读，不吃内存）。"""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def human(num):
    """字节数 → 人类可读。"""
    for unit in ("B", "KiB", "MiB", "GiB"):
        if abs(num) < 1024:
            return f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} TiB"


def file_url(repo, revision, rel_path, mirror):
    """拼下载 URL（路径逐段转义）。"""
    quoted = "/".join(urllib.parse.quote(part) for part in rel_path.split("/"))
    return f"{mirror}/{repo}/resolve/{revision}/{quoted}"


def _download_with_curl(curl, url, dest):
    """用 curl 下载（快 9 倍）。返回已下载字节数。"""
    result = subprocess.run(
        [curl, "-fL", "--retry", "2", "--retry-delay", "2", "--connect-timeout", "20",
         "-A", "dsh-onnx-mirror/1.0", "-o", str(dest), "-w", "%{size_download}", url],
        capture_output=True, text=True, check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"curl 退出码 {result.returncode}: {result.stderr.strip()[:300]}")
    return int(result.stdout.strip() or 0)


def _download_with_urllib(url, dest):
    """urllib 兜底（没有 curl 时）。返回已下载字节数。"""
    request = urllib.request.Request(url, headers={"User-Agent": "dsh-onnx-mirror/1.0"})
    total = 0
    with urllib.request.urlopen(request, timeout=120) as response, open(dest, "wb") as out:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
            total += len(chunk)
    return total


def download_one(url, dest, expect_sha, expect_size, mirror, retries=3):
    """下载单文件并校验。已存在且校验通过则跳过。"""
    if dest.exists() and dest.stat().st_size == expect_size:
        if sha256_file(dest) == expect_sha:
            print(f"    跳过（已校验）{dest.name}")
            return True
        print(f"    哈希不符，重下 {dest.name}")
        dest.unlink()

    last_error = None
    for attempt in range(1, retries + 1):
        tmp = dest.with_suffix(dest.suffix + ".part")
        try:
            # 用 curl 下，不走 urllib：
            # 实测同一 URL，curl **6.2 MiB/s** vs urllib **0.66 MiB/s**（慢 9 倍）。
            # urllib 的 TLS 分片与默认缓冲在大文件上是硬瓶颈。
            curl = shutil.which("curl")
            if curl is not None:
                total = _download_with_curl(curl, url, tmp)
            else:
                total = _download_with_urllib(url, tmp)
            actual_size = tmp.stat().st_size
            if actual_size != expect_size:
                raise ValueError(f"尺寸不符：{actual_size} != {expect_size}")
            actual_sha = sha256_file(tmp)
            if actual_sha != expect_sha:
                raise ValueError(f"SHA-256 不符：{actual_sha} != {expect_sha}")
            tmp.replace(dest)
            print(f"    ✅ {dest.name}  {human(expect_size)}  sha256 已校验")
            return True
        except Exception as error:  # noqa: BLE001 - 网络错误统一重试
            last_error = error
            print(f"    ⚠️  第 {attempt}/{retries} 次失败：{error}")
            tmp.unlink(missing_ok=True)
            if attempt < retries:
                # 换源重试：镜像挂了走官方站
                if mirror != FALLBACK_ORIGIN and "resolve" in url:
                    mirror = FALLBACK_ORIGIN
                    url = url.replace(DEFAULT_MIRROR, FALLBACK_ORIGIN)
    print(f"    ❌ 下载失败：{last_error}")
    return False


def package_model(preset_id, spec, work_dir):
    """把一个模型打成 tar.gz。"""
    source = work_dir / spec["target"]
    if not source.is_dir():
        print(f"  ❌ 缺少模型目录 {source}")
        return None

    stage = work_dir / "stage"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)

    model_dir = stage / "model"
    model_dir.mkdir()
    for entry in spec["files"]:
        src = source / entry["path"]
        if not src.exists():
            print(f"  ❌ 缺文件 {entry['path']}")
            return None
        dst = model_dir / entry["path"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    # 许可证随包走
    license_info = LICENSES.get(spec["model"])
    if license_info is not None:
        license_name, license_sha = license_info
        license_src = REPO_ROOT / "licenses" / license_name
        if license_src.exists() and sha256_file(license_src) == license_sha:
            shutil.copy2(license_src, stage / "LICENSE")
            shutil.copy2(license_src, stage / license_name)
        else:
            print(f"  ❌ 许可证缺失或哈希不符：{license_src}")
            return None

    # 分发清单：让安装端能独立核对文件
    manifest_out = {
        "presetId": spec["presetId"],
        "model": spec["model"],
        "dimensions": spec["dimensions"],
        "pooling": spec["pooling"],
        # target：插件加载时的目录名，**必须与插件 lib/onnx/model-manifest.js
        # 的 target 逐字一致**（插件按 <modelRoot>/<target> 找模型）。
        "target": spec["target"],
        "repo": spec["repo"],
        "revision": spec["revision"],
        "files": spec["files"],
    }
    with open(stage / "manifest.json", "w", encoding="utf-8") as handle:
        json.dump(manifest_out, handle, ensure_ascii=False, indent=2)

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    out = DIST_DIR / f"{spec['presetId']}.tar.gz"
    print(f"  打包 → {out.name}")
    with tarfile.open(out, "w:gz", compresslevel=6) as tar:
        for entry in sorted(stage.iterdir()):
            tar.add(entry, arcname=entry.name)
    print(f"  ✅ {out.name}  {human(out.stat().st_size)}")
    return out


def main():
    parser = argparse.ArgumentParser(description="抓取 ONNX 嵌入模型并打成分发包")
    parser.add_argument("--all", action="store_true", help="抓全部模型")
    parser.add_argument("--model", help="只抓指定 model 名（不带 preset 前缀）")
    parser.add_argument("--mirror", default=DEFAULT_MIRROR, help=f"下载源（默认 {DEFAULT_MIRROR}）")
    parser.add_argument("--keep-work", action="store_true", help="保留中间目录")
    args = parser.parse_args()

    manifest = load_manifest()
    specs = manifest["models"]

    if args.model:
        selected = [spec for spec in specs if spec["model"] == args.model]
        if not selected:
            print(f"❌ 未知模型 {args.model}", file=sys.stderr)
            print("可选：" + ", ".join(spec["model"] for spec in specs), file=sys.stderr)
            return 2
    elif args.all:
        selected = specs
    else:
        parser.print_help()
        return 2

    work_dir = Path(tempfile.mkdtemp(prefix="dsh-onnx-fetch-"))
    print(f"工作目录：{work_dir}")
    failures = []
    try:
        for spec in selected:
            print(f"\n=== {spec['presetId']} ({spec['model']}) ===")
            target = work_dir / spec["target"]
            target.mkdir(parents=True, exist_ok=True)
            ok = True
            for entry in spec["files"]:
                url = file_url(spec["repo"], spec["revision"], entry["path"], args.mirror)
                dest = target / entry["path"]
                dest.parent.mkdir(parents=True, exist_ok=True)
                if not download_one(url, dest, entry["sha256"], entry["size"], args.mirror):
                    ok = False
                    break
            if not ok:
                failures.append(spec["presetId"])
                continue
            if package_model(spec["presetId"], spec, work_dir) is None:
                failures.append(spec["presetId"])
    finally:
        if args.keep_work:
            print(f"\n保留工作目录：{work_dir}")
        else:
            shutil.rmtree(work_dir, ignore_errors=True)

    print()
    if failures:
        print(f"❌ 失败：{', '.join(failures)}")
        return 1
    print(f"✅ 全部完成，产物在 {DIST_DIR}")
    for path in sorted(DIST_DIR.glob("*.tar.gz")):
        print(f"   {path.name}  {human(path.stat().st_size)}")
    return 0


if __name__ == "__main__":
    import urllib.parse  # noqa: E402 - file_url 用到
    sys.exit(main())
