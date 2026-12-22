# 参数阶梯手册（0.4.2 · Qwen4-35B-A3B）

> 面向调优者与维护者：当前 **Qwen4-35B-A3B** 版本的配置、实测数据、内存预算、调优判决与踩坑记录。
> 本文只涵盖 Qwen4；Qwen3.6 相关配置与数据请查看之前版本（v0.4.0 及更早 Releases / `_维护脚本/releases/`）。

---

## 0. 一句话结论

- **当前模型**：Qwen4-35B-A3B-heretic-uncensored（`qwen4exp`：30 层 DeltaNet 循环 + 10 层 QSA 稀疏全注意力，
  256 选 8 MoE），本地优化版 `-Q4_K_M-hcq8.gguf` 优先。
- **执行路径**：**解码（decode）纯 CPU（16 线程）；GPU 只做 prefill；MTP 草稿在 CPU**。
- **0.4.1 复测**（9950X + DDR5-6000 + GTX 1060 3 GB）：
  短提示 **20\~22 t/s**、1.5K 上下文后 **约 20 t/s**、34K 上下文 **19.9 t/s**；
  prefill（PP）1.5K 提示 **约 200 t/s**、16K **181.6 t/s**、34K **153.8 t/s**；
  解码 CPU 占用平均 **51% / 峰值 65%**（16 线程），prefill 阶段 GPU 利用率 100%。
- **验收线**：32K 档、生成 ≥20 t/s —— **已达成**（34K 实际填充下仍为 19.9 t/s）。

---

## 1. 平台声明

| 项目 | 基准配置 |
|---|---|
| CPU | AMD Ryzen 9 9950X（Zen 5，16C/32T，AVX-512 + VNNI + VBMI）；7950X 可直接运行，速度略低 |
| 内存 | 2 × 32 GB DDR5-6000 双通道（EXPO 开启）；Q4_K_M `--load-mode none` 常驻约 25 GB |
| 显卡 | GTX 1060 3 GB（仅 prefill；不装 CUDA 时纯 CPU 解码仍约 20 t/s） |
| 系统 | Windows 10 / 11 x64 |

换 CPU / 内存频率 / 量化级别后请重新测量；包内含全部 CPU 变体 DLL 自动择优（本机命中 `icelake`，
`cascadelake.dll` 已停用为 `.disabled`，因为 9950X 支持 VBMI 且需 VNNI 路径）。

---

## 2. 档位表与内存预算

| 档位 | 上下文 | 输出建议 max_tokens | 线程 | 需内存（Q3_K_M / Q4_K_M） | 实测状态 |
|---|---|---|---|---|---|
| **1 短任务档** | **32768** | 8192 | 16 | 34 / 40 GB | **启动通过；20\~22 t/s** |
| 2 中档 | 49152 | 12288 | 16 | 34 / 40 GB | **启动通过**（速度未实测） |
| 3 标准档 | 65536 | 16384 | 16 | 34 / 40 GB | **启动通过；16K/34K 上下文速度已测** |
| 4 长文档档 | 98304 | 24576 | 16 | 35 / 41 GB | **启动通过**（常驻内存未满载测试） |
| 5 超长档 | 131072 | 32768 | 16 | 35 / 41 GB | **启动通过，常驻 30.3 GB** |
| 6 长上下文档 | 163840 | 40960 | 16 | 36 / 42 GB | **启动通过，常驻 32.6 GB** |
| 7 极限档 | 196608 | 49152 | 16 | 36 / 42 GB | **启动通过，常驻 34.9 GB** |

**内存口径**（启动脚本 `:NEED_FOR_CTX`）：模型体积 + KV（每 64K 约 1 GiB）+ 2 GiB 总线缓冲；
存在 MTP 加速头时再 +2 GiB；`--load-mode none` 再 +1 GiB（全量私有内存，避免缺页）。
Q4_K_M 文件 33.5 GB、实际常驻约 25 GB（20B 参数 n-gram 表仍懒加载），但脚本按文件体积保守
预算，Q4_K_M 为 **40\~42 GB 总内存**、Q3_K_M 为 **34\~36 GB**；32 GB 机器会被内存检查拦截。

**档位只决定上下文大小**：Qwen4 不做 GPU 逐层卸载，速度不随档位层数变化；长上下文时 decode 略慢
（KV 增长与 QSA 索引开销）。

**手动启动参数（Qwen4 由脚本自动设置）**：

```
-ngl 0 --threads 16 --threads-batch 16 -ub 2048 -fa on --parallel 1 --load-mode none
环境变量 GGML_OP_OFFLOAD_MIN_BATCH=128
可选 MTP：--model-draft mtp-...-Q4_K_M.gguf --spec-type draft-mtp --spec-draft-n-max 1 --spec-draft-ngl 0
```

---

## 3. Qwen4 调优判决与实测记录（2026-12-22）

### 3.1 GPU 的用法：3GB 判负只做 prefill，8GB+ 自动混合卸载（0.4.2 修订）

| 配置（32K，8 线程，hcq8 模型） | PP（t/s） | TG（t/s） | GPU 利用率 / 显存 | 结论 |
|---|---|---|---|---|
| 默认（`--op-offload` 开，min batch 32） | 213.9 | 15.26 | 26\~42% / 1.5 GB | **负优化**：解码被派到 CUDA 零拷贝内存 |
| `--no-op-offload` | 129.0 | 19.38 | ~5% / 0.4 GB | decode 快，prefill 没 GPU 帮忙 |
| `--device none` | 116.2 | 19.06 | ~7% / 0.4 GB | 完全不碰 CUDA |
| **`GGML_OP_OFFLOAD_MIN_BATCH=64`** | 214.4 | 19.85 | prefill 用 GPU | 两全 |
| **`GGML_OP_OFFLOAD_MIN_BATCH=128`（定型）** | ~212 | 20.1\~20.7 | prefill 用 GPU | 定型（MTP 校验批也避开） |
| 整层卸载 `-ngl 40 --cpu-moe`（3GB 卡） | — | 3.97 | **93%** / 2.9 GB | 贴顶分页（见下），小显存判负 |

**机理**：本 fork 有 N 卡时权重默认放 `CUDA_Host`（页锁定零拷贝主机内存）；`op_offload` 默认阈值 32
会把解码图中约 101 个节点派给 CUDA0（读主机内存过 PCIe），同时分配约 1035 MiB CUDA0 计算缓冲 ——
显存被占、GPU 有一定利用率，但解码慢 23%。设为 128 后：prefill（批 1536/2048）仍走 GPU 加速，
decode（批 1\~8）全部留在 CPU。**这就是「显存只分配、没真正加速」的根因。**

**2026-12-23 复算修订（0.4.2）**：对 hcq8 权重逐张量实测（`_维护脚本/qwen4_layer_stats.py`）
发现，`-ngl 40 --cpu-moe` 在 3GB 卡塌到 3.97 t/s 的主因不是「DeltaNet 微内核空转」，而是
贴顶分页：40 层非专家权重 1246 MiB + output/output_hc 410 MiB + KV(q8, 32K) 327 MiB +
计算缓冲 620 MiB ≈ **3.3 GiB，超过这块卡 ~2760 MiB 的实测安全线**；13.4 GiB 的
`per_layer_token_embd`（PLE n-gram 嵌入表）属 LAYER_INPUT，llama.cpp 恒放 CPU，
并不上 GPU、不构成额外压力。因此启动脚本改为按显存门槛分路：

| 显存 | Qwen4 行为（GPU_MODE=auto） |
|---|---|
| < 8GB | 纯 CPU 解码 + GPU prefill（判负区间，原行为） |
| 8GB | `ngl=40 --n-cpu-moe 33`（32K 档）起，专家层 4\~7 层上显存随上下文自动收缩 |
| 12GB | `ngl=40 --n-cpu-moe 28`，专家 12 层 |
| 16GB | `ngl=40 --n-cpu-moe 24`，专家 16 层 |
| 20GB+ | 专家不设上限；32GB 卡 40 层专家全上显存 |

预算标定换用 Qwen4 专用值：每层非专家最大 47 MiB（实测均值 31.2）+ 非层固定 410 MiB；
8GB 卡 32K 档预计显存用量约 6 GiB / 8 GiB。Qwen4 专用常量见生成脚本
`GPU_QWEN4_MIN_VRAM` / `GPU_QWEN4_LAYER_MIB` / `GPU_QWEN4_NONLAYER_MIB`。
8GB+ 实机验证受当前设备限制未做（本机仅 3GB 卡），数值来自静态预算仿真
（`check_budget.py`，11 种显卡 × 7 档位 × 2 模型全通过）；首次在 8GB+ 卡上启动时，
请核对启动信息里的「显存对账」行确认无越界分页。

### 3.2 减少每 token 读取量：本地 `-hcq8` 模型

GGUF 量化器未量化的小张量每 token 必读约 800 MB：
hc 超连接 4 件套 ×40 层 **676 MB**（BF16）、路由器 `ffn_gate_inp` 84 MB（F32）、
indexer 26 MB、`ssm_beta_alpha` 8 MB、`output_hc_*` 8 MB。
`_维护脚本/requant_hc_q8.py` 把 252 个张量原地转 Q8_0（其余字节级拷贝）：
文件 36.01 GB → 35.61 GB，纯 CPU 12.76 → 13.67 t/s（+7%），逐算子剖析 `hc_gate` 6.8 → 3.6 ms。

### 3.3 CPU 后端补丁：`get_rows_f32` 单行拷贝单线程

DeltaNet 每层每 token 拷贝 2 MB（524288 f32）状态，30 层共约 13.5 ms/token（原 decode 的 17%）。
原因是 `ggml_compute_forward_get_rows_f32` 仅按「行」并行，decode 只有 1 行 → 单线程拷贝。
已在 `ggml/src/ggml-cpu/ops.cpp` 增加「行数 < 线程数时按列并行 memcpy」分支：
GET_ROWS 13.8 → 5.8 ms；新 `ggml-cpu-icelake.dll` 已部署（注意编译时补 `/O2 /Ob2 /DNDEBUG`，
并关闭 IPO，否则无优化且链接失败）。

### 3.4 MTP 投机解码（Q4_K_M 草稿，n_max=1）

| 配置 | TG / 接受率 | 说明 |
|---|---|---|
| 无 MTP（纯 CPU） | 19.5\~20.7 t/s | 基线 |
| **MTP n1 + Q4_K_M 草稿（CPU，定型）** | **20\~22 t/s**，acc 0.66\~0.92 | `--spec-draft-ngl 0`，让出显存给 prefill |
| MTP n2 | 16.7\~18.8 t/s | 草稿链更深、每步开销大，收益转负 |
| MTP n1 + Q8_0 草稿 | 18.6 t/s | 草稿文件 2 GB，读带宽大 |

- 0.4.1 起草稿固定放 CPU（`--spec-draft-ngl 0`）：释放约 0.9 GB 显存，`-ub 2048` 才能跑满；
  配合 `--load-mode none`，1.5K 提示 PP 从 137 提到 200\~205 t/s，TG 基本不变（20 左右）。
- 接受率因文本类型波动（创作 0.6\~0.7，事实/代码 0.9+）。
- 加速头缺失不影响使用，仅回落纯 CPU 基线。

### 3.5 线程、批量、load-mode 与 mmproj（2026-12-23 复测）

- **线程 16 = 8 核 16 线程设计**：8 线程只占 32 逻辑 CPU 的 \~25%；16 线程平均 \~48%（峰值 60\~65%），
  TG 20.0 对 20.6（仅 -3%），PP 211 对 204（反而更快）。严格绑 8 核 16 线程（`--cpu-mask 0xFFFF`）
  TG 20.04、PP 197；默认不绑核，16 线程由调度器铺到 16 个物理核，PP 更高。
- **`-ub 2048` + 草稿 CPU**：1.5K 提示 PP 137 → 167 t/s（+22%）；UB 2560 无进一步收益。
- **`--load-mode none`**：消除 mmap 惰性缺页，PP 167 → 205 t/s（+23%）；启动多约 3 秒、
  常驻内存约 25 GB。16K 提示 PP 139 → 182 t/s；34K 首次提示 106.9 → 153.8 t/s（321s → 221s）。
- **`--parallel 1`**：默认 4 槽位会被并发请求抢占（实测第二请求掉到 1.73 t/s）；单槽位排队后行为确定。
- **34K 上下文实测**：优化组合下 PP 153.8 t/s、TG 19.9 t/s；GPU 利用率 100%、显存 2895/3072 MiB；
  CPU 峰值 57%（prefill 阶段 GPU 主导）。解码阶段 CPU 平均 51%、峰值 65%。
- **视觉组件（默认不包含）**：默认纯文本运行；自行下载 `mmproj-Qwen4-35B-A3B-heretic-uncensored-BF16.gguf`
  （0.84 GB）放入 `models\` 并重启后自动加载（`--mmproj ... --no-mmproj-offload`，放系统内存）。
  加载会让纯文本 PP 慢约 12%；移除文件并重启即恢复纯文本。详见 README 5.1 / 下载模型.md。

### 3.6 复现命令

```bat
:: 启动服务（档位 1，静默）
启动大模型_StartModel.bat start 1 quiet
:: 查看当前状态与参数
启动大模型_StartModel.bat status
:: 一键诊断（短/长提示速度、CPU 频率、GPU 占用等）
python _维护脚本\diag_speed.py
:: 轻量固定负载测速（读取 api-key.txt）
python _维护脚本\measure_api.py audit
```

---

## 4. 关于 Qwen3.6 与历史版本

本文档只涵盖当前 **Qwen4-35B-A3B** 版本。Qwen3.6 时代的 GPU 混合卸载方案、
实测数据（23\~24 t/s 等）与部署配置已不再适用于当前版本，请查看之前版本：
GitHub Releases（v0.4.0 及更早）与 `_维护脚本/releases/` 中的历史发布说明。
