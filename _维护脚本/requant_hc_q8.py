# -*- coding: utf-8 -*-
"""Selective requantize: BF16/F32 tensors -> Q8_0 in a GGUF, everything else copied byte-exact.

Usage: python requant_hc_q8.py [src.gguf] [dst.gguf]
MTP draft head requant (Q8_0 -> smaller/faster draft, via llama-quantize):
    llama-quantize --allow-requantize mtp-...-Q8_0.gguf mtp-...-Q4_K_M.gguf Q4_K_M 16

Targets (2026-12-22, Qwen4-35B-A3B Q4_K_M): tensors the quantizer left BF16 that are read
on every token decode: hc_* (676 MB/token), ffn_gate_inp (84), indexer q/k proj (26),
ssm_beta_alpha (8), output_hc_down/up (8).
"""
import struct, sys, os, re
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MODELS = os.path.join(ROOT, "llama.cpp", "models")
SRC = sys.argv[1] if len(sys.argv) > 1 else os.path.join(MODELS, "Qwen4-35B-A3B-heretic-uncensored-Q4_K_M.gguf")
DST = sys.argv[2] if len(sys.argv) > 2 else os.path.join(MODELS, "Qwen4-35B-A3B-heretic-uncensored-Q4_K_M-hcq8.gguf")

TARGET_PATTERNS = [
    r'^blk\.\d+\.hc_attn_down_inject\.weight$',
    r'^blk\.\d+\.hc_ffn_down_inject\.weight$',
    r'^blk\.\d+\.hc_attn_up\.weight$',
    r'^blk\.\d+\.hc_ffn_up\.weight$',
    r'^output_hc_down\.weight$',
    r'^output_hc_up\.weight$',
    r'^blk\.\d+\.ffn_gate_inp\.weight$',
    r'^blk\.\d+\.indexer\.q_proj\.weight$',
    r'^blk\.\d+\.indexer\.k_proj\.weight$',
    r'^blk\.\d+\.ssm_beta_alpha\.weight$',
]
TARGET_RE = [re.compile(p) for p in TARGET_PATTERNS]

GGML_TYPE_F32  = 0
GGML_TYPE_BF16 = 30
GGML_TYPE_Q8_0 = 8

NUM_FMT = {0:'<B',1:'<b',2:'<H',3:'<h',4:'<I',5:'<i',6:'<f',7:'<?',10:'<Q',11:'<q',12:'<d'}
NUM_SIZE = {0:1,1:1,2:2,3:2,4:4,5:4,6:4,7:1,10:8,11:8,12:8}

def align_up(x, a):
    return (x + a - 1) // a * a

def main():
    f = open(SRC, 'rb')
    def rd(fmt):
        return struct.unpack(fmt, f.read(struct.calcsize(fmt)))[0]
    def rstr():
        n = rd('<Q')
        return f.read(n)

    magic = f.read(4)
    assert magic == b'GGUF', magic
    ver = rd('<I')
    nt = rd('<Q')
    nkv = rd('<Q')

    kv_raw = []
    align = 32
    for _ in range(nkv):
        start = f.tell()
        key = rstr().decode('utf-8', 'replace')
        vt = rd('<I')
        if vt == 8:
            rstr()
        elif vt == 9:
            et = rd('<I'); n = rd('<Q')
            if et == 8:
                for _ in range(n):
                    ln = rd('<Q'); f.seek(ln, 1)
            else:
                f.seek(NUM_SIZE[et] * n, 1)
        else:
            f.seek(NUM_SIZE[vt], 1)
        end = f.tell()
        f.seek(start)
        raw = f.read(end - start)
        kv_raw.append(raw)
        if key == 'general.alignment':
            # parse value from raw for alignment
            val = struct.unpack('<I', raw[-4:])[0]
            align = val

    tensors = []
    for _ in range(nt):
        name = rstr().decode('utf-8', 'replace')
        nd = rd('<I')
        dims = [rd('<Q') for _ in range(nd)]
        ty = rd('<I')
        off = rd('<Q')
        tensors.append([name, dims, ty, off])

    data_start = align_up(f.tell(), align)
    filesize = os.path.getsize(SRC)

    # compute old sizes from offsets (sorted by offset)
    order = sorted(range(nt), key=lambda i: tensors[i][3])
    old_sizes = [0] * nt
    for k, i in enumerate(order):
        if k + 1 < len(order):
            old_sizes[i] = tensors[order[k + 1]][3] - tensors[i][3]
        else:
            old_sizes[i] = filesize - data_start - tensors[i][3]

    # decide conversions
    convert = [False] * nt
    for i, (name, dims, ty, off) in enumerate(tensors):
        if ty not in (GGML_TYPE_BF16, GGML_TYPE_F32):
            continue
        if not any(r.match(name) for r in TARGET_RE):
            continue
        ne0 = dims[0]
        if ne0 % 32 != 0:
            print('skip (ne0 not /32):', name, dims)
            continue
        convert[i] = True

    def new_size(i):
        name, dims, ty, off = tensors[i]
        if convert[i]:
            rows = 1
            for d in dims[1:]:
                rows *= d
            return rows * (dims[0] // 32) * 34
        return old_sizes[i]

    # recompute offsets
    new_offs = [0] * nt
    cur = 0
    for i in range(nt):
        new_offs[i] = cur
        cur += new_size(i)
        cur = align_up(cur, align)

    out_s = open(DST, 'wb')
    out_s.write(b'GGUF')
    out_s.write(struct.pack('<I', ver))
    out_s.write(struct.pack('<Q', nt))
    out_s.write(struct.pack('<Q', nkv))
    for raw in kv_raw:
        out_s.write(raw)
    for i, (name, dims, ty, off) in enumerate(tensors):
        nb = name.encode('utf-8')
        out_s.write(struct.pack('<Q', len(nb)))
        out_s.write(nb)
        out_s.write(struct.pack('<I', len(dims)))
        for d in dims:
            out_s.write(struct.pack('<Q', d))
        new_ty = GGML_TYPE_Q8_0 if convert[i] else ty
        out_s.write(struct.pack('<I', new_ty))
        out_s.write(struct.pack('<Q', new_offs[i]))
    # pad to data start
    curpos = out_s.tell()
    out_s.write(b'\x00' * (align_up(curpos, align) - curpos))

    def to_q8_0(raw, dims, ty):
        ne0 = dims[0]
        rows = 1
        for d in dims[1:]:
            rows *= d
        if ty == GGML_TYPE_BF16:
            raw = raw[:rows * ne0 * 2]
            u16 = np.frombuffer(raw, dtype='<u2').reshape(rows, ne0)
            f = (u16.astype(np.uint32) << 16).view(np.float32)
        else:
            raw = raw[:rows * ne0 * 4]
            f = np.frombuffer(raw, dtype='<f4').copy()
        f32 = f.reshape(rows, ne0 // 32, 32)
        amax = np.abs(f32).max(axis=-1)
        d = (amax / 127.0).astype(np.float32)
        dinv = np.where(d > 0, 1.0 / d, 0.0).astype(np.float32)
        q = np.rint(f32 * dinv[:, :, None]).clip(-127, 127).astype(np.int8)
        out = np.empty((rows, ne0 // 32), dtype=np.dtype([('d', '<f2'), ('qs', 'i1', (32,))]))
        out['d'] = d.astype(np.float16)
        out['qs'] = q
        return out.tobytes()

    done_bytes_in = 0
    done_tensors = 0
    for i, (name, dims, ty, off) in enumerate(tensors):
        f.seek(data_start + off)
        sz = old_sizes[i]
        if convert[i]:
            raw = f.read(sz)
            data = to_q8_0(raw, dims, ty)
            assert len(data) == new_size(i), (len(data), new_size(i))
            done_bytes_in += sz
            done_tensors += 1
            if done_tensors % 20 == 0:
                print(f'  converted {done_tensors} tensors, saved {done_bytes_in/1e6:.1f} MB so far', flush=True)
        else:
            data = None
        if data is None:
            # stream copy
            remain = sz
            while remain > 0:
                chunk = f.read(min(remain, 64 * 1024 * 1024))
                if not chunk:
                    raise RuntimeError('unexpected EOF')
                out_s.write(chunk)
                remain -= len(chunk)
        else:
            out_s.write(data)
        # padding to align
        pos = out_s.tell()
        out_s.write(b'\x00' * (align_up(pos, align) - pos))

    out_s.close()
    f.close()
    print(f'DONE: {DST} size={os.path.getsize(DST)} converted={done_tensors} saved_in={done_bytes_in/1e6:.1f} MB')

if __name__ == '__main__':
    main()
