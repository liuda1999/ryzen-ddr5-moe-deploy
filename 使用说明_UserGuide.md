# 本地大模型服务 —— 使用说明（Qwen4-35B-A3B，0.4.2）

> 面向使用者：如何安装、启动、调用与排查。调优数据与原理见
> [`参数阶梯手册_TierManual.md`](参数阶梯手册_TierManual.md)，模型获取见
> [`llama.cpp/models/下载模型.md`](llama.cpp/models/下载模型.md)。

> **当前验收基线（32K/64K 档，Ryzen 9 9950X + 64 GB DDR5-6000 + GTX 1060 3 GB）**：
> 生成 **19.9\~22 t/s**（短提示 20\~22、34K 上下文 19.9），prefill 1.5K 提示约 **200 t/s**、
> 34K 提示 **153.8 t/s**；CPU 16 线程约 50%；不装显卡/CUDA 时解码仍约 20 t/s。

---

## 一、这是什么

双击 `启动大模型_StartModel.bat` 即可获得一个本地 OpenAI 兼容的推理服务：
自动做环境检查、模型检测/下载、内存与档位选择、启动服务、预热模型、生成访问密钥并打印地址；
再运行一次脚本即可关闭服务并释放内存。

当前主力模型是 **Qwen4-35B-A3B**（社区 heretic + uncensored 量化版，文件 33.54 GB，
`--load-mode none` 下常驻内存约 25 GB）。MoE 每 token 只激活 8/256 个专家；
启动器按 40\~42 GB 保守预算做内存检查，建议 **64 GB** 内存。

---

## 二、运行环境要求

| 项目 | 要求 |
|---|---|
| 系统 | Windows 10 / 11 x64 |
| CPU | 支持 AVX-512 的 x86-64（Zen 5 标定；包内 9 个 CPU 变体自动择优） |
| 内存 | **64 GB 推荐**（Q4_K_M；脚本保守预算 40\~42 GB，32 GB 会被拦截）；Q3_K_M 48 GB 起（预算 34\~36 GB） |
| 磁盘 | 约 36 GB（Q4_K_M 33.54 + MTP 头 1.27 + 程序） |
| 显卡 | **可选**：NVIDIA 独显 + CUDA 12.x 运行库 + `ggml-cuda.dll`。显存 < 8GB 仅加速 prefill（首字更快）；**显存 ≥ 8GB 解码自动启用混合卸载加速**（0.4.2 起）；不装也能纯 CPU 解码约 20 t/s |
| 运行时 | 无需安装：VC++ 运行库随包附带，PowerShell / curl 为系统自带 |

**EXPO 建议开启**：DDR5 默认 4800 → 开启 EXPO 6000 约 +25% 带宽，带宽瓶颈的解码阶段近乎线性受益。

---

## 三、依赖说明

### 3.1 VC++ 运行时 —— 已随包附带

`llama.cpp\build-zen5\bin\` 内已带 `concrt140.dll` / `msvcp140.dll` / `vcruntime140*.dll`
等 App-local 运行时，不要求安装 Visual Studio 或独立 VC++ 可再发行包。

### 3.2 系统 DLL —— 无需处理

依赖仅限 Windows 系统自带组件（kernel32 / ws2_32 / bcrypt 等）。可用
`python _维护脚本\check_deps.py` 查看构建产物的全部外部 DLL 依赖。

### 3.3 可选组件：CUDA 后端

| 组件 | 说明 |
|---|---|
| NVIDIA 显卡驱动 | 提供 `nvcuda.dll` |
| CUDA 运行库（cublas 等 3 个 DLL，约 770 MB） | 不随驱动安装；本机若装过 CUDA / PyTorch，把其 bin 目录加入 `PATH` 即可 |
| `ggml-cuda.dll` | 放入 `llama.cpp\build-zen5\bin\`；必须与内核 API 版本一致（当前 API 3），否则自动退回纯 CPU |

`环境检查_EnvCheck.bat` 第 11 项「GPU 支持自检」会逐条提示缺什么。
**不装 CUDA 不影响使用**：启动脚本自动退回 CPU prefill，解码仍约 20 t/s。
GPU 在 Qwen4 上只承担 **prefill（批处理）**；解码与 MTP 草稿都在 CPU（16 线程）。

---

## 四、快速开始

### 第 1 步：整体复制

把整个项目文件夹复制到本机任意位置（建议英文路径；中文路径已验证可用）。

### 第 2 步：双击启动（首次会自动引导下载模型）

1. **环境与安全检查**：10 项检查，有失败会直接拦住并说明原因；
2. **模型检查**：没有模型时弹出下载菜单：
   `1 = Q3_K_M（约 29 GB）`、`2 = Q4_K_M（约 33.5 GB，推荐）`、
   `3 = MTP 加速头（约 1.9 GB，建议一起下）`；已有模型或 `-hcq8` 优化版则跳过；
3. **选择档位**：直接回车使用推荐档位（32K 短任务档；档位只改上下文上限）；
4. **深度思考**：直接回车 = 关闭（响应更快）。

启动后显示「启动成功 / STARTED」、本机与局域网地址、API 密钥（自动复制到剪贴板）。
首次约 30\~90 秒完成加载与预热。

```bat
启动大模型_StartModel.bat                 :: 交互：未运行则启动，已运行则关闭
启动大模型_StartModel.bat start 1         :: 直接启动（档位 1=32K）
启动大模型_StartModel.bat start 1 quiet   :: 静默启动（不询问/不打开网页）
启动大模型_StartModel.bat start 2 nothink :: 指定档位并关闭深度思考
启动大模型_StartModel.bat stop            :: 停止服务并释放内存
启动大模型_StartModel.bat restart 1       :: 重启
启动大模型_StartModel.bat status          :: 查看状态（PID / 内存 / 档位 / 地址）
启动大模型_StartModel.bat check           :: 只做环境与安全检查
启动大模型_StartModel.bat menu            :: 服务运行时打开管理菜单（重启/网页/日志）
```

### 第 3 步（可选）：局域网其它设备访问

服务默认绑定 `0.0.0.0:35035`，但必须带密钥。首次启动已自动生成 `api-key.txt`。

```bat
:: 以管理员身份运行一次，放行防火墙入站端口 35035
开放局域网端口_OpenLanPort.bat
:: 其它设备访问 http://<本机局域网IP>:35035 ，请求头带 Authorization: Bearer <密钥>
```

撤销放行：再次运行同一脚本选 2。安全提示见 README「局域网访问」。

### 第 4 步：速度优化（自动生效，无需配置）

- **MTP 投机加速**：模型目录放入 `mtp-Qwen4-...-Q4_K_M.gguf`（1.27 GB，优先）或
  `mtp-Qwen4-...-Q8_0.gguf`（1.88 GB，回退）即自动启用（`--spec-draft-n-max 1`），
  32K 短提示约 22 t/s；缺失时回落纯 CPU 约 20 t/s。
- **GPU 的定位**：启动器设置 `GGML_OP_OFFLOAD_MIN_BATCH=128` —— prefill 走 GPU，
  decode 留 CPU（若不设，默认阈值 32 会让解码误入 CUDA 零拷贝路径、显存占 1 GB 反而慢 23%）。
  草稿默认放 CPU（`--spec-draft-ngl 0`）以让出显存；整层 GPU 卸载对 Qwen4 实测负优化
  （3.9 t/s），脚本已自动跳过；`GPU_MODE=manual` 可强制，不推荐。
- **线程与批量**：Qwen4 自动选 **16 线程**（解码 CPU 约 50%）、`-ub 2048`、`--parallel 1`、
  `--load-mode none`（避免首次大提示缺页；启动多约 3 秒、常驻约 25 GB）。
- **视觉组件（默认不包含，可选）**：默认纯文本运行。需要图片理解时，下载
  `mmproj-Qwen4-35B-A3B-heretic-uncensored-BF16.gguf`（0.84 GB，链接与完整接入/API 示例见
  README 5.1 或 `llama.cpp\models\下载模型.md`），放入 `llama.cpp\models\` 后重启服务，
  启动器会自动加 `--mmproj ... --no-mmproj-offload` 并加载视觉塔（实测图片理解可用）。
  加载后纯文本 prefill 约慢 12%；移除该文件并重启即恢复纯文本。

---

## 五、路径与文件名

| 路径 | 说明 |
|---|---|
| `启动大模型_StartModel.bat` | 主入口（GBK 编码 + CRLF；请用生成器修改，不要用记事本直接改） |
| `环境检查_EnvCheck.bat` | 11 项体检（含 GPU 支持自检、内存档位可行性） |
| `api-key.txt` | 访问密钥（首次启动自动生成；可手工加多行做轮换） |
| `logs\` | 服务日志与维护脚本输出；`server.pid` 记录当前运行参数 |
| `llama.cpp\models\` | 模型目录：`Qwen4-...-Q4_K_M.gguf`（官方原版）、`...-hcq8.gguf`（本地优化，优先）、`mtp-...gguf`、mmproj 等 |
| `llama.cpp\build-zen5\bin\` | 运行产物：`llama-server.exe`、`llama.dll`（定制 Qwen4 内核）、CPU 变体 DLL、可选 CUDA 后端 |

**换模型**：把对应 `.gguf` 放进 `llama.cpp\models\` 即自动识别（优先级：
Qwen4 Q4_K_M-hcq8 → Qwen4 Q4_K_M → Qwen4 Q3_K_M）。**无需改脚本**。

**精简**：删除 `-hcq8` 文件会回落到官方 Q4_K_M（速度 -7% 左右）。
关于 Qwen3.6 的部署配置与历史数据，请查看之前版本（v0.4.0 及更早 Releases / `_维护脚本/releases/`）。

**改脚本的正确姿势**：所有 `.bat` 为 GBK + CRLF。修改 `_维护脚本\gen_toggle.py` /
`gen_check.py` 后执行：

```bat
python _维护脚本\gen_toggle.py
python _维护脚本\gen_check.py
python _维护脚本\gen_firewall.py
```

---

## 六、接口使用与密钥

- 地址：`http://127.0.0.1:35035`（网页控制台） / `http://127.0.0.1:35035/v1`（OpenAI 兼容 API）
- 鉴权：请求头 `Authorization: Bearer <api-key.txt 中的密钥>`；区分大小写、不要加 `sk-` 前缀；
  客户端「模型名」留空即可。
- `max_tokens`：建议不超过「当前档位 ctx − 输入 token」，脚本按 ctx÷4 给出参考值。
- 思考链：`--reasoning off`（默认）或 `think` 开启；思考 token 也计入输出预算。

示例：

```bat
curl -H "Authorization: Bearer <你的密钥>" ^
     http://127.0.0.1:35035/v1/chat/completions ^
     -H "Content-Type: application/json" ^
     -d "{\"messages\":[{\"role\":\"user\",\"content\":\"你好\"}]}"
```

---

## 七、常见问题

| 现象 | 原因与处理 |
|---|---|
| 首次回答慢 | 客户端可能注入了上万 token 的系统提示（实测 34K token）；看日志 `prompt eval time` / `n_tokens`。GPU prefill 约 154\~200 t/s，34K 首次约 3.7 分钟；输入超过 32K 请用 64K 档（档位 3） |
| 启动失败提示 GPU 相关 | 多半是 `ggml-cuda.dll` 与内核 API 版本不匹配或缺 CUDA 运行库；脚本会自动退回 CPU prefill，也可 `--device none` / 删掉 `ggml-cuda.dll` 强制纯 CPU |
| 显存被占但速度没变快 | 正常：Qwen4 解码在 CPU；显存用于 prefill 缓冲。若见到 1 GB 计算缓冲 + 利用率 20\~40% 且速度反而慢，是未设置 `GGML_OP_OFFLOAD_MIN_BATCH=128`（新版启动器已内置） |
| 加速头缺失提示 | 可选组件：不装 MTP 头时仍有约 20 t/s |
| 速度远低于 20 t/s | 确认内存双通道 + EXPO 6000 已开；确认模型为 `-hcq8` 或 Q4_K_M；确认线程为 16、`-ub` 2048；CPU 是否被其它程序占用；`diag_speed.py` 可一键诊断 |
| 模型下载中断 | 重跑启动脚本会自动断点续传（`.part` 保留）；也可按 `下载模型.md` 手动下载 |
| 中文乱码 / 脚本异常 | 不要用记事本改 `.bat`；用 `_维护脚本` 中的生成器重新生成 |
| 局域网连不上 | 需管理员运行 `开放局域网端口_OpenLanPort.bat`、请求头带密钥、确认脚本 `HOST=0.0.0.0` |

---

## 八、授权提醒

本项目为「源码公开 + 非商业使用」：个人 / 科研 / 公益免费；任何商业用途须事先取得作者书面授权，
详见根目录 [`LICENSE`](LICENSE)。模型权重遵循其原始许可（见模型页面）。

---

## 九、关于 Qwen3.6 与历史版本

本文档只介绍当前 **Qwen4-35B-A3B** 版本。Qwen3.6 时代的部署配置、GPU 混合卸载方案与实测数据
请查看之前版本：GitHub Releases（v0.4.0 及更早）与 `_维护脚本/releases/`。
