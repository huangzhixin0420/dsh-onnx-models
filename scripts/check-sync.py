#!/usr/bin/env python3
"""
校验分发清单与插件清单**逐字段一致**。

两个仓库是耦合的：`manifest.json`（本仓库）与
`dsh-tool-registry/lib/onnx/model-manifest.js`（插件）必须完全一致，
否则插件按清单校验的哈希与实际下载到的文件对不上，
或者插件按 target 找模型时找不到目录。

用法：
    python3 scripts/check-sync.py            # 有不一致则退出码 1
    python3 scripts/check-sync.py --plugin /path/to/dsh-tool-registry
"""

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = REPO_ROOT / "manifest.json"
DEFAULT_PLUGIN = Path.home() / "Development" / "dsh-tool-registry"
PLUGIN_MANIFEST = "lib/onnx/model-manifest.js"


def parse_plugin_specs(path):
    """从插件的 JS 清单里解析出规格（不引 node，直接正则）。"""
    source = path.read_text(encoding="utf-8")
    specs = {}
    for match in re.finditer(r'"local-([a-z0-9-]+)": Object\.freeze\(\{(.*?)\n  \}\),', source, re.S):
        preset_id = f"local-{match.group(1)}"
        body = match.group(2)

        def grab(pattern, cast=str, default=None):
            found = re.search(pattern, body)
            if found is None:
                return default
            return cast(found.group(1))

        files = [
            {"path": p, "size": int(s), "sha256": h}
            for p, s, h in re.findall(r'\{ path: "([^"]+)", size: (\d+), sha256: "([a-f0-9]+)" \}', body)
        ]
        specs[preset_id] = {
            "presetId": preset_id,
            "model": grab(r'model: "([^"]+)"'),
            "dimensions": grab(r"dimensions: (\d+)", int),
            "pooling": grab(r'pooling: "([^"]+)"'),
            "target": grab(r'target: "([^"]+)"'),
            "repo": grab(r'repo: "([^"]+)"'),
            "revision": grab(r'revision: "([^"]+)"'),
            "files": files,
        }
    return specs


def main():
    parser = argparse.ArgumentParser(description="校验分发清单与插件清单一致")
    parser.add_argument("--plugin", default=str(DEFAULT_PLUGIN), help="插件仓库路径")
    args = parser.parse_args()

    plugin_path = Path(args.plugin) / PLUGIN_MANIFEST
    if not plugin_path.exists():
        print(f"❌ 找不到插件清单：{plugin_path}", file=sys.stderr)
        return 2

    with open(MANIFEST_PATH, encoding="utf-8") as handle:
        mirror = json.load(handle)
    plugin = parse_plugin_specs(plugin_path)

    problems = []
    mirror_ids = {m["presetId"] for m in mirror["models"]}
    plugin_ids = set(plugin)
    if mirror_ids != plugin_ids:
        problems.append(f"preset 集合不一致：分发仓多 {mirror_ids - plugin_ids}，插件多 {plugin_ids - mirror_ids}")

    for model in mirror["models"]:
        preset_id = model["presetId"]
        other = plugin.get(preset_id)
        if other is None:
            continue
        for field in ("model", "dimensions", "pooling", "target", "repo", "revision"):
            if model.get(field) != other.get(field):
                problems.append(f"{preset_id}.{field}：分发仓 {model.get(field)!r} ≠ 插件 {other.get(field)!r}")
        if len(model["files"]) != len(other["files"]):
            problems.append(f"{preset_id}：文件数不一致 {len(model['files'])} ≠ {len(other['files'])}")
        else:
            for a, b in zip(model["files"], other["files"]):
                if a != b:
                    problems.append(f"{preset_id} 文件 {a.get('path')}：{a} ≠ {b}")

    if problems:
        print("❌ 两侧清单不一致：")
        for problem in problems:
            print(f"   - {problem}")
        return 1
    print(f"✅ 两侧清单逐字段一致（{len(mirror['models'])} 个模型，"
          f"{sum(len(m['files']) for m in mirror['models'])} 个文件）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
