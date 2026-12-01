# dsh-onnx-models

DSH 工具按需加载插件（[`dsh-tool-registry`](../)）的**本地 ONNX 嵌入模型分发仓库**。

内网机器访问不了 Hugging Face / hf-mirror 时，从这里拿权重：一键下载 → 校验 → 装好，
**全程不需要外网**（npm registry 可达即可，推理运行时由插件自己 `npm install`）。

## 四个模型

| preset-id | 模型 | 维度 | 池化 | 原始体积 | 分发包 | 许可证 |
|---|---|---|---|---|---|---|
| `local-bge-small-zh` | `Xenova/bge-small-zh-v1.5` | 512 | cls | 91.0 MiB | **52.9 MiB** | MIT |
| `local-bge-base-zh` | `Xenova/bge-base-zh-v1.5` | 768 | cls | 388.6 MiB | **226.0 MiB** | MIT |
| `local-minilm-multilingual` | `Xenova/paraphrase-multilingual-MiniLM-L12-v2` | 384 | mean | 464.8 MiB | **414.9 MiB** | Apache-2.0 |
| `local-bge-m3` | `Xenova/bge-m3` | 1024 | cls | 2178.7 MiB | **1.24 GiB** | MIT |

### Release 分布

| Release | 资产 |
|---|---|
| `v0.8.0` | `local-bge-small-zh.tar.gz` (52.9 MiB) · `local-bge-base-zh.tar.gz` (226.0 MiB) · `local-minilm-multilingual.tar.gz` (414.9 MiB) · `local-bge-m3.tar.gz` (1.24 GiB) |

**一个 tag = 一套完整资产集。** 插件按 `<base>/<presetId>.tar.gz` 单直链取包，
所以资产必须都在同一个 tag 里——分散在多个 tag 会 404。
Release 资产各自独立下载，bge-m3 的 1.24 GiB 不会拖慢小模型。

> `v0.8.0-bge-m3` 这个历史 tag 保留着同一份 bge-m3 资产（哈希一致），
> 但**不要再用**——插件的镜像源只指向一个 tag。

### v0.8.0 资产 SHA-256

内网机可对下载到的包做二次校验（防止 CDN 传输损坏）：

```
f836d8f7582af479900a23175fa68a2a79a4fbca0d26316e7c07b260d6a63beb  local-bge-small-zh.tar.gz
47db7bf40a11dda3a4fc998bfe4655736a487ed181ac3495728d73e9fe8ea5e7  local-bge-base-zh.tar.gz
0ca9edd16ef172e3e79fb594f8b1197bc0e495876ab17430c12f2e239a52316e  local-minilm-multilingual.tar.gz
a5edc4111890fcac2930dc51148495bbd37ee3418b36abb9248070972c8a8f89  local-bge-m3.tar.gz
```

> 注意：这些是 **tar.gz 包**的哈希，与包内模型文件的哈希是两回事。
> 模型文件逐个的 SHA-256 在包内 `manifest.json` 里，安装脚本会逐个核对。

全部是 **fp32**（未量化）。实测 q8/int8 量化会让检索 Top1 排序失真，不做分发。

## 安装

### 方式一：脚本（推荐）

```bash
# 从 GitHub Release 下载并安装
./scripts/install-model.sh local-bge-small-zh

# 内网完全无外网：先在有外网的机器下载 tar.gz，拷进去再装
./scripts/install-model.sh local-bge-small-zh --package ./local-bge-small-zh.tar.gz

# 装到别的目录
./scripts/install-model.sh local-bge-base-zh --dir /opt/models
```

脚本行为：
- 解包后**逐文件核对 SHA-256**（对照包内 `manifest.json`），任一不符即**不发布**并退出 1；
- **原子发布**：全对才 rename 到目标目录；目标已存在时拒绝（需 `--force`）；
- 包内模型与请求的 preset-id 不一致时拒绝。

安装后的目录形如 `~/models/onnx-bge-small-zh/`，插件按这个路径加载。

### 方式二：手工

```bash
curl -fLO https://github.com/huangzhixin0420/dsh-onnx-models/releases/download/v0.8.0/local-bge-small-zh.tar.gz
tar xzf local-bge-small-zh.tar.gz
mv model ~/models/onnx-bge-small-zh
```

包内结构：

```
model/                 模型文件（config.json / tokenizer.json / onnx/model.onnx …）
manifest.json          该模型的文件清单 + 逐文件 SHA-256
LICENSE                许可证全文
```

## 在 DSH 里启用

1. 设置页 → **向量后端** 选「插件自带 ONNX」；
2. **向量模型** 选对应 preset；
3. 打开**向量检索**开关。

插件会自己装推理运行时（`@huggingface/transformers@4.2.0`，约 381 MB，`npm ci` 约 1.5 秒），
然后校验「权重 + 运行时」两者都在位。

## 在插件里直接用这个源（不用手工装）

插件的「向量后端」选「插件自带 ONNX」后，**模型源（镜像地址）** 填：

```
https://github.com/huangzhixin0420/dsh-onnx-models/releases/download/v0.8.0
```

插件会下 `<presetId>.tar.gz`、解包、逐文件核对 SHA-256，然后原子发布到
`<模型根目录>/<target>`。断点续传走 HTTP Range。

四个模型的资产都在 `v0.8.0` 里，镜像地址统一用那一档。

> 插件 0.8.4 起：镜像返回 404 时会自动回退到 Hugging Face 官方源，
> 镜像缺某个资产不会导致完全不可用。

## 仓库维护

```bash
# 从 HF 镜像抓模型并重新打包（会逐文件核对 SHA-256）
python3 scripts/fetch-models.py --all
python3 scripts/fetch-models.py --model bge-small-zh-v1.5
```

`manifest.json` 是**唯一真源**：里面的 repo / revision / 文件大小 / SHA-256
与插件 `lib/onnx/model-manifest.js` 逐字段一致，改了一边要同步另一边。

模型从**固定 revision** 拉（不是 `main`），所以权重不会漂移、哈希不会失效。

## 目录

```
manifest.json              分发清单（repo/revision/文件哈希）
licenses/                  上游许可证全文（MIT / Apache-2.0）
models/                    模型落地目录（git 仓库只放脚本与清单，不放权重）
scripts/fetch-models.py     从 HF 镜像抓取 + 校验 + 打包
scripts/install-model.sh    安装（下载/本地包 → 校验 → 原子发布）
dist/                      打包产物（gitignore）
```

## 授权

- BGE 系列（`bge-small-zh-v1.5` / `bge-base-zh-v1.5` / `bge-m3`）：MIT，见 `licenses/LICENSE-MIT-BGE.txt`
- MiniLM（`paraphrase-multilingual-MiniLM-L12-v2`）：Apache-2.0，见 `licenses/LICENSE-Apache-2.0.txt`

权重本身来自 Hugging Face 上 `Xenova/*` 的 ONNX 转换版，上游分别是
`BAAI/*`（MIT）与 `sentence-transformers/*`（Apache-2.0）。
