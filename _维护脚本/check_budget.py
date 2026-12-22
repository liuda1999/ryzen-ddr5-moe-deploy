# -*- coding: utf-8 -*-
"""静态验证显存预算：把启动脚本里真实的预算代码抽出来，喂各种显卡规格遍历 7 个档位。

**不需要显卡，也不加载模型** —— 只跑 :BUILD_GPU_ARGS / :BGA_CALC / :NEED_FOR_CTX，
确认算出的层数、KV 精度、参数串都合法：没有负数层数、除零、越界，
40/96K/128K 这些没条件实测的档位也能据此确认「参数可用、逻辑正确、不报错」。

用途：
    - 换模型 / 换显卡后，先跑一遍确认预算不会算歪；
    - 改过 :BGA_CALC / :BUILD_GPU_ARGS 后回归。

用法：
    python _维护脚本\\check_budget.py

判读：末行「异常输出行：0」即通过；某行带 `<=` 标记说明参数串与层数不一致。
"""
import os
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BAT = os.path.join(ROOT, "启动大模型_StartModel.bat")
OUT = os.path.join(ROOT, "logs", "_budget_matrix.bat")

src = open(BAT, "rb").read().decode("gbk")
lines = src.split("\r\n")


def find(pred, start=0):
    for i in range(start, len(lines)):
        if pred(lines[i]):
            return i
    raise SystemExit("找不到目标行")


A = find(lambda l: l.strip() == ":BUILD_GPU_ARGS")
B = find(lambda l: l.strip() == ":BGA_MANUAL", A)
C0 = find(lambda l: l.startswith('set "GPU_MIN_FREE_MIB='))
C1 = find(lambda l: l.startswith('set "GPU_NLAYER='))

consts = lines[C0:C1 + 1]
body = lines[A:B]                      # :BUILD_GPU_ARGS .. :BGA_CALC .. :BGA_SMALL
needctx = None
n0 = find(lambda l: l.strip() == ":NEED_FOR_CTX")
needctx = lines[n0:find(lambda l: l.strip() == ":MEM_CHECK", n0)]

# 显卡规格：50 系（Blackwell）+ 标定卡 + 一个「只有 4 GB」的极端，看降级路径
GPUS = [
    ("RTX 5090       32GB", 32768),
    ("RTX 5080       16GB", 16384),
    ("RTX 5070 Ti    16GB", 16384),
    ("RTX 5060 Ti    16GB", 16384),
    ("14GB 显存卡     14GB", 14336),
    ("RTX 5070       12GB", 12288),
    ("RTX 5060        8GB", 8192),
    ("RTX 3050        8GB", 8192),
    ("GTX 1660        6GB", 6144),
    ("GTX 1650        4GB", 4096),
    ("GTX 1060 标定   3GB", 3072),
]
TIERS = [(1, 32768), (2, 49152), (3, 65536), (4, 98304),
         (5, 131072), (6, 163840), (7, 196608)]
# 两组模型各跑一遍：Qwen3.6 走通用 auto 路线；Qwen4 走「8GB+ 混合卸载 / 8GB- 纯 CPU」
# 的显存门槛分路（MODEL 名含 Qwen4 才触发 :BGA_HAVE 里的分路判断）。
MODELS = [
    ("Qwen3.6", "", 22134528992 // 1048576),
    ("Qwen4", "Qwen4-35B-A3B-heretic-uncensored-Q4_K_M-hcq8",
     36007915296 // 1048576),
]
DESKTOP = 300          # Windows 桌面 + 浏览器典型占用

# 视觉塔用占位文件：本工具只验证「载入视觉塔时」的预算，不读文件内容。
# 这样在副本目录、或没下载模型的机器上也能跑出与实机一致的预算结果
# （否则 `if not exist %MMPROJ%` 会把 930 MiB 直接算成 0，层数虚高）。
os.makedirs(os.path.dirname(OUT), exist_ok=True)
FAKE_MMPROJ = os.path.join(os.path.dirname(OUT), "_fake_mmproj.gguf")
open(FAKE_MMPROJ, "wb").write(b"\0" * 1024)

head = ['@echo off', 'chcp 936 <nul >nul 2>nul', 'set "GPU_AVAILABLE=1"',
        'set "GPU_MODE=auto"', 'set "MMPROJ_SW=auto"',
        'set "MMPROJ_OFFLOAD=host"',
        'set "MMPROJ=%s"' % FAKE_MMPROJ]
script = head + consts + ['']
for mname, mmodel, mmb in MODELS:
    for name, total in GPUS:
        for tier, ctx in TIERS:
            script += [
                f'set "MODEL={mmodel}"',
                f'set "GPU_TOTAL_MIB={total}"',
                f'set "GPU_OTHER_MIB={DESKTOP}"',
                f'set "GPU_FREE_MIB={total - DESKTOP}"',
                f'set "MODEL_MB={mmb}"',
                f'set "CTX={ctx}"',
                'call :BGA_CALC_ALL',
                f'echo R;{mname}-{name};{tier};{ctx};%BGA_N%;%BGA_MMPROJ%;%BGA_KVNAME%;%BGA_KVUSED%;%BGA_NCMOE%;%BGA_EXPERT_GPU%;%BGA_AVAIL%;%GPU_ARGS%;%NEED_GB%',
                '',
            ]
# 一次性进入 auto 分支（GPU_ARGS 由 :BUILD_GPU_ARGS 产出）
script += ['set "CTX=16384"', 'exit /b 0', ''] + body + [''] + needctx
script += ['', ':BGA_CALC_ALL', 'call :BUILD_GPU_ARGS', 'call :NEED_FOR_CTX %CTX%', 'exit /b 0', '']

open(OUT, "wb").write("\r\n".join(script).encode("gbk", errors="replace"))

p = subprocess.run(["cmd", "/c", OUT], capture_output=True)
rows = [l for l in p.stdout.decode("gbk", "replace").splitlines() if l.startswith("R;")]
err = p.stdout.decode("gbk", "replace").replace("\r", "")
bad = [l for l in err.splitlines()
       if l.strip() and not l.startswith("R;") and "系统找不到" not in l]

hdr = ("显卡", "档", "ctx", "层数", "视觉塔", "KV", "KV_MiB",
       "专家GPU", "专家CPU", "可给权重", "参数", "需内存")
print(" | ".join(hdr))
print("-" * 150)
for r in rows:
    f = r.split(";")
    if len(f) < 13:
        print("!! 解析失败:", r[:80]); continue
    name, tier, ctx, n, mmp, kv, kvu, ncmoe, expg, avail, args, need = f[1:13]
    if not str(n).lstrip("-").isdigit():
        print("!! 层数非法:", r[:80]); continue
    n_i = int(n)
    flag = ""
    if n_i < 0:
        flag = "  <== 负数层数！"
    # 纯 CPU 行（Qwen4 <8GB 门控 / 空闲显存不足）不经过 auto 预算计算，
    # BGA_N 列是残留值，没有意义，不做层数-参数一致性比对。
    cpu_only = "--n-gpu-layers 0" in args
    if n_i >= 8 and not cpu_only and ("--n-gpu-layers %s " % n_i) not in args + " ":
        got = args.split("--n-gpu-layers ")[1].split()[0] if "--n-gpu-layers " in args else "?"
        flag = "  <== 参数串(%s)与层数(%d)不一致！" % (got, n_i)
    # 专家卸载一致性：ncmoe==40 应走 --cpu-moe；1..39 应走 --n-cpu-moe ncmoe；0 应两者都无
    # 层数 < 8 时脚本会主动退回纯 CPU（--n-gpu-layers 0），此时专家天然全在内存，
    # 不该要求 --cpu-moe —— 这是刻意的降级，不是参数遗漏。
    if ncmoe.isdigit() and not cpu_only:
        nc = int(ncmoe)
        if nc >= 40 and "--cpu-moe" not in args:
            flag += "  <== 专家全留CPU却无 --cpu-moe！"
        elif 1 <= nc <= 39 and ("--n-cpu-moe %s" % nc) not in args:
            flag += "  <== --n-cpu-moe(%s) 与专家留CPU层数(%d)不一致！" % (ncmoe, nc)
        elif nc == 0 and ("--n-cpu-moe" in args or "--cpu-moe" in args):
            flag += "  <== 专家全上显存却仍带 cpu-moe 参数！"
    elif not cpu_only:
        flag += "  <== 专家层数非法(%r)" % ncmoe
    shown = args.replace("--parallel 1", "..").strip()
    print(" | ".join([name, tier, ctx, n, mmp, kv, kvu, expg, ncmoe, avail, shown, need]) + flag)
print("-" * 150)
print("异常输出行：%d" % len(bad))
for l in bad[:10]:
    print("   ", l[:120])
