# 鬼谷八荒存档 Switch 转 PC / Steam

> **状态：已实机验证。** Steam 版游戏本体成功识别并加载了由 Nintendo Switch 存档转换而来的进度，
> 内容无缺失，且能在 PC 端正常重新保存（游戏自身以 PC 原生格式完整重写了全部缓存文件）。

鬼谷八荒官方明确表示存档不互通（因为任天堂不支持 mod），Steam 版客户端里也确实**没有**
Switch 二进制存档的读取代码。本项目从零逆向出 Switch 端 `.cache` 的二进制格式，
并实现了到 PC 端 `gzip + 逐字节混淆 + DES 文件名` 格式的完整转换。

---

## 目录

- [0. 为什么这件事可行](#0-为什么这件事可行)
- [1. 两个平台的格式差异](#1-两个平台的格式差异)
- [2. 从 0 到 1：完整实现步骤](#2-从-0-到-1完整实现步骤)
- [3. 使用方法](#3-使用方法)
- [4. 关键发现](#4-关键发现)
- [5. 排错](#5-排错)
- [6. 目录结构](#6-目录结构)
- [7. 限制与免责](#7-限制与免责)

---

## 0. 为什么这件事可行

两个平台的游戏逻辑是同一套代码，**字段名、字段顺序、语义完全一致**，只是序列化器不同：

- PC 端把对象图写成 **JSON**
- Switch 端把对象图写成**自定义二进制**

因此这不是"两种数据"，而是"同一份数据的两种编码"。只要把编码翻译过去，
游戏就能读——它不知道也不关心这份数据原本来自哪个平台。

---

## 1. 两个平台的格式差异

| | Steam / PC | Nintendo Switch |
|---|---|---|
| 文件名 | DES-CBC 加密后 Base64（`/` 换成 `@`） | 明文，如 `DataUnit.cache` |
| 文件内容 | `gzip(JSON)` 再按字节混淆 | `gzip(自定义二进制)`，无混淆 |
| 版本标记 | `CacheFixVer` = `154` | `CacheFixVer` = `162` |

PC 端的混淆细节：

```
内容:  gzip(json) 后  byte[i] = (byte[i] + KEY[i % 23]) & 0xFF
头部:  前置 21 字节, header[j] = inner_key[j] ^ 3
KEY       = "5:.A%KL;,.?<aH._=-/DF4s"
inner_key = "2a;ad.,&fSf^SX.,:12@D"
```

Switch 端二进制格式的完整规格见 [`docs/FORMAT.md`](docs/FORMAT.md)。

---

## 2. 从 0 到 1：完整实现步骤

下面是我们实际走过的路径，按阶段拆开。想复现或改造的话按顺序来即可。

### 阶段一：拿到 Switch 存档

从 Switch（或模拟器）导出存档槽，目录形如：

```
Switch/CacheData/<槽位>_<随机后缀>/
├─ CacheData          # 存档元信息（角色名、境界、天数…）
├─ CacheFixVer        # ASCII 文本，如 "162"
├─ DataUnit.cache
├─ DataWorld.cache
└─ …共 13 个 .cache
```

### 阶段二：确认密文结构

1. 对任意 `.cache` 直接 `gzip.decompress` —— **能解开**，说明 Switch 端没有混淆层。
2. 解压后开头是 `[1B 版本=1][1B 类型数]`，后面是 UTF-16 的类型名和字段名 —— 可读，
   说明这是一个**自描述**的二进制格式。

到这一步就能确定：格式可解，不需要知道 Switch 的机器码。

### 阶段三：拿到 C# 类型表（关键一步）

二进制里**只存字段名，不存字段类型**——类型来自 C# 反射。所以必须从游戏程序集里补。

游戏是 IL2CPP，装好 MelonLoader 后会生成两份程序集，二者互补：

| 文件 | 用途 |
|---|---|
| `MelonLoader/Dependencies/Il2CppAssemblyGenerator/Cpp2IL/cpp2il_out/Assembly-CSharp.dll` | 真实字段名 + 字段类型 + 自定义特性 |
| `MelonLoader/Managed/Assembly-CSharp.dll` | Il2CppInterop 代理，字段以属性形式存在（类型完整但无特性） |

用 Mono.Cecil 导出字段表：

```bash
csc /out:Fields2.exe /r:Mono.Cecil.dll tools/Fields2.cs
./Fields2.exe <cpp2il_out/Assembly-CSharp.dll> fields2.txt
```

`fields2.txt` 每行是 `TYPE / FIELD` 记录，含 `字段名 · 字段类型 · 是否 public · 自定义特性`。

### 阶段四：确定序列化规则

对照 PC 的明文 JSON 和 Switch 的二进制，我们确认：

- **参与序列化的字段 = `public` 且不带 `[JsonIgnore]`**
- 基类字段被**拍平**到派生类字段之后（与 PC JSON 的键顺序一致）
- 泛型基类（如 `BuildBase<T1,T2>`）要把类型参数替换成实参
- `[JsonProperty("x")]` 只在**键名被混淆**的类上出现，此时 JSON 键就是那个字母

### 阶段五：写编解码器

核心规则（详见 `docs/FORMAT.md`）：

```
字段   := [int32 长度][负载]        ; 长度 == 0 表示 null
原始类型例外（无长度前缀）:
   Int32/枚举 := [1B tag][值]      ; tag = 能装下该值的最小 .NET 整型
   Int64      := 8 字节裸值
   Boolean    := 1 字节
   Single     := 4 字节
负载:
   String     := [int32 字符数][UTF-16]
   List<T>    := [int32 元素数][元素…]
   Dictionary := [int32 键数][全部键…][全部值…]
   class/结构体 := [1B flag][int32 内部长度][字段…]
```

`converter/swcodec.py` 是完整实现。**验收标准是字节级往返**：
`decode → encode` 必须和原文件完全一致。我们对 14 个文件 × 2 份存档 = **28/28 全部通过**，
包括 7.7 MB 的 `DataUnit` 和 8.25 MB 的 `DataUnitLog`。

### 阶段六：处理两端的字段差异

对账后发现 Switch 版（162）比 PC 版（154）多几个字段：

```
CacheData : createCacheVer / saveCacheVer / saveTicks / cacheVersion
所有 *Data: objBuildData
DataMap   : objEventData
DataWorld : pluginsData / modificationsData
```

这些在 PC 端类型里不存在，转换时**直接丢弃**（其中不认识的按不透明块整段跳过）。
PC 独有的 `folder`（带 `[JsonIgnore]`）不需要写。

### 阶段七：补 JSON 键名

大部分类的 JSON 键就是字段名，少部分类用单字母混淆键（如 `PortraitModelData` 的
`a,p,y,l,u,...`）。键名在 cpp2il 输出里丢了构造参数，所以我们从 **PC 的明文 JSON**
反向学习：把 Switch 对象树和 PC JSON 并行下降，逐类记录键的顺序。

已知规律：多数混淆类的键是 `qwertyuiopasdfghjklzxcvbnm` 按字段顺序取前缀；
`PortraitModelData` 是历史上的乱序特例，已在 `keys.json` 里写死。

### 阶段八：封装成 PC 存档

1. 按 PC 的键名生成 JSON
2. `gzip` → 逐字节 `+KEY` → 前置 21 字节 `inner_key ^ 3`
3. 用固定的 DES 加密文件名写出（见 `converter/convert.py` 里的 `PC_NAMES`）
4. `CacheFixVer` 写 `154`

### 阶段九：实机验证

把生成的槽位目录放进 `%USERPROFILE%\AppData\LocalLow\guigugame\guigubahuang\Steam\CacheData\`，
启动游戏读档。

---

## 3. 使用方法

```bash
# 1) 安装依赖：只需要 Python 3.8+，无第三方库
python --version

# 2) 转换（默认输出到 ./out/<槽位目录>）
python converter/convert.py --switch "D:/exports/Switch/CacheData/1_abcd"

# 3) 直接写入 Steam 存档目录（会清空目标槽位内的文件！）
python converter/convert.py --switch "D:/exports/Switch/CacheData/1_abcd" \
                            --apply
```

`--apply` 的目标目录默认是
`%USERPROFILE%\AppData\LocalLow\guigugame\guigubahuang\Steam\CacheData\2_EXbsD5`，
可用 `--pc-slot` 指定别的槽位。

**操作前请自行备份 PC 存档**，并注意游戏自身的警告：手动备份的存档不要放在 `CacheData` 里。

---

## 4. 关键发现

几条踩过坑才确认的结论，供后来者省时间：

1. **`CacheFixVer` 不是闸门。** 我们把它从 `162` 改成 `154` 只是保险；
   实测游戏重写存档时**直接把它删了**，照样能读能存。PC 认的是"能解析的数据"，不是那个数字。
2. **Int32 的 tag 是"最小 .NET 整型"，不是字节宽度。**
   `1=byte`、`2=short`、`3=ushort`、`0=int`。把 tag 3 当成 8 字节会让 1.35 MB 的 `DataGrid`
   在偏移 197503 处崩掉——那里正好有 40000（超过 `short` 上限、适合 `ushort`）。
3. **字符串负载没有 `total`。** 只有 `[int32 字符数][UTF-16]`，`total` 是字段包装提供的
   （所以 `"Ray"` 的字段是 `0A 00 00 00 | 03 00 00 00 | "Ray"`）。
4. **null 就是长度 0。** `00 00 00 00` 不是"空容器"，是 null。
5. **结构体和 class 同构**：`[1B flag][int32 内部长][字段…]`。`Vector2Int` 的 9 字节 =
   `1 + 4 + 4`。
6. **`SByte` 是裸 1 字节**，不走 tag。这一个字段的偏差能让 7.7 MB 的文件全线错位。
7. **字典是"先全部键、再全部值"**，不是键值交替。
8. **加载卡在进度条最后一格 ≠ 读档失败。** 那通常是场景已经加载、但某个 UI 初始化
   抛异常导致加载界面不关闭。看 `Player.log` 里的堆栈能精确定位到类。

---

## 5. 排错

日志位置：`%USERPROFILE%\AppData\LocalLow\guigugame\guigubahuang\Player.log`

常见症状与含义：

| 现象 | 含义 |
|---|---|
| 存档列表看不到条目 | `CacheData` 本身解析失败，或文件名/目录结构不对 |
| 能看到条目但读档后卡最后一格 | 数据读进去了，但某个 UI 初始化抛异常（看堆栈里的类名） |
| 读档后内容缺失 | 某类的 JSON 键名没对上，被 PC 静默忽略 |

我们遇到过的一次真实故障：

```
System.ArgumentOutOfRangeException
  at UIMapMainMonthLog+<>c.<UpdateUI>b__7_0 (DataUnitLog+LogData+Data v)
  at UnityAPIEx.Sort[T](...)
  at UIMapMainMonthLog.UpdateUI()
  at SceneMap.Init()
```

原因是 `DataUnitLog` 里有些类的键名没映射到，PC 反序列化后集合为空，排序时索引越界。
修法就是补 `keys.json`。

---

## 6. 目录结构

```
.
├─ README.md
├─ LICENSE
├─ converter/
│  ├─ convert.py      # 一键转换入口
│  ├─ swcodec.py      # Switch 二进制编解码器
│  ├─ types.json      # 打包好的 C# 字段类型表（无需自备游戏装配体）
│  └─ keys.json       # 类 -> JSON 键名映射（含混淆类清单）
├─ tools/
│  ├─ Fields2.cs      # Mono.Cecil 字段表导出（供重新生成类型表）
│  └─ build_keys.py   # 从 PC 明文 JSON 重新学习键名映射
└─ docs/
   └─ FORMAT.md        # Switch 二进制格式规格（含证据）
```

---

## 7. 限制与免责

- 本项目**不包含任何游戏资源**，只包含我们自己写的代码与格式文档。
- **不要公开分享你自己的存档文件**：里面含角色名、世界种子、游戏进度等个人信息。
- 游戏更新后字段集合可能变化，`keys.json` 需要重新校准（`tools/build_keys.py`）。
- 仅用于**个人存档迁移**。请自行确认所在地区关于主机破解/模拟器的法律与用户协议约束，
  作者不承担由此产生的任何后果。
- 与游戏开发商、发行商无任何关联。

**License:** MIT（见 `LICENSE`）
