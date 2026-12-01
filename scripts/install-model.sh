#!/usr/bin/env bash
# 从 dsh-onnx-models 分发包安装一个 ONNX 嵌入模型。
#
# 用法：
#   ./scripts/install-model.sh local-bge-small-zh
#   ./scripts/install-model.sh local-bge-base-zh --dir ~/models
#   ./scripts/install-model.sh local-bge-small-zh --package /path/to/local-bge-small-zh.tar.gz
#
# 设计：
# - 包可以从 HTTP 直链下，也可以从本地文件读（内网无外网时用后者）。
# - 解包后**逐文件核对 SHA-256**（对照包内 manifest.json），不符即删干净退出。
# - 原子发布：先解到临时目录，全对才 rename 到目标目录；目标已存在则拒绝（除非 --force）。
# - 目录语义与插件一致：模型文件直接落在 <dir>/<target>/ 里（插件按此路径加载）。

set -euo pipefail

REPO_SLUG="huangzhixin0420/dsh-onnx-models"
RELEASE_TAG="${RELEASE_TAG:-v0.8.0}"
BASE_URL="${BASE_URL:-https://github.com/${REPO_SLUG}/releases/download/${RELEASE_TAG}}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

PRESET_ID=""
INSTALL_DIR="${HOME}/models"
PACKAGE_PATH=""
FORCE=0

usage() {
  cat <<'EOF'
用法：install-model.sh <preset-id> [选项]

选项：
  --dir <路径>       模型安装根目录（默认 $HOME/models）
  --package <文件>   从本地 tar.gz 安装（内网无外网时用）
  --force            目标目录已存在时覆盖
  --url <直链>       从自定义直链下载包
  -h, --help         显示本帮助

可选 preset-id：
  local-minilm-multilingual   384 维
  local-bge-small-zh          512 维
  local-bge-base-zh           768 维
  local-bge-m3               1024 维
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --dir) INSTALL_DIR="$2"; shift 2 ;;
    --package) PACKAGE_PATH="$2"; shift 2 ;;
    --url) BASE_URL="$2"; shift 2 ;;
    --force) FORCE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    -*) echo "未知选项：$1" >&2; usage; exit 2 ;;
    *) PRESET_ID="$1"; shift ;;
  esac
done

if [ -z "$PRESET_ID" ]; then
  echo "❌ 缺少 preset-id" >&2
  usage
  exit 2
fi

PACKAGE_NAME="${PRESET_ID}.tar.gz"

command -v sha256sum >/dev/null 2>&1 || command -v shasum >/dev/null 2>&1 || {
  echo "❌ 需要 sha256sum 或 shasum" >&2
  exit 1
}

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/dsh-onnx-install-XXXXXX")"
cleanup() { rm -rf "$WORK_DIR"; }
trap cleanup EXIT

echo "==> 安装 ${PRESET_ID}"

# 1. 拿到包
if [ -n "$PACKAGE_PATH" ]; then
  if [ ! -f "$PACKAGE_PATH" ]; then
    echo "❌ 本地包不存在：${PACKAGE_PATH}" >&2
    exit 1
  fi
  PACKAGE_FILE="$PACKAGE_PATH"
  echo "    使用本地包：${PACKAGE_FILE}"
else
  PACKAGE_FILE="${WORK_DIR}/${PACKAGE_NAME}"
  echo "    下载：${BASE_URL}/${PACKAGE_NAME}"
  if ! curl -fL --retry 3 --retry-delay 2 --connect-timeout 20 -o "$PACKAGE_FILE" "${BASE_URL}/${PACKAGE_NAME}"; then
    echo "❌ 下载失败：${BASE_URL}/${PACKAGE_NAME}" >&2
    echo "   内网机器可用 --package <本地文件> 直接安装。" >&2
    exit 1
  fi
fi

# 2. 解包到临时目录
STAGE="${WORK_DIR}/stage"
mkdir -p "$STAGE"
tar xzf "$PACKAGE_FILE" -C "$STAGE"
if [ ! -d "${STAGE}/model" ] || [ ! -f "${STAGE}/manifest.json" ]; then
  echo "❌ 包结构不对（缺 model/ 或 manifest.json）" >&2
  exit 1
fi

# 3. 逐文件校验 SHA-256
echo "    校验 SHA-256…"
# 从包内 manifest 同时取 presetId 与 target：
# - presetId：核对用户请求的模型
# - target：插件加载时的目录名，**必须与插件 manifest 的 target 逐字一致**
#   （插件按 <modelRoot>/<target> 找模型，名字差一点就找不到）
read_manifest_field() {
  python3 -c "import json,sys;print(json.load(open(sys.argv[1])).get(sys.argv[2],''))" \
    "${STAGE}/manifest.json" "$1" 2>/dev/null
}
TARGET_NAME="$(read_manifest_field presetId)"
TARGET_DIR="$(read_manifest_field target)"
if [ -z "$TARGET_NAME" ] || [ -z "$TARGET_DIR" ]; then
  echo "❌ 包内 manifest.json 解析失败（缺 presetId 或 target）" >&2
  exit 1
fi
# 用户要的 preset 与包里装的必须一致，否则装出来的东西名不副实。
if [ "$TARGET_NAME" != "$PRESET_ID" ]; then
  echo "❌ 包内模型是 ${TARGET_NAME}，与请求的 ${PRESET_ID} 不一致" >&2
  exit 1
fi
DEST="${INSTALL_DIR}/${TARGET_DIR}"

if ! python3 - "${STAGE}/manifest.json" "${STAGE}/model" <<'PYEOF'
import hashlib, json, sys
manifest_path, model_dir = sys.argv[1], sys.argv[2]
with open(manifest_path, encoding="utf-8") as handle:
    manifest = json.load(handle)
bad = []
for entry in manifest["files"]:
    path = f"{model_dir}/{entry['path']}"
    try:
        with open(path, "rb") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        bad.append(f"{entry['path']}（缺失）")
        continue
    if digest != entry["sha256"]:
        bad.append(f"{entry['path']}（哈希不符）")
if bad:
    for item in bad:
        print(f"    ❌ {item}")
    sys.exit(1)
print(f"    ✅ {len(manifest['files'])} 个文件哈希全部匹配")
PYEOF
then
  echo "❌ 校验失败，不发布" >&2
  exit 1
fi

# 4. 原子发布
if [ -e "$DEST" ]; then
  if [ "$FORCE" -ne 1 ]; then
    echo "❌ 目标已存在：${DEST}（加 --force 覆盖）" >&2
    exit 1
  fi
  rm -rf "$DEST"
fi
mkdir -p "$INSTALL_DIR"
mv "${STAGE}/model" "$DEST"

echo "    ✅ 已安装到 ${DEST}"
echo
echo "在 DSH 设置页把「向量后端」设为「插件自带 ONNX」，并把向量模型选成 ${PRESET_ID}。"
