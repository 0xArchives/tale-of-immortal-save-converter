# Switch 存档二进制格式规格

> 本文是本项目逆向过程的完整记录，包含已确认的结构、证据与闭合验证表。
> 文中路径与角色名已脱敏。

# 鬼谷八荒 · Switch 存档（CacheData/*.cache）二进制格式逆向记录

> 结论先行：**容器层（文件结构）已经基本破译**，并已做到「用代码从零重建一个 Switch 存档文件、字节完全一致」。
> 尚未破译的是**每个字段的值类型**（它不存在于文件里，来自 C# 反射），以及 `CacheData` 末尾 8 个字段的精确编码。

---

## 0. 两个平台的存档到底差在哪

| | Steam / PC | Nintendo Switch |
|---|---|---|
| 文件名 | DES-CBC 加密后 Base64，`/`→`@`，如 `O33a@9fkh++YwffVNeV1RA==` | 明文，如 `DataUnit.cache` |
| 文件内容 | `gzip(JSON)` 再按字节混淆（`byte[i] + KEY[i%23]`，头部 21 字节 `inner_key[j]^3`） | **`gzip(自定义二进制)`**，无混淆 |
| 版本标记 `CacheFixVer` | ASCII `154` | ASCII `162` |

也就是说：
* PC 端写的是 **JSON**，Switch 端写的是 **二进制对象图**。
* 两者共用同一套类结构（字段名、顺序、含义完全一致），只是序列化器不同。
* PC 版客户端里**没有**这个二进制反序列化器的代码（`CacheMgr` 只有 `DataToJson` / `JsonToData`），
  所以官方「存档不互通」不是限制，而是**根本没写另一边的读取代码**。

---

## 1. 压缩层

Switch 的 `.cache` 文件就是**标准 gzip**，没有任何加密/混淆：

```python
raw = open(path, "rb").read()
blob = gzip.decompress(raw)      # 直接成功
```

---

## 2. 头部：类型表（schema）

```
[1B  格式版本 = 0x01]
[1B  类型个数 typeCount]

typeCount × {
    [int32 charCount][UTF-16LE 类型名]
    [1B  字段个数 fieldCount]
    fieldCount × {
        [int32 charCount][UTF-16LE 字段名]
        [1B  字段序号]        // 1..N，连续
        [1B  默认值宽度]       // 1 或 2
        [默认值宽度 bytes 默认值]
    }
}
```

* 类型名是 .NET 全名，嵌套类用 `+`，例如 `DataBuildCommon+Common`、
  `System.Collections.Generic.Dictionary`2[System.String,System.String]`。
* 字段名是可读的（`back` / `body` / `createTicks` …），而 PC 的 JSON 里是混淆过的
  单字母键（`a` / `p` / `y` …）。**两者按位置一一对应**（已用 `PortraitModelData`
  的 19 个字段在两边逐一对齐验证）。

---

## 3. 数据段

```
[int16  引用类型个数 refCount]
refCount × {
    [int16 slotIndex]           // 0..refCount-1 的一个排列（哈希槽顺序）
    [int32 charCount][UTF-16LE 类型名]
}
[1B   0x00]                     // 恒为 0（含义未知）
[int32 rootLen]                 // 根对象字段区长度
[rootLen bytes 根对象字段区]
```

> 当 `refCount == 0` 时，这一段退化为 `00 00 | 00 | [int32 rootLen]`，
> 也就是前面看到的「3 个 0 + 长度」——之前一直以为是固定 3 字节头，
> 其实是 `[int16 0][1B 0]` + 长度。

`rootLen` 之后到文件末尾**恰好**是 `rootLen` 个字节，没有多余填充。
这一点在 10 个文件上逐一验证通过（误差 0）：

| 文件 | dataLen | rootLen | 起点 |
|---|---|---|---|
| CacheData | 161 | 154 (161−7) | 7 |
| DataObject | 427019 | 427012 | 7 |
| DataUnit | 7693599 | 7693592 | 7 |
| DataWorld | 31474 | 31467 | 7 |
| DataUnitDie | 1312211 | 1312204 | 7 |
| … | | | |

带类型表的那 4 个文件（DataBuildCommon / DataMap / DataBuildTown / DataBuildSchool）
则满足 `rootLen = dataLen − 表尾偏移 − 5`，同样精确闭合。

根对象的类型 = 名字里包含文件名的那一个，例如
`CacheData` → `CacheMgr+CacheData+Data`，
`DataBuildCommon` → `DataBuildCommon+Common`。

---

## 4. 字段值编码（已确认部分）

### 4.1 整数
```
[1B sizeTag][值]
sizeTag = 0 → 4 字节
          1 → 1 字节
          2 → 2 字节
          (3 → 8 字节，推测，见 §6)
```
小端。已在 `PortraitModelData` 的 19 个字段上、两份存档中反复验证。

### 4.2 字符串
```
[int32 totalLen = 4 + 2n][int32 n][n 个 UTF-16LE 字符]
```
例：`0A 00 00 00 | 03 00 00 00 | "Player"`（totalLen=10 = 4 + 2×3）。

### 4.3 对象（作为字段时）
```
[int32 totalLen = 5 + innerLen][1B 00][int32 innerLen][字段…]
```
例：`CacheData` 的 `modelData` —— `3A 00 00 00 | 00 | 35 00 00 00 | 53 字节字段区`
（58 = 5 + 53）。

### 4.4 对象（作为集合元素 / 字典值时）
```
[1B 00][int32 len][字段…]
```
（少一层外层长度。）

### 4.5 列表
```
[int32 totalLen][int32 count][元素…]
```
例：`DataBuildHonorVillage` 的 `allDogzProps`（3 个 `{group,level}`）：
```
1F 00 00 00            总长 31 = 4 + 27
03 00 00 00            3 个元素
 00 | 04 00 00 00 | 01 01 01 01     {group:1, level:1}
 00 | 04 00 00 00 | 01 02 01 01     {group:2, level:1}
 00 | 04 00 00 00 | 01 03 01 01     {group:3, level:1}
```

### 4.6 字典
```
[int32 totalLen][int32 count]
    count × { [int32 keyLen][UTF-16LE key] }      ← 先写全部 key
    count × { value }                             ← 再写全部 value
```
例：`DataBuildHonorVillage` 的 `allBuild`（1 项）：
```
85 02 00 00           总长 645
01 00 00 00           count = 1
06 00 00 00 | "MMmxE7"                        key
00                                            (0x00 标记)
6C 02 00 00           value 对象长 620
…                     value 字段区
```
`DataObject` 的 `allObject`（38 个 key）同样完全闭合：
38 个 key 依次读出后正好落到 value 区起点。

### 4.7 空容器 / null
```
04 00 00 00 | 00 00 00 00        → totalLen=4, count=0
```
`DataBuildHonorHill` 的 `{"allBuild":{}}` 就是这个形状。

---

## 5. 里程碑：字节级重建

`DataBuildHonorHill.cache` 的整份内容用下面 15 字节就完全确定：

```python
struct.pack("<h", 0)        # refCount = 0
+ b"\x00"                   # 恒 0
+ struct.pack("<i", 8)      # rootLen = 8
+ struct.pack("<i", 4)      # allBuild: totalLen = 4
+ struct.pack("<i", 0)      #            count  = 0
```

结果 `00 00 00 08 00 00 00 04 00 00 00 00 00 00 00`，
与新旧两份 Switch 存档 **逐字节相同**（MATCH=True / MATCH=True）。

即：**「从 JSON 生成 Switch 存档」这条路本身是通的**，只是要补完所有字段类型。

---

## 6. 还没解决的部分

| 问题 | 说明 |
|---|---|
| **字段值类型不在文件里** | schema 只存字段名，不存「这个字段是 int / string / 对象 / 列表」。序列化器靠 C# 反射知道类型，所以文件里没有。只能靠 PC 的 JSON 结构 + 多份存档交叉推断，逐字段建立类型表。 |
| **歧义** | 整数的 `sizeTag`（0/1/2）和「长度前缀」的首字节都可能是 0x00，单看字节无法区分，必须靠结构闭合约束来判定。 |
| **int64 的 tag** | `createTicks` 是 8 字节，但没观察到明确的 tag 字节，推测 tag = 3。 |
| **`CacheData` 末尾 8 个字段** | `dieInfo / resurgeTime / fixPatch / createTicks / saveTicks / animaWeapons / triggerFiveFlowers / cacheVersion`，共 47 字节。已确认 `06 00 00 00 | 01 00 00 00 | 01 01` 是 `animaWeapons` 列表（[1] / [2]），`a2 01` 疑似 `cacheVersion = 418`，其余仍有一处不闭合。 |
| **多态** | 50+ 类型、1279 个（类型,字段）对，存在 `System.Object` 字段与继承，元素可能带运行时类型标记。 |
| **版本闸门** | PC 端 `CacheFixVer = 154`，Switch 端 `= 162`。就算转换成功，PC 也可能因为版本号更高而拒绝/重刷。 |

工作量统计（同一份存档内）：

```
类型总数 322 个；字段槽位 1782 个；去重后 (类型,字段) 1279 对
最大单文件：DataUnit 51 个类型 / 399 个字段 / 7.69 MB 数据
```

---

## 7. 可行性判断

* **格式本身**：可解。容器层已经吃透，剩下的字段类型可以从 PC 的 JSON 反推（JSON 里有键名和值的种类），
  再用多份存档做闭合验证。
* **工作量**：1279 个字段的类型表 + 逐文件验证 + PC 端注入。不是「几步就能完成」，而是需要数天的持续攻坚。
* **真正的风险**：不是解码，而是 ① `CacheFixVer` 154↔162 的版本校验；② PC 端可能还有别的
  「存档合法性」校验（platform 字段、slot 序号、时间戳）；③ 就算全部通过，PC 也可能在读取后用
  `JsonToData` 重写一份、把 Switch 独有的字段丢掉，造成隐性损坏。

**所以：技术上「有路」，但成本和不确定性都显著高于一般存档转换。**

---

## 8. 后续进展：编解码器已跑通（2026-12-11 更新）

### 8.1 字段类型从哪来（关键突破）

不需要跑游戏。MelonLoader 已生成两份 `Assembly-CSharp.dll`：

| 文件 | 用途 |
|---|---|
| `MelonLoader\Dependencies\Il2CppAssemblyGenerator\Cpp2IL\cpp2il_out\Assembly-CSharp.dll` | 真实字段名 + 字段类型 + 自定义特性 |
| `MelonLoader\Managed\Assembly-CSharp.dll` | Il2CppInterop 代理，字段以属性形式存在 |

用 Mono.Cecil 导出成 `fields2.txt`（14888 个类型的字段表），再和 Switch 的 schema 按名对账：

* **序列化规则**：`public` 字段 且 不带 `[JsonIgnore]`（`JsonProperty` 只在键名混淆的类上出现）
* **继承链拍平**：自己的字段在前，基类的字段接在后面（与 PC 的 JSON 键顺序一致）
* **泛型替换**：`BuildBase<T1,T2>` 的 `T2` 需要替换成实参
* **对账结果**：215 个 Switch 类型 → 184 个字段列表完全一致；13 个差异全是 Switch 版新增字段
  （`objBuildData`、`objEventData`、`pluginsData`、`modificationsData`、`Data` 的 4 个）

### 8.2 最终确认的值编码

```
字段   := [int32 totalLen] payload        ; totalLen == 0 表示 null
原始类型例外（无长度前缀）:
   Int32/enum  := [1B tag][值]   tag 0→4B, 1→1B, 2→2B, 3→8B   (变长压缩)
   Int64       := 8 字节裸值（不压缩）
   Boolean     := 1 字节
   Single/Double := 4/8 字节
payload:
   String      := [int32 n][UTF-16]
   List<T>     := [int32 count][元素…]
   Dictionary  := [int32 count][全部 key…][全部 value…]
   class       := [1B 0][int32 innerLen][字段…]
   空容器      := 04 00 00 00 00 00 00 00
   结构体      := 字段直接内联（无 flag/长度）
集合元素/字典值:
   原始类型 → 同上内联
   String   → [int32 n][UTF-16]
   class    → [1B 0][int32 innerLen][字段…]   （无外层 totalLen）
```

### 8.3 往返验证（decode → encode 字节完全一致）

`swcodec.py` + `rt.py`，对两份 Switch 存档逐文件验证：

```
CacheData, DataBuildCommon, DataBuildHonorHill, DataBuildHonorVillage,
DataBuildTown, DataObject, DataTerr, DataUnitDie, DataUnitLog, DataWorld
```

新存档（`2_IFCBXl`）**10/14 全部 True**，含 427 KB 的 `DataObject`（38 键嵌套字典）和
51 字段的 `DataWorld`。

尚未通过：`DataBuildSchool`、`DataGrid`、`DataMap`（`UnityEngine.Vector2Int` 已支持，
仍需逐个定位），以及老存档里的个别数据相关分支。

### 8.4 复现

```powershell
$env:PYTHONIOENCODING='utf-8'
python Fields2.cs 编译产物 .\Fields2.exe <Assembly-CSharp.dll> fields2.txt
python rt.py                     # 全部文件
python rt.py DataWorld.cache     # 指定文件
python diag.py DataMap.cache     # 定位失败字段
```

