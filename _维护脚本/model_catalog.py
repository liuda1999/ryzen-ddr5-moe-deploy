# -*- coding: utf-8 -*-
"""官方模型文件的精确字节数 —— 全项目唯一事实源。

当前主力模型（2026-12-22 升级）：
  Qwen4-35B-A3B-heretic-uncensored，来源 aimeri/Qwen4-35B-A3B-heretic-uncensored-GGUF，
  以 hf-mirror.com 直链响应头 Content-Length 为准（2026-12-22 核对）。
  Q4_K_M 直链: https://hf-mirror.com/aimeri/Qwen4-35B-A3B-heretic-uncensored-GGUF/resolve/main/Qwen4-35B-A3B-heretic-uncensored-Q4_K_M.gguf?download=true
  mmproj 直链: https://hf-mirror.com/aimeri/Qwen4-35B-A3B-heretic-uncensored-GGUF/resolve/main/mmproj-Qwen4-35B-A3B-heretic-uncensored-BF16.gguf?download=true
  本表只记官方发布文件；本地优化件（-hcq8.gguf、mtp-...-Q4_K_M.gguf）由脚本生成，见 requant_hc_q8.py。

为什么用社区量化版而不用官方版（README「模型下载」节有完整解释）：
  1) 官方 Qwen/Qwen4-35B-A3B 只发布 BF16 safetensors（33 个分片、无 GGUF），
     llama-server 无法直接加载；自行转换需 ~111 GB 磁盘且产物是标准非动态量化。
  2) 本项目目标是 Windows CPU+GPU 混合推理，需要单文件 GGUF 直接热加载。
  3) 行为需求：官方模型带完整对齐/拒绝行为；本项目声明的本地部署用途需要
     去除拒绝行为的版本 —— heretic（自动化 abliteration）+ OpenUncensored 权重编辑，
     且该仓库提供了逐量化 KLD / top-token 一致性数据（Q4_K_M KLD 0.0873、88.1%），
     质量损失可量化、可审计。

历史版本（Qwen3.6，2026-11-11 核对，已退役仅作回滚兼容）：
  Qwen3.6-35B-A3B-UD-Q4_K_M.gguf = 22134528992
  Qwen3.6-35B-A3B-UD-IQ3_S.gguf  = 13676723168
  mmproj-BF16.gguf               = 902822624

引用方（改这里必须全部同步，CI 的 check_manifest.py 会逐项核对）：
  - _维护脚本/make_manifest.py          写入分发包清单（参考值）
  - _维护脚本/check_manifest.py         CI 交叉核对
  - _维护脚本/gen_toggle.py             -> 启动大模型_StartModel.bat 的 DL_BYTES
  - llama.cpp/models/下载模型.md        第四节「精确字节数」表
  - README.md / 使用说明_UserGuide.md   里的 GB 数是约数，不参与精确核对
"""

# 文件名 -> 官方发布的精确字节数
MODELS = {
    "Qwen4-35B-A3B-heretic-uncensored-Q4_K_M.gguf": 36007915296,
    "Qwen4-35B-A3B-heretic-uncensored-Q3_K_M.gguf": 29048844064,
    "mtp-Qwen4-35B-A3B-heretic-uncensored-Q8_0.gguf": 2018664576,
    "mmproj-Qwen4-35B-A3B-heretic-uncensored-BF16.gguf": 902822528,
}

# 主模型二选一；MTP 加速头与 mmproj 属可选组件（缺失回落基线速度 / 纯文本）
PRIMARY_MODELS = (
    "Qwen4-35B-A3B-heretic-uncensored-Q4_K_M.gguf",
    "Qwen4-35B-A3B-heretic-uncensored-Q3_K_M.gguf",
)

# 可选组件：清单中标 *，缺失不算缺件（MTP 缺 = 基线速度，mmproj 缺 = 纯文本）
OPTIONAL_MODELS = (
    "mtp-Qwen4-35B-A3B-heretic-uncensored-Q8_0.gguf",
    "mmproj-Qwen4-35B-A3B-heretic-uncensored-BF16.gguf",
)

# 启动脚本下载菜单覆盖的文件（主模型 + MTP 加速头）。
# mmproj 属后续阶段手动下载，不在菜单里，因此不进 DL_BYTES 校验集合。
DOWNLOAD_MENU_MODELS = PRIMARY_MODELS + (
    "mtp-Qwen4-35B-A3B-heretic-uncensored-Q8_0.gguf",
)

# 判定「明显截断」的相对阈值：实际体积不足官方值一半才算下载不完整。
# 不能用固定的 1 GiB —— mmproj-BF16.gguf 官方只有约 0.84 GiB，
# 固定阈值会把合法文件判成损坏。
# verify_package.py 因需在目标机自包含运行，独立写了同值常量；
# check_manifest.py 会核对两边一致。
TRUNCATE_RATIO = 0.5

# 清单里的路径分隔符固定为反斜杠。用 chr(92) 拼，避免源码里出现
# 容易看错的反斜杠转义（清单是 Windows cmd 生态，路径一直用反斜杠）。
SEP = chr(92)
MODEL_DIR = SEP.join(("llama.cpp", "models"))


def model_rel(name):
    """返回清单里使用的相对路径，例如 llama.cpp\\models\\xxx.gguf。"""
    return MODEL_DIR + SEP + name
