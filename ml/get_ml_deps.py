# -*- coding: utf-8 -*-
"""下载 LightGBM + 依赖轮子并解压到项目 libs/。

系统 Python 3.13 / Windows x64。只取 cp3xx-win_amd64 或 abi3 轮子。
"""
import json
import os
import sys
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
LIBS = os.path.join(ROOT, "libs")
TMP = os.path.join(ROOT, "tmp")
os.makedirs(LIBS, exist_ok=True)
os.makedirs(TMP, exist_ok=True)

PY = sys.version_info


def pick_wheel(pkg: str):
    req = urllib.request.Request(f"https://pypi.org/pypi/{pkg}/json",
                                 headers={"User-Agent": "Mozilla/5.0"})
    meta = json.loads(urllib.request.urlopen(req, timeout=30).read())
    ver = meta["info"]["version"]
    files = meta["releases"][ver]
    cands = [f for f in files if f["filename"].endswith(".whl")]
    # 优先级：cp313-cp313-win_amd64 > 任意 cp3x-abi3-win_amd64 > py3-none-any
    for f in cands:
        n = f["filename"]
        if f"cp{PY.major}{PY.minor}-" in n and "win_amd64" in n and "abi3" not in n:
            return ver, f
    for f in cands:
        n = f["filename"]
        if "abi3-win_amd64" in n:
            return ver, f
    for f in cands:
        if "py3-none-any" in f["filename"]:
            return ver, f
    for f in cands:
        if "win_amd64" in f["filename"]:
            return ver, f
    raise RuntimeError(f"No suitable wheel for {pkg}: {[f['filename'] for f in cands][:5]}")


def dl(pkg: str, name: str):
    ver, f = pick_wheel(pkg)
    dst = os.path.join(TMP, f["filename"])
    if not os.path.exists(dst):
        print(f"[{name}] downloading {f['filename']} ({f['size']/1e6:.1f} MB)")
        urllib.request.urlretrieve(f["url"], dst)
    else:
        print(f"[{name}] cached {f['filename']}")
    with zipfile.ZipFile(dst) as z:
        n = 0
        for m in z.namelist():
            if m.endswith("/"):
                continue
            # 解压全部包内资源（sklearn 需要 css/js 等数据文件）
            out = os.path.join(LIBS, m)
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "wb") as fh:
                fh.write(z.read(m))
            n += 1
        print(f"[{name}] extracted {n} files -> {LIBS}")


def main():
    # lightgbm 核心需要 numpy；scipy 对稀疏矩阵和 sklearn 依赖可选
    for pkg in ("lightgbm", "scipy", "scikit-learn", "joblib", "threadpoolctl", "narwhals", "cloudpickle", "packaging"):
        try:
            dl(pkg, pkg)
        except Exception as e:
            print(f"[{pkg}] FAIL {type(e).__name__}: {e}")

    sys.path.insert(0, LIBS)
    for m in ("numpy", "scipy", "lightgbm", "sklearn"):
        try:
            mod = __import__(m)
            print(f"IMPORT OK {m} {getattr(mod, '__version__', '')}")
        except Exception as e:
            print(f"IMPORT FAIL {m}: {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()

