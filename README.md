# 超声—漏磁同步回放

## 使用与拷贝

直接双击 `portable-release/软件/UltrasoundMFLReplay.exe`。
换电脑时拷走整个 `portable-release` 文件夹，包括软件、data、annotations、model_results 和各自的配置。目标电脑不需要安装 Python。不要只拷 EXE；`_internal` 是运行所需依赖。

## 随机扫描与审阅

1. 在「模型 → 特征扫描」选择「焊缝与振动（漏磁频带）→ 随机分段扫描」。填写总公里数和段数，默认 20 km 分 10 段。每段至少 5 m。程序只在同一漏磁文件段的连续数据内抽取，区段互不重叠。每次扫描都会重新抽样。
2. 点区段文字跳到段首。列表优先显示漏磁 DAT 线路里程，没有线路里程时显示接头相对米数。打开「审阅模式」后，漏磁图上沿的绿色线条表示抽样范围。
3. 在左股或右股信号上右键选择「振动漏报」「焊缝漏报」或「误报」。误报须点击本次扫描的同股候选，重叠时再选择具体候选。类别判错时，先记录原类别误报，再记录实际类别漏报。
4. 标错时，在「审阅标记」列表选中对应记录，点击「删除标记」或按 Del，核对股别和里程后确认。也可直接右键点击图上的彩色标记删除。刚标错的最后一条可以直接点「撤销」。删除只影响人工审阅记录，原始扫描结果不变。
5. 对照区段列表的起止里程，连续看完左右股直到段尾，再勾选段号。若列表显示公里+米，可在「回放 → 里程显示」选择「线路里程（公里+米）」对照。扫描完成、标记、删除、撤销及勾选时，软件会自动保存到程序目录下的 `outputs/焊缝与振动辨识/*_审阅.json`，也可点「导出 JSON」另存。重新扫描会生成新文件，当前版本不支持从旧报告恢复审阅。

JSON 的 `segments` 保存每段区间和统计，`predictions` 是原始候选，`records` 是人工记录。每股按事件计数，未标为误报的候选视作命中。`reviewed_summary` 仅包含已勾选区段，`summary` 是全部抽样段的统计，未审完时为暂估。两者均按总体、焊缝、振动分别给出查准率、召回率、F1、漏报占比、误报占报告数比例及每公里误报与漏报数。比率在 0～1 之间，分母为零时写为 `null`。

## 项目目录

- `portable-release/`：唯一正式便携分发目录，包含软件、数据及标注。
- 根目录 Python 文件、`assets/`、`web/`：程序源码及资源。
- `tests/`：仍用于回归验证的测试。
- `docs/`：详细使用说明、发布说明和历史迁移资料。
- `archive/`：历史资料，保留备份，不用于日常启动。
- `build/`：可重新生成的构建缓存。
- `release-assets/`：线上发布的 ZIP；不需要随便携目录拷走。

## 构建与发布

在项目根目录运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\build_desktop.ps1
powershell -ExecutionPolicy Bypass -File .\package_update_release.ps1
```

构建直接更新 `portable-release/软件` 的 EXE 和 `_internal`，保留已有配置、数据及标注。临时打包目录在成功后移除，不再保留第二份 dist 程序。
版本号在 `version_update.py` 的 `APP_VERSION`；发布 ZIP 固定为 `release-assets/UltrasoundMFLReplay-windows-x64.zip`。

源码运行：`python desktop_app.py --config config.json`。
回归验证：`python tests/test_version_update.py`、`python tests/test_responsive.py`、`python tests/test_portable_no_data.py`。
