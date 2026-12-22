# 参数阶梯手册（0.4.0 · Qwen4-35B-A3B）

> 面向调优者与维护者：当前版本的配置、实测数据、内存预算、Qwen4 调优判决与踩坑记录。
> 历史版本（Qwen3.6 时代）的 GPU 混合卸载数据已归档在 `_维护脚本/releases/` 中，**不再适用于当前模型**。

---

## 0. 一句话结论

- **当前模型**：Qwen4-35B-A3B-heretic-uncensored（`qwen4exp`：30 层 DeltaNet 循环 + 10 层 QSA 稀疏全注意力，
  256 选 8 MoE），本地优化版 `-Q4_K_M-hcq8.gguf` 优先。
- **执行路径**：**解码（decode）纯 CPU（8 线程）；GPU 只做 prefill 与 MTP 草稿**。
- **32K 档验收实测**（9950X + DDR5-6000 + GTX 1060 3 GB）：
  短提示创作 **20\~22 t/s**、1476 token 上下文后 **21 t/s**、事实问答 **24.5 t/s**，
  prefill（PP）**约 197 t/s**；不启用 MTP 时纯 CPU 基线 **19.5\~20.7 t/s**。
- **验收线**：32K 上下文、生成 ≥20 t/s —— **已达成**。

---

## 1. 平台声明

| 项目 | 基准配置 |
|---|---|
| CPU | AMD Ryzen 9 9950X（Zen 5，16C/32T，AVX-512 + VNNI + VBMI）；7950X 可直接运行，速度略低 |
| 内存 | 2 × 32 GB DDR5-6000 双通道（EXPO 开启）；Q4_K_M 驻留约 22 GB |
| 显卡 | GTX 1060 3 GB（仅 prefill + 草稿；不装 CUDA 时纯 CPU 仍约 20 t/s） |
| 系统 | Windows 10 / 11 x64 |

换 CPU / 内存频率 / 量化级别后请重新测量；包内含全部 CPU 变体 DLL 自动择优（本机命中 `icelake`，
`cascadelake.dll` 已停用为 `.disabled`，因为 9950X 支持 VBMI 且需 VNNI 路径）。

---

## 2. 档位表与内存预算

| 档位 | 上下文 | 输出建议 max_tokens | 线程 | 需内存（Q3_K_M / Q4_K_M） | 实测状态 |
|---|---|---|---|---|---|
| **1 短任务档** | **32768** | 8192 | 8 | 24 / 32 GB | **已验收：20\~24 t/s** |
| 2 中档 | 49152 | 12288 | 8 | 24 / 32 GB | 参数静态验证，速度未实测 |
| 3 标准档 | 65536 | 16384 | 8 | 24 / 32 GB | 同上 |
| 4 长文档档 | 98304 | 24576 | 8 | 25 / 33 GB | 同上 |
| 5 超长档 | 131072 | 32768 | 8 | 25 / 33 GB | 同上 |
| 6 长上下文档 | 163840 | 40960 | 8 | 26 / 34 GB | 同上 |
| 7 极限档 | 196608 | 49152 | 8 | 26 / 34 GB | 同上 |

**内存口径**（启动脚本 `:NEED_FOR_CTX`）：模型体积 + KV（每 64K 约 1 GiB）+ 2 GiB 总线缓冲；
存在 MTP 加速头时再 +2 GiB。Q4_K_M 文件 33.5 GB 但驻留约 22 GB（20B 参数 n-gram 表懒加载），
启动前以实际可用内存判定。

**档位只决定上下文大小**：Qwen4 不做 GPU 逐层卸载，速度不随档位层数变化；长上下文时 decode 略慢
（KV 增长与 QSA 索引开销）。

**手动启动参数（Qwen4 由脚本自动设置）**：

```
-ngl 0 --threads 8 --threads-batch 8 -ub 1536 -fa on --load-mode none
环境变量 GGML_OP_OFFLOAD_MIN_BATCH=128
可选 MTP：--model-draft mtp-...-Q4_K_M.gguf --spec-type draft-mtp --spec-draft-n-max 1
```

---

## 3. Qwen4 调优判决与实测记录（2026-12-22）

### 3.1 GPU 的正确用法：整层卸载判负，只做 prefill 与草稿

| 配置（32K，8 线程，hcq8 模型） | PP（t/s） | TG（t/s） | GPU 利用率 / 显存 | 结论 |
|---|---|---|---|---|
| 默认（`--op-offload` 开，min batch 32） | 213.9 | 15.26 | 26\~42% / 1.5 GB | **负优化**：解码被派到 CUDA 零拷贝内存 |
| `--no-op-offload` | 129.0 | 19.38 | ~5% / 0.4 GB | decode 快，prefill 没 GPU 帮忙 |
| `--device none` | 116.2 | 19.06 | ~7% / 0.4 GB | 完全不碰 CUDA |
| **`GGML_OP_OFFLOAD_MIN_BATCH=64`** | 214.4 | 19.85 | prefill 用 GPU | 两全 |
| **`GGML_OP_OFFLOAD_MIN_BATCH=128`（定型）** | ~212 | 20.1\~20.7 | prefill 用 GPU | 定型（MTP 校验批也避开） |
| 整层卸载 `-ngl 40 --cpu-moe`（旧设计） | — | 3.97 | **93%** / 2.9 GB | DeltaNet 层微内核空转，不可用 |

**机理**：本 fork 有 N 卡时权重默认放 `CUDA_Host`（页锁定零拷贝主机内存）；`op_offload` 默认阈值 32
会把解码图中约 101 个节点派给 CUDA0（读主机内存过 PCIe），同时分配约 1035 MiB CUDA0 计算缓冲 ——
显存被占、GPU 有一定利用率，但解码慢 23%。设为 128 后：prefill（批 1536/2048）仍走 GPU 加速，
decode（批 1\~8）全部留在 CPU。**这就是「显存只分配、没真正加速」的根因。**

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
| **MTP n1 + Q4_K_M 草稿**（定型） | **20\~22.3 t/s**（短提示 22.3，长上下文 21.1），acc 0.66\~0.92 | 草稿默认上 GPU |
| MTP n2 | 16.7\~18.8 t/s | 草稿链更深、每步开销大，收益转负 |
| MTP n1 + Q8_0 草稿 | 18.6 t/s | 草稿文件 2 GB，读带宽大 |

- 草稿默认 `--spec-draft-ngl` 未指定时会自动卸到 GPU（约 1 GB），配合 `-ub 1536` 避免 prefill
  显存吃紧（UB 2048 时 PP 从 199 掉到 93）。
- 草稿留 CPU 时 PP 回到 ~200，但 TG 降到 19.8；接受率因文本类型波动（创作 0.6\~0.7，事实/代码 0.9+）。
- 加速头缺失不影响使用，仅回落纯 CPU 基线。

### 3.5 线程、批量与 mmproj

- **线程 8 vs 16**：Qwen4 图每 token 约 5700 节点、655 次小矩阵乘，线程屏障开销大；
  8 线程 20.6 对 16 线程 18.2 t/s（纯 CPU）。threads-batch 16/24/32 无可靠差异。
- **UB 标定**（模型/上下文更新后复测）：纯 CPU 无草稿时 UB 256/512/1024/2048 → PP 109/143/158/170；
  定型 1536 兼顾 prefill 与草稿显存。
- **ctx 影响**：prompt 处理主阶段约 170 t/s，但后段额外开销随 ctx 增大；当前 final 配置实测
  1476 token 提示 PP 197~199 t/s。
- **mmproj**：加载视觉投影让纯文本 PP 慢约 12%（119.4 → 104.9）；当前阶段不加载，
  按 Qwen4 命名路径检测，文件不存在自动跳过。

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

## 4. 回滚说明

启动脚本保留旧版 Qwen3.6 回滚通道（`MODEL_DETECT` 第三级）：把 Qwen4 模型移出 `models\`
且放入旧版 `Qwen3.6-35B-A3B-UD-Q4_K_M.gguf` 后，会自动切回旧版 GPU 混合卸载逻辑与线程 16 配置。
Qwen3.6 时代的实测数据（GPU 混合卸载 23\~24 t/s 等）仅作为历史归档保留在 `_维护脚本/releases/`，
**不再是当前版本行为**。
