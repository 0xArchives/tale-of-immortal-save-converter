#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""鬼谷八荒 Switch 存档 -> PC / Steam 存档转换器

用法:
    python convert.py --switch <Switch存档槽位目录>
    python convert.py --switch <目录> --apply [--pc-slot 2_EXbsD5]
"""
import argparse
import gzip
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import swcodec as C

HERE = os.path.dirname(os.path.abspath(__file__))

# ---- PC 端混淆常量（与 steam 版一致，勿改） ----
KEY = b"5:.A%KL;,.?<aH._=-/DF4s"
INNER = b"2a;ad.,&fSf^SX.,:12@D"

# ---- Switch 缓存名 -> PC 端 DES 加密文件名（固定映射） ----
PC_NAMES = {
    "DataUnit": "O33a@9fkh++YwffVNeV1RA==",
    "DataUnitLog": "+9d5nka84Pi7w==",
    "DataUnitDie": "+8yY0g1c2@89Q==",
    "DataBuildSchool": "soegnXJ65qU3ZS4O9xLDgg==",
    "DataBuildTown": "soegnXJ65qUCT4iKXaSMyA==",
    "DataBuildCommon": "soegnXJ65qXeZOR5PIl6Kg==",
    "DataBuildHonorVillage": "soegnXJ65qUWQ4n8nKNSZPdGJBGYyoQB",
    "DataBuildHonorHill": "soegnXJ65qVvJ6@ttzq7KFMeZbNxECzf",
    "DataGrid": "1V5i793M2Ol7H@CBpcLu+A==",
    "DataMap": "W5hmZoonQsc=",
    "DataTerr": "LC9TKXHyJ2XWT6Fdkgxs+A==",
    "DataWorld": "eMZk7avfjaaSiFBwLwtZHg==",
    "DataObject": "ay+Buyfz1LSFydRUQcbLfg==",
}

# Switch 独有、PC 端类型里不存在的字段 -> 转换时丢弃
SWITCH_ONLY = {
    "createCacheVer", "saveCacheVer", "saveTicks", "cacheVersion",
    "objBuildData", "objEventData", "pluginsData", "modificationsData",
}

DEFAULT_PC_SLOT = os.path.expanduser(
    r"~\AppData\LocalLow\guigugame\guigubahuang\Steam\CacheData\2_EXbsD5")


# ---------------------------------------------------------------- 加密封装
def pc_encrypt(plain: bytes) -> bytes:
    gz = gzip.compress(plain, 6)
    body = bytes(((gz[i] + KEY[i % 23]) & 0xFF) for i in range(len(gz)))
    return bytes(b ^ 3 for b in INNER) + body


def pc_decrypt(raw: bytes) -> bytes:
    body = bytes(((raw[21 + i] - KEY[i % 23]) & 0xFF) for i in range(len(raw) - 21))
    return gzip.decompress(body)


# ---------------------------------------------------------------- 键名映射
def load_keys():
    path = os.path.join(HERE, "keys.json")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return data["keys"], set(data["obfuscated"])


ALPHABET = "qwertyuiopasdfghjklzxcvbnm"


def emit(v, keys, obf):
    """把 Switch 对象树节点转成可 JSON 序列化的 Python 值"""
    if v is None:
        return None
    t = v.get("t")
    if t in ("i", "l", "b", "s", "f", "d"):
        return v["v"]
    if t == "null":
        return None
    if t == "opaque":
        return None
    if t == "o":
        names = [f[0] for f in v["fields"]]
        klist = keys.get(v["ct"])
        if klist is None and v["ct"] in obf and len(names) <= len(ALPHABET):
            klist = list(ALPHABET[:len(names)])
        out = {}
        for i, (name, _ft, fv) in enumerate(v["fields"]):
            k = klist[i] if klist and i < len(klist) else name
            out[k] = emit(fv, keys, obf)
        return out
    if t == "list":
        return [emit(x, keys, obf) for x in v["items"]]
    if t == "dict":
        ks = [emit(k, keys, obf) for k in v["keys"]]
        vs = [emit(x, keys, obf) for x in v["vals"]]
        return {str(a): b for a, b in zip(ks, vs)}
    if t == "st":
        return {k: emit(x, keys, obf)
                for (k, _ft), x in zip(C.EXTRA_STRUCTS[v["ct"]], v["fields"])}
    raise ValueError("unknown node type: %r" % t)


def root_json(doc, keys, obf, drop=()):
    """把一个缓存文件转成 PC 端 JSON 对象"""
    klist = keys.get(doc["root_type"])
    out = {}
    for i, (name, _ft, fv) in enumerate(doc["fields"]):
        if name in drop:
            continue
        k = klist[i] if klist and i < len(klist) else name
        out[k] = emit(fv, keys, obf)
    return out


# ---------------------------------------------------------------- 主流程
def convert(sw_dir, out_dir, fix_ver=154):
    keys, obf = load_keys()
    if not os.path.isdir(sw_dir):
        raise SystemExit("Switch 存档目录不存在: %s" % sw_dir)
    os.makedirs(out_dir, exist_ok=True)
    missing = []

    for stem, enc in PC_NAMES.items():
        src = os.path.join(sw_dir, stem + ".cache")
        if not os.path.isfile(src):
            missing.append(stem)
            continue
        doc = C.decode_file(src)
        obj = root_json(doc, keys, obf)
        raw = pc_encrypt(json.dumps(obj, ensure_ascii=False,
                                    separators=(",", ":")).encode("utf-8"))
        with open(os.path.join(out_dir, enc + ".cache"), "wb") as f:
            f.write(raw)
        assert json.loads(pc_decrypt(raw).decode("utf-8")) == obj, stem

    # CacheData：去掉 Switch 独有字段，平台标记改成 Steam
    doc = C.decode_file(os.path.join(sw_dir, "CacheData"))
    obj = root_json(doc, keys, obf, drop=SWITCH_ONLY)
    obj["platform"] = "Steam"
    with open(os.path.join(out_dir, "CacheData"), "wb") as f:
        f.write(pc_encrypt(json.dumps(obj, ensure_ascii=False,
                                      separators=(",", ":")).encode("utf-8")))

    with open(os.path.join(out_dir, "CacheFixVer"), "wb") as f:
        f.write(str(fix_ver).encode("ascii"))

    if missing:
        print("警告: 以下缓存文件在源目录中缺失 -> %s" % ", ".join(missing))
    return out_dir


def main():
    ap = argparse.ArgumentParser(description="鬼谷八荒 Switch 存档 -> PC/Steam 存档")
    ap.add_argument("--switch", required=True, help="Switch 存档槽位目录")
    ap.add_argument("--out", help="输出目录（默认 ./out/<槽位名>）")
    ap.add_argument("--apply", action="store_true", help="直接覆盖 Steam 存档槽位")
    ap.add_argument("--pc-slot", default=DEFAULT_PC_SLOT,
                    help="Steam 存档槽位目录（配合 --apply）")
    ap.add_argument("--fix-ver", type=int, default=154, help="写入的 CacheFixVer，默认 154")
    a = ap.parse_args()

    slot = os.path.basename(os.path.normpath(a.switch))
    out = a.out or os.path.join("out", slot)
    convert(a.switch, out, a.fix_ver)
    print("已生成: %s" % os.path.abspath(out))

    if a.apply:
        dst = a.pc_slot
        if not os.path.isdir(dst):
            raise SystemExit("目标槽位不存在: %s" % dst)
        for name in os.listdir(dst):
            p = os.path.join(dst, name)
            if os.path.isfile(p):
                os.remove(p)
        for name in os.listdir(out):
            shutil.copy2(os.path.join(out, name), os.path.join(dst, name))
        print("已写入: %s" % dst)
    else:
        print("\n下一步: 把该目录整体复制到")
        print(r"  %USERPROFILE%\AppData\LocalLow\guigugame\guigubahuang\Steam\CacheData\\")
        print("或加 --apply 直接覆盖。")


if __name__ == "__main__":
    main()
