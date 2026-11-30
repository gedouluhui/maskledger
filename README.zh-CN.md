# MaskLedger

**看清分割标注在转换过程中丢掉的结构。**

[在线交互演示](https://gedouluhui.github.io/maskledger/) · [English](README.md) · [本地交互示例](docs/index.html)

比较转换前后两份 COCO 实例分割 JSON，定位填孔、区域连接、小结构消失、像素偏移，以及实例缺失／新增、类别和 crowd 变化。无需模型、GPU、数据库或上传图片。

## 快速运行

```sh
git clone https://github.com/gedouluhui/maskledger.git
cd maskledger
python -m pip install .
maskledger demo --out demo-output
```

打开 `demo-output/index.html`。内置环形、孤岛、细线等样本全部自制，报告来自真实计算，不是预写答案；发布前还会核验分量与孔洞对照。下载并打开 `docs/index.html` 可免安装查看已生成示例。

```sh
maskledger compare before.json after.json --out conversion-report
```

默认要求 annotation ID、image ID 与尺寸对应。标注顺序不同不影响结果；不会靠“形状最相似”悄悄补配对。转换改变 ID 时，可传 `--id-map mapping.json`：

```json
[{"reference_id": 7, "candidate_id": 42}]
```

映射必须一对一，未映射项明确记为缺失或新增。输出目录必须不存在，不覆盖原数据。

## 分量与孔洞事件（可选）

```sh
maskledger compare before.json after.json --components --out component-report
```

开启后，每个已比较实例的 `report.json` 增加 `components`，HTML 增加可展开的证据面板。其中包含确定性的参考／候选分量记录（`id`、`area`、`bbox` 为 `[x, y, width, height]`，以及孔洞记录）：

- `merge`：多个参考分量与同一个候选分量有重叠；
- `split`：同一个参考分量与多个候选分量有重叠；
- `appear` / `disappear`：没有正重叠的对应分量；
- `hole_filled` / `hole_opened`：明确记录孔洞归属变化区域的面积与 bbox，包括部分填充以及环形孔洞与外部连通。

分量 ID（`c1`、`c2`……）按光栅顺序分配，绝不使用 SciPy 标签号。merge 与 split 事件带正像素重叠计数；appear/disappear 没有正重叠对应分量，因此 `overlaps` 为空列表。多对多变化会同时产生 merge 与 split。完全不重叠的纯平移产生消失／新增证据，**不会**误判为合并。这些结构观察立足于已声明的实例配对，不推断标注身份或转换原因。仅对存在重叠关系的分量报告孔洞证据，避免整个分量消失时重复计数。

默认关闭此分析，以保持 schema-1 报告的原有字段与资源开销。Python 可调用 `audit_coco(..., component_analysis=True)`。像素指标与预览仍使用全分辨率测量；分量 ID 仅在当前发现内有效，不保证跨比较稳定。派生分量 bbox 是结构证据，不用于校验 COCO 声明 bbox 字段。

## 如何读报告

参考、候选、差异三幅图与指标来自同一次审计。蓝色是删除像素，橙色是新增像素，灰色是保留区域；指标使用全分辨率，预览可能缩小。

IoU、面积、像素增减之外，报告还比较连通分量和孔洞。前景使用 8 邻接、背景使用 4 邻接；空并集的 IoU 是 `null`，不伪装为满分。最多 80 项有图片预览，每项最长边不超过 384 像素；掩膜先降采样再着色，预览生成不会创建全分辨率 RGB 缓冲。所有数值发现仍完整保留，并使用全分辨率掩膜计算。

退出码：`0` 完整且等价；`1` 完整但有变化；`2` 无法完成可靠比较。`demo` 的退出 0 表示正反对照按预期运行，并不表示变化样本“没有变化”。

## 边界

仅支持同一图像坐标空间的 COCO polygon 与压缩／非压缩 RLE。首版不直接导入 YOLO 文本、不猜测实例身份、不读取原图检查 EXIF，不检查 bbox／关键点，也不评估模型或源标注是否正确。COCO polygon 按其光栅化语义求并集，不能冒充原生带孔多边形。

完整预算、Python API、测试入口和已有替代工具见英文说明。资源限制是工作量约束，不是恶意媒体沙箱或进程内存上限保证。报告中含类别名和掩膜预览，分享真实数据前请自行检查。

### 输出锁归属与恢复

发布输出时会在同级创建 `.<输出目录名>.lock`，使用 `O_EXCL` 保留目录，并以有界 JSON 记录 `schema_version`、`pid`、`process_start`、`host`、`created_at` 和唯一 `nonce`。平台无法提供进程启动标识时，`process_start` 才为 `null`。Linux 使用 `/proc/<pid>/stat` 的启动 ticks 加 boot identity；Windows 通过有限权限的 Win32 API 查询进程创建时间，不为此新增依赖。

只有同一主机上可确认所有者已消失，或 PID 已复用且可用的进程启动标识不同，才会恢复锁。PID 仍存在但身份不可用、主机不符、元数据畸形／不完整、权限不明或 I/O 不确定时，均拒绝继续并保留锁；仅凭锁存在时间绝不会判定为已废弃。同一用户账户下的协作写入者会先持有按目标区分的操作系统获取 guard（POSIX `flock` 或 Windows 字节区间锁）。guard 位于固定的用户级缓存中，以规范化真实路径和平台大小写策略为键，不依赖 `TEMP`/`TMPDIR`，因此路径别名不会让旧锁检查、移动与新锁创建交错；进程退出或崩溃时 guard 自动释放。恢复前先把已验证的旧路径移走，再核对移动后的 inode；若发现意外替换则保留该文件。该机制只面向协作写入者，不声称抵抗恶意文件系统替换、强制删除或断电。手动删锁前请确认没有事务持有目标目录。

加载阶段仍验证全部分割（包括未匹配标注），但不分配布尔掩膜；审计只逐次解码实际比较或生成预览所需的掩膜，不在内存中缓存全部掩膜。Schema-1 报告、像素／拓扑语义及资源预算保持不变。

### 开发与验证

```sh
python -m pip install build==1.2.2.post1 setuptools==77.0.3 wheel==0.45.1
PYTHONPATH=src python -m unittest discover -s tests -v
python scripts/test_mutants.py --source
python scripts/check_docs.py
python -m build --no-isolation
python scripts/verify_distribution.py --out artifacts/installed-check
```

CI 先构建 wheel 和 sdist，再安装实际 wheel 及依赖，并使用 `python -I -m unittest discover -s tests -v`、`LEDGER_TEST_INSTALLED=1` 且不设置 `PYTHONPATH` 运行测试。安装产物测试会拒绝从 checkout 的 `src` 导入。分发检查器从 sdist 构建，在全新虚拟环境安装，并在源码树外以隔离导入运行完整测试和 demo；变异检查明确使用临时源码副本，与安装产物检查分开。

自有代码与样本使用 MIT；依赖保持各自许可证。没有捆绑外部数据、模型或私有文件。核心曾经过独立审查及修复复核；0.1.2 新增的安装包、单次解码与锁恢复改动也已完成独立 scoped re-review。尚未进行外部真实用户验证。

## 快速开始与支持状态

### 问题
发现两个 COCO 实例分割标注文件之间转换时丢失的像素与拓扑结构。

### 安装
```sh
python -m pip install .
```

### 成功命令
```sh
maskledger demo --out demo-output
```
预期：真实审计器复现已知的变更和未变更对照；退出码 0。

### 故意失败命令
```sh
maskledger compare demo-output/reference.json demo-output/candidate.json --out conversion-report
```
预期：合成变更标注产生 changed 报告；退出码 1。

### 证据与覆盖边界
证据包括手写拓扑用例、一像素桥接与开环样本、SciPy 标签反转变换、纯平移、部分填孔面积证据、对照 pycocotools 的压缩 RLE 检查、真实 CLI 输出与退出码、恶意标签文本、精确大整数 ID 浏览器数据、畸形 JSON、原生光栅限制、旧锁恢复与进程身份、解码次数核验、变异检查，以及干净环境中的安装 wheel 验证。没有转换日志时，差异不会自动被判定为错误标注或转换器缺陷。

### 支持状态
版本 0.1.3 支持 Python 3.11+ 和文档中的 COCO polygon/RLE 子集。安装包、单次解码与可恢复锁改动已完成独立 scoped re-review；外部真实用户验证仍待完成。维护为尽力而为，不提供 SLA。

### 限制
不支持直接导入 YOLO/LabelMe、推断匹配、图像内容检查、自动修复、语义真值和模型质量。拓扑采用 8 连通前景和 4 连通背景；工作负载保护不是安全沙箱或硬内存保证。输出锁恢复假设协作写入，不防御恶意文件系统替换。
