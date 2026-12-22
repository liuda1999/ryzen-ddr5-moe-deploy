<div align="center">
<img src="assets/logo.jpg" alt="项目 Logo —— 星云中的双星与黑洞" width="200">
</div>

# 本地大模型 AI 服务 —— Qwen4-35B-A3B（MoE，32B 级）

> **核心目的**：把 **Qwen4-35B-A3B**（MoE 256 选 8，社区 heretic + uncensored 量化版）封装成
> **双击即用**的 Windows 本地推理套件：自动检测/下载模型、启动预热、密钥鉴权、局域网访问、
> 硬件自适应。不租云、不买专业卡、数据不出本机。
>
> **当前基线（0.4.2，32K 档，Ryzen 9 9950X + 64 GB DDR5-6000 + GTX 1060 3 GB）**：
> **短提示 20\~22 t/s、1.5K 上下文后约 20 t/s、34K 上下文 19.9 t/s；prefill 1.5K 提示约 200 t/s、34K 约 154 t/s**。
> 架构要点：**解码（decode）在本机 3GB 卡上走纯 CPU（16 线程），GPU 做 prefill；显存 ≥ 8GB 的设备解码自动启用混合卸载**；MTP 草稿在 CPU；投机解码可选叠加。
> 全部实测数据见 [`参数阶梯手册_TierManual.md`](参数阶梯手册_TierManual.md)。

> **【重要前提】本项目优化的是 Q4 级量化的 MoE 模型。**
> 全套标定（内存需求、速度与上下文结论）以 **Q4_K_M / Q3_K_M 这类 4-bit 级量化** 为基准。
> 不推荐 Q2_K / IQ2_S 等 2-bit 级量化：能跑，但输出质量与 Q4 级差距巨大，不是调参能弥补的。

[![Platform](https://img.shields.io/badge/platform-Windows%20x64-blue)](#三运行环境要求)
[![Hardware](https://img.shields.io/badge/hardware-Ryzen%20%2B%20DDR5-red)](#二原理与调优结论)
[![Goal](https://img.shields.io/badge/goal-20%2B%20token%2Fs%20%40%2032K-success)](#六档位速查)
[![Release](https://img.shields.io/badge/release-0.4.2-orange)](../../releases)
[![License](https://img.shields.io/badge/license-%E9%9D%9E%E5%95%86%E4%B8%9A%E6%8E%88%E6%9D%83%20%7C%20Non--Commercial-d43f3f)](LICENSE)

> **授权声明 / License**：源码公开，可自由阅读、修改并用于**个人与非商业**用途；
> **未经作者书面授权，不得用于任何商业用途**。详见 [`LICENSE`](LICENSE)。
> **Commercial use requires prior written permission from the author.**

> **版本变更 / Release notes**：各版本改动（0.1.0 → 0.4.2）见
> [`_维护脚本/releases/`](_维护脚本/releases/) 与 GitHub Releases；本文只讲**当前版本怎么用、为什么这么设计**。

---

## 一、这是什么

把 llama.cpp 封装成**双击即用**的本地 MoE 推理套件：模型下载、内存预算、指令集变体、
线程/批量标定、MTP 投机加速、启停、鉴权、局域网开放 —— 全部固化好，按本机硬件自动适配。

**为什么消费级内存能跑 35B**：MoE 每个 token 只激活少数专家（256 选 8），
内存不必一次读全 35B 参数；`--load-mode none` 下模型常驻约 25 GB，其余（20B 参数的
n-gram 嵌入表）仍按 token 所需行懒加载。

| 亮点 | 说明 |
|---|---|
| **免装运行库** | VC++ 运行时随包附带（App-local），不装 VS / Python 即可运行 |
| **32K 档 20 t/s+** | Qwen4 专用内核 + 本地 `-hcq8` 优化模型 + MTP 草稿（Q4_K_M）自动启用 |
| **GPU 只干对的活** | prefill 走 GPU（约 200 t/s，关掉约 129）、MTP 草稿与 decode 都在 CPU（16 线程） |
| **一个脚本管启停** | 未运行则启动、已运行则关闭；内置 10 项环境与安全检查 |
| **真就绪判定** | 轮询 `/health` 返回 200（模型真加载完）才算成功，不是端口通了就报成功 |
| **启动即预热** | 就绪后先发一个真实小请求，首次对话不再等首字 |
| **自动密钥 + 局域网** | 首次启动生成密钥、打印并复制到剪贴板；可选放行防火墙供局域网使用 |
| **思考链开关** | 默认关闭（快）；可一键开启深度思考 |
| **模型可替换** | 内置 Q3_K_M / Q4_K_M 下载与自动识别；`-hcq8` 本地优化版优先 |

> **当前实例**：`Qwen4-35B-A3B-heretic-uncensored-Q4_K_M-hcq8.gguf`（Qwen4 社区 heretic+uncensored
> 量化版，`qwen4exp` 架构：30 层 DeltaNet 循环 + 10 层 QSA 稀疏全注意力，256 选 8 MoE；文件 33.2 GiB /
> 常驻约 25 GB；为什么用社区版见「模型下载」节）。

---

## 二、原理与调优结论

### 2.1 一句话原理

MoE 每 token 只读少数专家，瓶颈是**内存能把权重喂多快**：

```
生成速度 ≈ 内存带宽 ÷ 每 token 需要读取的字节数
```

调优主线是**减少每 token 读取量**（量化布局优化 / 避免无效搬运）与**降低小算子同步开销**，
不是堆核心数或算力。

### 2.2 关键结论（2026-12-23 Qwen4 复测）

1. **线程 16 = 你设计的 8 核 16 线程**：Qwen4 图节点多，8 线程只占 32 线程 CPU 的约 25%；
   16 线程把 CPU 拉到约 50%（峰值 65%），TG 20.0 对 8 线程 20.6（差约 3%），PP 211 对 204。
   默认统一用 16 线程。
2. **`--op-offload` 默认阈值有坑（「显存占了但不加速」的根因）**：N 卡存在时权重默认落在
   `CUDA_Host` 页锁定零拷贝主机内存；fork 默认 `op_offload` 阈值 32 会把解码图约 101 个节点
   派到 CUDA0 读主机内存 —— 显存占 1 GB 计算缓冲、GPU 利用率 26\~42%，解码反而慢 23%
   （15.1 对 19.7 t/s）。启动器统一设 **`GGML_OP_OFFLOAD_MIN_BATCH=128`**：
   **prefill 真走 GPU**（PP 约 200 t/s），**decode 全留 CPU**。
3. **混合卸载按显存门槛自动分路（0.4.2 起，8GB+ 显存自动启用）**：GTX 1060 3GB 上
   `ngl=40 --cpu-moe` 仅 3.97 t/s；2026-12-23 对权重逐张量复算确认，塌方主因是
   「40 层权重 1246 MiB + output 410 MiB + KV + 计算缓冲 ≈ 3.3 GiB」超过 3 GiB 标称显存的
   贴顶分页（13.4 GiB 的 `per_layer_token_embd` n-gram 嵌入表属 LAYER_INPUT，恒在 CPU，
   不上 GPU）。启动脚本据此改为按显存分路：**显存 < 8GB** 保持纯 CPU 解码 + GPU prefill
   （判负区间）；**显存 ≥ 8GB 自动走混合卸载**（`ngl=40 --n-cpu-moe K`，K 按显存余量自动算，
   32GB 卡专家可全上），每层预算用 Qwen4 实测标定（非专家最大 47 MiB/层 + 非层固定 410 MiB）。
   `GPU_MODE=manual` 仍可强制指定。
4. **本地 `-hcq8` 模型**：GGUF 量化器遗留的 BF16/F32 张量（hc 超连接 4 件套 ×40 层约 676 MB、
   路由器 84 MB、indexer 26 MB 等）原本每 token 必读约 800 MB；原地转 Q8_0 后每 token
   少读约 400 MB（+7\~8%），文件还小 400 MB。生成脚本：`_维护脚本/requant_hc_q8.py`。
5. **CPU 后端 `get_rows_f32` 补丁**：DeltaNet 每层每 token 拷贝 2 MB 状态（30 层），原实现
   只按行并行、decode 只有 1 行 → 单线程拷贝约 13.5 ms/token。修改为「行数 < 线程数时按列
   并行」后 GET_ROWS 13.8 → 5.8 ms。
6. **MTP 投机解码（Q4_K_M 草稿、n_max=1）**：草稿放 CPU（`--spec-draft-ngl 0`），让出约
   0.9 GB 显存给 prefill；接受率 0.6\~0.92。`n_max=1` 最优（n_max=2 收益转负）。
7. **`-ub 2048` + `--load-mode none`**：草稿移到 CPU 后 3 GB 卡可跑满 UB 2048；`--load-mode none`
   消除 mmap 惰性缺页，首次大提示 prefill 167 → 205 t/s（+23%）。代价是启动多约 3 秒、
   常驻内存约 25 GB。
8. **`--parallel 1`**：默认 4 槽位会让并发请求互相抢占（实测第二请求被拖到 1.7 t/s）；
   单用户服务改为单槽位排队，行为确定。
9. **视觉组件默认不包含**：仓库、分发包与启动器不会自动下载 mmproj；默认按纯文本运行。
   需要图片理解时按 5.1 自行放入 Qwen4 专用 `mmproj-...-BF16.gguf` 即自动启用；
   加载后纯文本 PP 约慢 12%。旧 `mmproj-BF16.gguf` 为遗留文件，不会被加载。

### 2.3 硬件基准与 EXPO 自查

| 项目 | 基准配置 |
|---|---|
| CPU | Ryzen 9 9950X（Zen 5，16C/32T，AVX-512 + VNNI + VBMI）；下位替代 7950X（配置不用改，速度略低） |
| 内存 | 2 × 32 GB = 64 GB 双通道 DDR5-6000（Q4_K_M 常驻约 25 GB；脚本保守预算 40\~42 GB） |
| 显卡 | GTX 1060 3 GB（仅 prefill；无 N 卡 / 不装 CUDA 时解码仍约 20 t/s） |

**EXPO 是必开项**：4800 → 6000 是 +25% 带宽，在带宽瓶颈的解码阶段几乎线性收益。
自查：任务管理器 → 性能 → 内存 → 右下角「速度」；显示 4800 就是没开。

```powershell
Get-CimInstance Win32_PhysicalMemory |
  Select-Object DeviceLocator, Capacity, Speed, ConfiguredClockSpeed, PartNumber
```

---

## 三、运行环境要求

| 项目 | 要求 |
|---|---|
| 系统 | Windows 10 / 11 **x64** |
| CPU | 支持 AVX-512 的 x86-64（Zen 5 标定；包内含全部 CPU 变体，运行时自动择优） |
| 内存 | **64 GB 推荐**（Q4_K_M 常驻约 25 GB；启动器保守预算 40\~42 GB，32 GB 机器会被内存检查拦截）；Q3_K_M 48 GB 起（预算 34\~36 GB） |
| 磁盘 | 约 **36 GB**（Q4_K_M 33.54 + MTP 头 1.27 + 程序；Q3_K_M 约 31 GB） |
| 显卡 | **可选**：NVIDIA 独显（CUDA 12.x + `ggml-cuda.dll`）仅用于 prefill 加速；无卡纯 CPU 可用 |
| 视觉组件 | **可选，默认不包含**：默认纯文本运行；自行下载 Qwen4 专用 mmproj（0.84 GB）放入 `models\` 即自动启用，见 5.1 |
| 运行时 | **什么都不用装**（VC++ 运行库随包；PowerShell / curl 系统自带） |

| 显存 | 生成速度（32K 档，含 MTP） | 说明 |
|---|---|---|
| 无独显 / 核显 / A·I 卡 | **约 20 t/s** | 解码与草稿都在 CPU；prefill 由 CPU 承担 |
| NVIDIA（3 GB 实测） | **20\~22 t/s（34K 上下文 19.9），PP 154\~200 t/s** | 解码纯 CPU（16 线程）；GPU 仅 prefill；草稿在 CPU |

> 显存不再决定「层数」：Qwen4 的 DeltaNet 层上 GPU 实测负优化，整层卸载已自动跳过；
> GPU 只承担 prefill，不参与解码与草稿。

---

## 四、快速开始

**第 1 步 · 拿包**：下载 `ryzen-ddr5-moe-deploy-<版本>-no-model.zip`（Releases 附件）或
`git clone`。解压得到统一文件夹，**不含模型**（需按第五节下载）。

**第 2 步 · 双击 `启动大模型_StartModel.bat`**，首次会依次：

1. **环境与安全检查**（10 项，有失败直接拦住，最后报出显卡与内存）；
2. **检查模型** —— 没有就问你要 `1=Q3_K_M / 2=Q4_K_M / 3=MTP 加速头`，用系统 `curl`
   断点续传下载，已有则跳过（优先识别 `-hcq8` 优化版）；
3. **选档位** —— 直接回车用推荐值（32K 档）；
4. **深度思考** —— 直接回车 = 关闭（更快）。

约 30\~90 秒后显示「启动成功」并打印 API 信息，浏览器打开即可对话。

```bat
启动大模型_StartModel.bat            :: 再运行一次 = 关闭服务（释放内存）
启动大模型_StartModel.bat start 1    :: 直接启动（档位 1）
启动大模型_StartModel.bat start 1 quiet  :: 静默启动（不打开网页）
启动大模型_StartModel.bat menu       :: 重启 / 打开网页 / 查看日志
启动大模型_StartModel.bat status     :: 看服务状态与当前档位
启动大模型_StartModel.bat check      :: 只看环境与安全检查
```

**第 3 步 · 速度优化（自动，无需配置）**

- **MTP 投机加速**：模型目录存在 `mtp-...-Q4_K_M.gguf`（1.27 GB，优先）或
  `mtp-...-Q8_0.gguf`（1.88 GB，回退）时自动启用（`n_max=1`）；缺失时按纯 CPU 基线运行。
- **GPU 的定位**：只做 prefill（`GGML_OP_OFFLOAD_MIN_BATCH=128`）；解码与 MTP 草稿都在 CPU
  （`--spec-draft-ngl 0`）。CUDA 后端是可选件：不装时自动退回 CPU prefill，解码仍约 20 t/s。
  整层卸载（`GPU_MODE=manual`）对 Qwen4 不推荐。

<details>
<summary>CUDA 后端准备（可选：仅 prefill 加速需要）</summary>

| 需要什么 | 说明 |
|---|---|
| NVIDIA 显卡驱动 | 提供 `nvcuda.dll` |
| CUDA 运行库（3 个 DLL，≈770 MB） | 不随驱动安装；复用本机已有 CUDA / PyTorch 目录加进 `PATH` 即可 |
| `ggml-cuda.dll` | 本仓库构建产物或来自 llama.cpp Windows CUDA 预编译包，放入 `llama.cpp\build-zen5\bin\` |

`环境检查_EnvCheck.bat` 第 11 项「GPU 支持自检」会逐条提示缺什么。后端 API 版本须与本项目一致（当前 3）。
</details>

---

## 五、模型下载

来源：[aimeri/Qwen4-35B-A3B-heretic-uncensored-GGUF](https://hf-mirror.com/aimeri/Qwen4-35B-A3B-heretic-uncensored-GGUF)
（社区 heretic + uncensored 量化，`hf-mirror.com` 国内镜像）。

**为什么用社区版而不用官方版**：官方 [Qwen/Qwen4-35B-A3B](https://hf-mirror.com/Qwen/Qwen4-35B-A3B)
（Apache-2.0）只发布 BF16 safetensors（33 分片，**无 GGUF**），llama-server 无法直接加载；
且本项目声明的本地部署用途需要去除拒绝行为的版本 —— Heretic（自动化 abliteration）+
OpenUncensored 权重编辑，行为可审计（Q4_K_M 显式拒绝 1/100，官方对照 99/100），
质量损失可量化（KLD 0.0873、top-token 一致率 88.1%）。该 GGUF 声明 `qwen4exp`，
与本项目定制内核实现同名同源，拷入 models 目录即用。

| 文件 | 大小 | 建议 |
|---|---|---|
| [Qwen4-35B-A3B-heretic-uncensored-Q4_K_M.gguf](https://hf-mirror.com/aimeri/Qwen4-35B-A3B-heretic-uncensored-GGUF/resolve/main/Qwen4-35B-A3B-heretic-uncensored-Q4_K_M.gguf?download=true) | **33.54 GB**（常驻约 25） | **推荐**（64 GB 内存；脚本预算 40\~42 GB）；KLD 0.0873 / 一致率 88.1% |
| [Qwen4-35B-A3B-heretic-uncensored-Q3_K_M.gguf](https://hf-mirror.com/aimeri/Qwen4-35B-A3B-heretic-uncensored-GGUF/resolve/main/Qwen4-35B-A3B-heretic-uncensored-Q3_K_M.gguf?download=true) | 29.05 GB | 48 GB 内存起（预算 34\~36 GB）；质量略降（KLD 0.1905） |
| [mtp-Qwen4-35B-A3B-heretic-uncensored-Q8_0.gguf](https://hf-mirror.com/aimeri/Qwen4-35B-A3B-heretic-uncensored-GGUF/resolve/main/mtp-Qwen4-35B-A3B-heretic-uncensored-Q8_0.gguf?download=true) | 1.88 GB | MTP 加速头（回退版；本地优先用重定量化的 Q4_K_M 版 1.27 GB） |
| [mmproj-Qwen4-35B-A3B-heretic-uncensored-BF16.gguf](https://hf-mirror.com/aimeri/Qwen4-35B-A3B-heretic-uncensored-GGUF/resolve/main/mmproj-Qwen4-35B-A3B-heretic-uncensored-BF16.gguf?download=true) | 0.84 GB | 视觉组件（**默认不包含**；自行下载后按 5.1 放入 `models\` 即自动启用；加载会让纯文本 PP 慢约 12%） |

全部放到 `llama.cpp\models\`。精确字节数与校验见 [`下载模型.md`](llama.cpp/models/下载模型.md)。

> **本地优化件**：① 主模型 `...-Q4_K_M-hcq8.gguf`（BF16/F32 张量转 Q8_0，每 token 少读 400 MB，
> 启动器优先识别，由 `_维护脚本/requant_hc_q8.py` 生成）；② 加速头优先 `mtp-...-Q4_K_M.gguf`
> （由 Q8_0 经 `llama-quantize --allow-requantize` 重定量化，1.27 GB），官方 Q8_0 文件作回退。

### 5.1 视觉组件（图片理解，默认不包含，可自行接入）

**当前默认状态**：项目仓库、分发包与启动器的自动下载菜单都**不包含视觉组件**，服务默认以纯文本模式启动
（mmproj 缺失时 `环境检查_EnvCheck.bat` 第 5 项显示 `[警告/WARN] 未找到 mmproj`，不影响文本推理）。
`models\mmproj-BF16.gguf` 是旧模型遗留文件，不会被加载；Qwen4 只识别下列专用文件名。

| 项目 | 内容 |
|---|---|
| 文件 | `mmproj-Qwen4-35B-A3B-heretic-uncensored-BF16.gguf` |
| 下载链接 | [点击下载 / Download](https://hf-mirror.com/aimeri/Qwen4-35B-A3B-heretic-uncensored-GGUF/resolve/main/mmproj-Qwen4-35B-A3B-heretic-uncensored-BF16.gguf?download=true)（带 `?download=true`） |
| 原始 URL | `https://hf-mirror.com/aimeri/Qwen4-35B-A3B-heretic-uncensored-GGUF/resolve/main/mmproj-Qwen4-35B-A3B-heretic-uncensored-BF16.gguf?download=true` |
| 大小 / 精确字节 | 0.84 GB / 902,822,528 字节 |
| 放置位置 | `llama.cpp\models\mmproj-Qwen4-35B-A3B-heretic-uncensored-BF16.gguf` |

**接入步骤**

1. 下载上面的文件，按上表文件名放到 `llama.cpp\models\`（文件名必须完全一致）。
2. 重启服务：`启动大模型_StartModel.bat restart 1`（或先 stop 再 start）。启动器检测到该文件后
   会自动追加 `--mmproj ... --no-mmproj-offload`（视觉塔放系统内存，约 0.84 GB，不占独显显存）。
   日志出现 `loaded multimodal model` 即接入成功；也可以运行 `环境检查_EnvCheck.bat` 第 5 项确认。
3. 不需要图片理解时，移除或重命名该文件并重启，即恢复纯文本模式（默认状态）。

**调用方式**：使用 OpenAI 兼容接口，图片以 base64 data URI（`data:image/jpeg;base64,...`）或远程 URL 传入。

```bat
curl -H "Authorization: Bearer <你的密钥>" -H "Content-Type: application/json" ^
  http://127.0.0.1:35035/v1/chat/completions ^
  -d "{\"messages\":[{\"role\":\"user\",\"content\":[{\"type\":\"text\",\"text\":\"描述这张图片\"},{\"type\":\"image_url\",\"image_url\":{\"url\":\"data:image/jpeg;base64,<BASE64>\"}}]}],\"max_tokens\":512}"
```

```python
import base64, json, urllib.request

with open("logo.jpg", "rb") as f:
    b64 = base64.b64encode(f.read()).decode("ascii")

key = open("api-key.txt", encoding="utf-8").read().strip().splitlines()[-1]
body = {
    "messages": [{"role": "user", "content": [
        {"type": "text", "text": "描述这张图片"},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}},
    ]}],
    "max_tokens": 512,
    "temperature": 0,
}
req = urllib.request.Request(
    "http://127.0.0.1:35035/v1/chat/completions",
    data=json.dumps(body).encode(),
    headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
)
print(json.loads(urllib.request.urlopen(req, timeout=300).read())["choices"][0]["message"]["content"])
```

**注意事项**

- 加载视觉塔会让纯文本 prefill 慢约 12%；不需要图片时请保持文件不存在。
- 图片 token 计入上下文预算；图片较多或分辨率较高时注意当前档位的 `ctx` 与 `max_tokens`。
- 手动启动 `llama-server.exe` 的等价参数为 `--mmproj <文件> --no-mmproj-offload`；本项目启动脚本已自动处理。
- 当前仅支持视觉投影（图片理解），未提供音频 / 视频等其它模态组件。

---

## 六、档位速查

启动脚本按内存自动推荐档位（直接回车即用）。**档位只决定上下文上限**（Qwen4 不做 GPU 卸层，
速度与档位大小基本无关，长上下文时 decode 略降）。

| 档位 | 上下文 | 输出建议 max_tokens | 线程 | 需内存（Q3_K_M / Q4_K_M） |
|---|---|---|---|---|
| **1 短任务档** | **32K** | 8192 | 16 | 34 / 40 GB |
| 2 中档 | 48K | 12288 | 16 | 34 / 40 GB |
| **3 标准档** | **64K** | 16384 | 16 | 34 / 40 GB |
| 4 长文档档 | 96K | 24576 | 16 | 35 / 41 GB |
| 5 超长档 | 128K | 32768 | 16 | 35 / 41 GB |
| 6 长上下文档 | 160K | 40960 | 16 | 36 / 42 GB |
| 7 极限档 | 192K | 49152 | 16 | 36 / 42 GB |

> **全部 7 个档位已在 64 GB 基准机上实测启动成功**（2026-12-23）；档位 1 / 3 做了完整速度验收：
> 短提示 20\~22 t/s、1.5K 上下文后约 20 t/s、34K 提示 19.9 t/s、PP 153.8 t/s；
> 更高档位只验证了启动、配置与内存占用（常驻 30\~35 GB），填满上下文的 decode 速度未实测。
> 档位实际启动参数（Qwen4 自动设置）：`-ngl 0 --threads 16 --threads-batch 16 -ub 2048 -fa on
> --parallel 1 --load-mode none` + `--spec-draft-ngl 0`（草稿在 CPU）+ 环境变量
> `GGML_OP_OFFLOAD_MIN_BATCH=128` + MTP 草稿。
> 各档位的预算细节见 [`参数阶梯手册_TierManual.md`](参数阶梯手册_TierManual.md)。

**几条要知道的：**

- **速度看实际填充量**：长上下文下 decode 会略慢（KV 增长、QSA 索引开销）。
- **首字延迟看 prefill**：GPU 参与 prefill 时 1.5K 提示约 200 t/s、34K 提示约 154 t/s；
  没装 CUDA 时 prefill 由 CPU 承担（明显更慢，但解码仍约 20 t/s）。
- **34K 以上首次提示**：客户端注入大段系统提示/工具定义时，首次 prefill 需实打实处理这些 token
  （实测 34K 约 3.7 分钟）；之后同一前缀会复用槽位 KV 缓存。输入超过 32K 请选档位 3（64K）。
- **MTP 加速是锦上添花**：草稿在 CPU，去掉 MTP 仍约 20 t/s。
- **视觉组件默认未安装**：默认纯文本运行；按 5.1 自行放入 Qwen4 mmproj 后自动启用（纯文本 PP 约慢 12%）。

---

## 七、深度思考开关

```bat
启动大模型_StartModel.bat start 2 nothink    :: 关闭（默认，快）
启动大模型_StartModel.bat start 2 think      :: 开启
```

关闭后不生成思考链，答案相同但输出 token 少一个数量级。
服务端用 `--reasoning off`，只影响生成阶段；不支持思考链的模型无副作用。

---

## 八、API 使用

OpenAI 兼容，端口固定 **35035**（刻意避开 8080 / 8000 / 11434）。

| 用途 | 地址 |
|---|---|
| 网页控制台 | `http://127.0.0.1:35035` |
| OpenAI 兼容 API | `http://127.0.0.1:35035/v1` |

启动成功会打印地址与密钥，并复制密钥到剪贴板。

```bat
curl -H "Authorization: Bearer <你的密钥>" ^
     http://127.0.0.1:35035/v1/chat/completions ^
     -H "Content-Type: application/json" ^
     -d "{\"messages\":[{\"role\":\"user\",\"content\":\"你好\"}]}"
```

```python
from openai import OpenAI
client = OpenAI(base_url="http://127.0.0.1:35035/v1", api_key="<你的密钥>")
```

**密钥要点**：存在 `api-key.txt`，首次启动自动生成；**区分大小写、不要加 `sk-` 前缀**；
**只认请求头** `Authorization: Bearer`；客户端「模型名」留空即可。

**`max_tokens` 填多少**：上限 = 当前档位 ctx − 实际输入 token。脚本按 `ctx ÷ 4` 给出建议值
（见档位表与启动信息）。开思考时思考 token 也算在输出预算里。

### 局域网访问

```bat
:: 管理员身份运行一次，放行防火墙入站端口
开放局域网端口_OpenLanPort.bat
:: 其它设备用 http://<本机局域网IP>:35035 访问（需带密钥）
```

> ⚠️ 放行后同网段**任何拿到密钥的设备**都能占用你的 CPU 与内存。不可信 Wi-Fi 下建议把脚本里
> `HOST=0.0.0.0` 改回 `127.0.0.1`。规则用 `netsh advfirewall` 对**所有网络配置文件**生效，
> 且**不随项目删除而消失**，撤销用同一脚本的选项 2。

---

## 九、文档与目录

| 文档 | 面向 | 内容 |
|---|---|---|
| [`使用说明_UserGuide.md`](使用说明_UserGuide.md) | 使用者 | 安装、依赖、路径约定、常见问题排查 |
| [`参数阶梯手册_TierManual.md`](参数阶梯手册_TierManual.md) | 调优者 | 当前实测数据、内存换算、Qwen4 调优判决与踩坑 |
| [`部署说明_DeployNotes.txt`](部署说明_DeployNotes.txt) | 维护者 | 构建、内核改动、实测记录与发布 |
| [`分发包清单_PackageManifest.txt`](分发包清单_PackageManifest.txt) | 分发 | 每个文件的字节数 + SHA256 |
| [`llama.cpp/models/下载模型.md`](llama.cpp/models/下载模型.md) | 使用者 | 模型文件获取、精确字节数、校验 |
| [`_维护脚本/说明.md`](_维护脚本/说明.md) | 维护者 | 各脚本作用、踩坑记录 |

```
.
├── 启动大模型_StartModel.bat      ← 主入口：未运行则启动，已运行则关闭
├── 环境检查_EnvCheck.bat          ← 11 项体检（含 GPU 支持自检）
├── 开放局域网端口_OpenLanPort.bat ← 放行防火墙（管理员运行一次）
├── 重新编译_Rebuild.bat           ← 从源码重编（需 Visual Studio）
├── _维护脚本\                     ← 脚本生成器与维护工具（改 bat 请改这里）
└── llama.cpp\                     ← 源码 + 编译产物 + 模型目录
    ├── build-zen5\bin\            ← exe / dll（含定制 Qwen4 内核与 CPU 变体）
    └── models\                    ← 模型放这里（.gguf 不进仓库）
```

> 所有 `.bat` 都是 **GBK + CRLF**，**用记事本直接改会破坏编码导致中文乱码**。
> 正确做法是改生成器再重新生成：`python _维护脚本\gen_toggle.py`、`python _维护脚本\gen_check.py`。

---

## 十、已知限制

1. **仅 Windows x64**（`.bat` + PowerShell）。
2. **首次对话可能很慢**：客户端注入上万 token 的系统提示 / 工具定义时（实测 34K token），
   首次 prefill 需约 3.7 分钟（PP 153.8 t/s）；排查看 `logs\` 最新日志的 `prompt eval time` / `n_tokens =`。
3. **解码为纯 CPU（16 线程）**：GPU 只做 prefill；MTP 草稿也在 CPU；整层卸载对 Qwen4 实测
   负优化（3.97 t/s），已自动跳过；`GPU_MODE=manual` 可强制但不推荐。
4. **MTP 加速可选**：加速头缺失只是回落到纯 CPU 基线（约 20 t/s），不影响使用；
   `--spec-draft-n-max` 不要调大（1 最优，2 起收益转负）。
5. **档位验证范围**：7 个档位均已实测启动通过；速度实测覆盖 32K/64K 档（含 34K 上下文），
   96K 及以上档位只验证启动与内存占用，未做满上下文速度测试。
6. **单槽位服务**（`--parallel 1`）：并发请求排队处理，不会互相抢占。
7. **速度是特定硬件实测值**（9950X + DDR5-6000），换 CPU / 内存频率 / 量化级别后需重测。
8. **内置下载需要系统 `curl`**（Win10 1803+ 自带）；检测不到就提示手动下载，不卡启动。
9. **中文路径可用，仍建议英文路径**。
10. **内存带宽是天花板**：想更快只能加带宽（更高频 DDR5 / 双通道双 rank）。
11. **视觉组件默认不包含**：分发包与自动下载菜单均不提供 mmproj；需要图片理解请按 5.1 自行下载接入。

---

## 十一、许可证与免责

| 使用场景 | 是否需要授权 |
|---|---|
| 个人学习、研究、自用；学校 / 科研 / 公益的非营利使用；引用与评测 | **免费** |
| 修改、二次开发后用于上述非商业用途 | **免费**（保留 `LICENSE` 与版权声明） |
| 非商业再分发 | **免费**（完整保留 `LICENSE`，不得暗示作者背书） |
| **任何商业用途**（销售、搭售、生产环境、付费实施/托管、收费培训） | **须事先取得作者书面授权** |

> 商用请联系 GitHub [@liuda1999](https://github.com/liuda1999) 或开 Issue。完整条款见 [`LICENSE`](LICENSE)。
> 本许可**不是 OSI 认可的开源许可**，而是「源码公开 + 非商业使用」。

**第三方组件**：[llama.cpp](https://github.com/ggml-org/llama.cpp)（**MIT**，本仓库 `llama.cpp\`
为其源码快照与编译产物，**该部分可依 MIT 含商业使用**）；VC143 CRT / OpenMP 运行时（可再分发）；
**模型权重不在本仓库**，许可见模型页。`assets\` 下的 Logo 版权归作者，仅用于标识本项目。

**免责声明**：本项目按「现状」提供，不对推理结果准确性、服务稳定性或由此产生的损失负责。
对外服务请保留密钥鉴权，不要暴露到公网。

---

## 附：关于 Qwen3.6 与历史版本

本文档只介绍当前 **Qwen4-35B-A3B** 版本的部署配置。Qwen3.6 时代的部署参数、GPU 混合卸载方案
与实测数据已不再适用于当前版本，请查看之前版本：GitHub Releases（**v0.4.0 及更早**）以及
[`_维护脚本/releases/`](_维护脚本/releases/) 中的历史发布说明。
