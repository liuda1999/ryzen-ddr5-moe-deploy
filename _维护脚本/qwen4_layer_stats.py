# -*- coding: utf-8 -*-
"""Qwen4 专用：逐张量列出非专家权重，算出每层非专家 MiB 与最大单层专家 MiB，
并找出巨型嵌入张量的准确名称（给 --override-tensor 钉 CPU 用）。"""
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    ROOT, "llama.cpp", "models", "Qwen4-35B-A3B-heretic-uncensored-Q4_K_M-hcq8.gguf")

SIMPLE = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}

def read_str(f):
    n = struct.unpack('<Q', f.read(8))[0]
    return f.read(n).decode('utf-8', 'replace')

def skip_value(f, t):
    if t == 8:
        n = struct.unpack('<Q', f.read(8))[0]
        f.seek(n, 1)
    elif t == 9:
        at = struct.unpack('<I', f.read(4))[0]
        n = struct.unpack('<Q', f.read(8))[0]
        if at == 8:
            for _ in range(n):
                l = struct.unpack('<Q', f.read(8))[0]
                f.seek(l, 1)
        else:
            f.seek(SIMPLE[at] * n, 1)
    else:
        f.seek(SIMPLE[t], 1)

def align32(x):
    return (x + 31) // 32 * 32

with open(PATH, 'rb') as f:
    assert f.read(4) == b'GGUF'
    f.read(4)
    n_tensors = struct.unpack('<Q', f.read(8))[0]
    n_kv = struct.unpack('<Q', f.read(8))[0]
    for _ in range(n_kv):
        read_str(f)
        t = struct.unpack('<I', f.read(4))[0]
        skip_value(f, t)
    tensors = []
    for _ in range(n_tensors):
        name = read_str(f)
        nd = struct.unpack('<I', f.read(4))[0]
        dims = [struct.unpack('<Q', f.read(8))[0] for _ in range(nd)]
        f.read(4)
        off = struct.unpack('<Q', f.read(8))[0]
        tensors.append((off, name, dims))
    data_start = align32(f.tell())

file_size = os.path.getsize(PATH)
tensors.sort()
sizes = {}
for i, (off, name, dims) in enumerate(tensors):
    nxt = tensors[i + 1][0] if i + 1 < len(tensors) else file_size - data_start
    sizes[name] = (nxt - off, dims)

MB = 1024.0 * 1024.0

print("== 巨型张量（> 100 MiB）==")
big = [(n, s, d) for n, (s, d) in sizes.items() if s > 100 * MB]
for n, s, d in sorted(big, key=lambda x: -x[1]):
    print("  %-50s %8.1f MiB  dims=%s" % (n, s / MB, d))

print()
print("== 每层非专家权重（blk.N 里不含 _exps 的张量）==")
per_layer = {}
for name, (s, d) in sizes.items():
    if name.startswith('blk.') and '_exps' not in name:
        blk = name.split('.')[1]
        per_layer.setdefault(blk, 0)
        per_layer[blk] += s
vals = [(int(k), v) for k, v in per_layer.items()]
vals.sort()
total_ne = sum(v for _, v in vals)
print("  层数 %d，非专家合计 %.1f MiB，平均 %.1f MiB/层，最大 %.1f MiB（blk.%d）"
      % (len(vals), total_ne / MB, total_ne / MB / len(vals),
         max(v for _, v in vals) / MB, max(vals, key=lambda x: x[1])[0]))

print()
print("== 单层专家权重 ==")
exps = {}
for name, (s, d) in sizes.items():
    if '_exps' in name and name.startswith('blk.'):
        blk = name.split('.')[1]
        exps.setdefault(blk, 0)
        exps[blk] += s
ev = [v / MB for v in exps.values()]
print("  层数 %d，平均 %.1f MiB，最大 %.1f MiB，最小 %.1f MiB"
      % (len(ev), sum(ev) / len(ev), max(ev), min(ev)))

print()
print("== 非层内固定张量（embd/output/hc 等，-ngl>0 时也会上 GPU）==")
for name, (s, d) in sorted(sizes.items(), key=lambda kv: -kv[1][0]):
    if not name.startswith('blk.'):
        print("  %-50s %8.1f MiB" % (name, s / MB))
