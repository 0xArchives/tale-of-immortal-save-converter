#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 PC 的明文 JSON 重新学习「类 -> JSON 键名」映射，生成 converter/keys.json

背景：二进制里只存字段名不存类型，混淆类的键名（如 a,p,y,l,...）在 cpp2il 输出里
丢了构造参数，所以只能从 PC 端明文 JSON 反推——把 Switch 对象树和 PC JSON 并行下降，
逐类记录键的顺序。

用法:
    python build_keys.py --pc-json <PC明文JSON目录> --switch <Switch槽位目录> \
                         [--fields <fields2.txt>] [-o ../converter/keys.json]

`--fields` 可选：提供时用「字段带 JsonProperty 特性」判定哪些类用了混淆键，
覆盖面比只靠样例更全。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "converter"))
import swcodec as C  # noqa: E402

KEYMAP = {}


def descend(v, js):
    if v is None or js is None:
        return
    t = v.get("t")
    if t == "o":
        pair(v, js)
    elif t == "list":
        for a, b in zip(v["items"], js):
            descend(a, b)
    elif t == "dict":
        vals = list(js.values()) if isinstance(js, dict) else js
        for a, b in zip(v["vals"], vals):
            descend(a, b)


def pair(node, js):
    names = [f[0] for f in node["fields"]]
    keys = list(js.keys())
    if all(n in js for n in names):
        keyof = {n: n for n in names}
    elif len(keys) == len(names):
        keyof = dict(zip(names, keys))
        KEYMAP.setdefault(node["ct"], keys)
    else:
        keyof, rest = {}, [k for k in keys if k not in names]
        for n in names:
            if n in js:
                keyof[n] = n
            elif rest:
                keyof[n] = rest.pop(0)
    for n, _t, v in node["fields"]:
        if n in keyof:
            descend(v, js.get(keyof[n]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pc-json", required=True, help="PC 明文 JSON 目录（.bin/.json）")
    ap.add_argument("--switch", required=True, help="Switch 存档槽位目录")
    ap.add_argument("--fields", help="fields2.txt（可选，用于判定混淆类全集）")
    ap.add_argument("-o", "--out", default=os.path.join(HERE, "..", "converter", "keys.json"))
    a = ap.parse_args()

    stems = [f[:-4] for f in os.listdir(a.pc_json) if f.endswith(".bin")]
    if not stems:
        stems = [f[:-5] for f in os.listdir(a.pc_json) if f.endswith(".json")]
    if not stems:
        raise SystemExit("在 %s 里没找到 .bin/.json" % a.pc_json)

    for stem in sorted(stems):
        p = os.path.join(a.pc_json, stem + ".bin")
        if not os.path.isfile(p):
            p = os.path.join(a.pc_json, stem + ".json")
        js = json.load(open(p, encoding="utf-8"))
        sw = os.path.join(a.switch, stem + ".cache")
        if not os.path.isfile(sw):
            continue
        doc = C.decode_file(sw)
        for n, _t, v in doc["fields"]:
            if n in js:
                descend(v, js[n])

    obf = set()
    if a.fields and os.path.isfile(a.fields):
        cur = None
        for line in open(a.fields, encoding="utf-8"):
            p = line.rstrip("\n").split("\t")
            if p[0] == "TYPE":
                cur = p[1]
            elif p[0] == "FIELD" and cur and len(p) > 5 and "JsonPropertyAttribute" in p[5]:
                obf.add(cur)
    obf |= set(KEYMAP)

    data = {"keys": {k: list(v) for k, v in sorted(KEYMAP.items())},
            "obfuscated": sorted(obf)}
    out = os.path.abspath(a.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print("learned %d key maps, %d obfuscated classes -> %s"
          % (len(KEYMAP), len(obf), out))


if __name__ == "__main__":
    main()
