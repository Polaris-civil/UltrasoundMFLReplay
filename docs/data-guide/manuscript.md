---
title: 超声漏磁同步回放数据使用指南
lang: zh-CN
---

本指南说明数据目录结构、文件命名和加载步骤。将软件解压后，按以下规则放置数据，再在软件中选择对应数据集。


# 推荐目录结构

解压软件后，建议把“软件”文件夹放在一个总目录内，并在它旁边建立 data 文件夹。  
示例（20251221 是数据集名称，可以改成实际检测日期）：  

```text
portable-release/
├─ 软件/
│  ├─ UltrasoundMFLReplay.exe
│  ├─ _internal/
│  ├─ config.json
│  ├─ update_settings.json
│  └─ 数据放置说明.docx
├─ data/
│  └─ 20251221/
│     ├─ 漏磁/
│     │  ├─ EX01/
│     │  │  ├─ leftxchannel1.dat
│     │  │  ├─ leftzchannel1.dat
│     │  │  └─ 其余通道 DAT 文件
│     │  ├─ EX02/
│     │  ├─ EX03/
│     │  └─ EX04/
│     ├─ 超声/
│     │  ├─ csv/                 原始主 CSV
│     │  └─ data/                转换后的数据
│     │     ├─ manifest.json
│     │     ├─ chunk_000000.bin
│     │     └─ 其他 chunk_*.bin
│     └─ config.json             数据集配置
├─ annotations/                 人工标注
└─ model_results/               模型结果 可选
```

总目录不一定要叫 portable-release，也可叫 ReplayPackage。  
推荐沿用“软件”“data”“漏磁”“超声”“csv”“data”这些目录名。  
中文目录是支持的；移动整套目录时，保留内部相对结构即可。  

# 数据集文件夹怎么命名

推荐按检测日期命名：YYYYMMDD，例如 20251221、20261009。  
同一天有多套数据，可命名为 20261009_A、20261009_B。  
每套数据独立放在 data 下，不能把不同检测批次的漏磁和超声混在一起。  
目录名称用于区分数据集，不要求必须使用某一个固定日期。  

# 漏磁数据怎么放

每个漏磁段放在单独的 EX 文件夹中，建议 EX01、EX02、EX03……  
使用两位数字，避免 EX1、EX10、EX2 的名称排序问题。  
保留原始分段顺序，不要随意对调段名。  
每段需要 32 个通道文件，文件名保持原样：  
  leftxchannel1.dat  ～ leftxchannel8.dat  
  leftzchannel1.dat  ～ leftzchannel8.dat  
  rightxchannel1.dat ～ rightxchannel8.dat  
  rightzchannel1.dat ～ rightzchannel8.dat  
例如 EX01 中应包含 leftxchannel1.dat、leftzchannel1.dat，直到  
rightxchannel8.dat、rightzchannel8.dat，共 32 个文件。  
文件直接放在 EX01 内，不要再多套一层文件夹。  
不必强行建立 EX01～EX04 四段；按实际数据段数放置。  
同一段内所有通道需完整且记录数一致。  
DAT 必须是软件支持的原始二进制格式；改扩展名不能转换数据格式。  

# 超声数据怎么放（以下两种方式任选一种）

方式 A：已有转换后的二进制数据  
将 manifest.json 和所有配套 chunk_*.bin 一起放进：  
  data/数据集名称/超声/data/  
不要只复制 manifest.json，也不要改 chunk 文件名或清单内容。  
方式 B：只有原始 CSV  
将主 CSV 放进：  
  data/数据集名称/超声/csv/  
主文件名必须以 _S数字.csv 结尾，例如：  
  检测数据_S0.csv  
  检测数据_S1.csv  
  检测数据_S2.csv  
前缀可以不同，但请保留设备导出的原始名称和分段编号。  
文件头需包含 Track、ID、GateNo、Depth、Mileage 字段。  
软件读取主文件 *_S0.csv、*_S1.csv 等；*_S0_0.csv、*_S0_1.csv  
这样的拆分文件不会作为主 CSV 自动转换。若只有拆分文件，需先按原始  
导出规则整理成主 CSV，不能简单改名代替合并。  
首次加载可能较慢，转换结果写入“超声/data”，原 CSV 不会删除。  
之后使用生成的缓存，不必每次转换。  

# 在软件里加载

1. 双击 软件/UltrasoundMFLReplay.exe。  
2. 初次启动找不到默认数据时，打开“回放”页。  
3. 点击“选择数据并加载…”。  
4. 建议直接选择 data/数据集名称，例如 data/20261009。  
   也可以选择包含“软件”和“data”的总目录；多套数据时直接选日期目录更明确。  
5. 加载后检查漏磁、超声和同步关系是否正确。  
选中新的数据集后，软件会在对应数据集目录保存独立 config.json。  
新数据的接头位置、超声接头 ID、同步偏移与里程标定需要按实际检测校准，  
不能认为软件附带的旧数据校准值适用于所有新数据。  
后续移动或备份数据时，请保留该数据集的 config.json。  

# 标注和模型结果

标注写入当前配置指定的 annotation_dir。推荐结构为：  
  annotations/数据集名称/  
请备份整个 annotations 文件夹；不要删除已有标注 CSV 或 manifest.json。  
如果数据集自带 config.json，标注位置以它的配置为准。  
模型结果不是必需文件；有结果时可在“模型”页选择对应结果文件。  

# 常见注意事项

不要只复制 EXE，必须保留 _internal 和 config.json。  
软件和数据可以放在不同磁盘，使用“选择数据并加载…”选择实际数据目录。  
建议放在本机 SSD 和有写权限的目录，首次转换需额外磁盘空间。  
不要直接在压缩包里启动，也不要放在无写权限的 Program Files 目录。  
备份或拷走整个总目录时，请先保存标注并关闭软件。  
