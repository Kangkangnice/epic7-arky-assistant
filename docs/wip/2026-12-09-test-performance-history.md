---
route: 历史全量性能回退审计
status: in-progress
owner: ChatGPT / 维护者
started: 2026-12-09
next_step: 查同机五历史版本共同节点的原生计数、耗时及结果；保留变化证据，不能用旧版本覆盖当前业务安全契约。
---

# 交接单：历史性能回退审计

## 一、实测锚点

独立调查，不移动本地Agent正在测的发布前第一批分支，亦不改第二批热点分支。当前 main 75fe24b。9月29日匹配缓存提交 [3183ecf](https://github.com/Kangkangnice/epic7-arky-assistant/commit/3183ecf5c) 导航122.7→67.7s；[1a27bb3](https://github.com/Kangkangnice/epic7-arky-assistant/commit/1a27bb380) 记载空闲四进程382→191s、内存紧张则502s。历史 [calibrated-results.json](https://github.com/Kangkangnice/epic7-arky-assistant/blob/75fe24b78e0d47cdb1ab0201c75aaa1feaaee0b5/tools/test_timing/_legacy_codex/calibrated-results.json) 3436节点/3435通过/1跳过/1277子测试，264.2s、进程树399.4MiB，19波中有双进程；确切日期与提交尚未定位，不宣称就是维护者记忆中的6–7分钟。12月1日1715s/19次启动见65b1d9d；12月3日单进程635.19s/309.92MiB/3756通过59跳过1292子测试见 [旧交付单第九节](https://github.com/Kangkangnice/epic7-arky-assistant/blob/4c074412630096a5dc0f89a6ce9d419f40519c09/docs/wip/2026-12-02-single-process-full-tests-delivery.md)，该本地基线的精确SHA未核实。12月8日9af43f4无探针1257.561s/4313通过74跳过1357子测试。不能把本机不同负载和分波口径当单一曲线。

以下为实际CI pytest日志（不同runner，Windows/Python3.11，不是同机配对）：

| PR | 秒 | 通过/跳过/子测试 | 原始job |
| --- | ---: | --- | --- |
| 44 | 1623.92 | 3924/5/1345 | [CI](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/46599721457/job/142477685893) |
| 46 | 1035.38 | 3742/59/1292 | [CI](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/46688844774/job/142790308171) |
| 47 | 1231.88 | 3933/59/1306 | [CI](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/46916633440/job/143586316803) |
| 48 | 1273.86 | 4015/59/1331 | [CI](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/47081418992/job/144166068296) |
| 50 | 1458.04 | 4079/78/1332 | [CI](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/47377948992/job/145197949471) |
| 52 | 1254.81 | 4210/79/1340 | [CI](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/47608156340/job/145951429763) |
| 55 | 1318.10 | 4276/79/1345 | [CI](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/47788959550/job/146526126387) |
| 62 | 1350.78 | 4298/79/1357 | [CI](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/47858522371/job/146765952963) |
| 77 (候选) | 1123.28 | 4308/79/1357 | [CI](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48008557837/job/147280628624) |

## 二、代码证据

- #46→#47（1ccbbd7→abe1cac）：core/matcher.py新增严格扫描，直接cv2.matchTemplate并判断双峰，不经普通标量LRU；vision_session 576行引入，公共弹窗新增共享关闭候选的严格8档上限及标题/关闭OCR佐证。15份新增视觉测试文件。不能只按测试数归因。
- #48→#50（6e98504→1d18aa7）：新增TEXT_FALLBACK_SCALES=(1,1.01,1.02,1.03,.99,.98)，匿名global_popups._locate_text走text=True，PC raw未过阈后追加5档smooth，原生分差门不适用于该入口；无登记旧兜底的匿名请求可能从1次扩大到6次。原匹配缓存仍是prepare后取键，未省每档前置成本。当前阶段三60128匿名重试与此机制吻合，但不是这次历史差分计量。
- #52包含单进程、ONNX线程、工作集和回放虚拟等待等混合改动；#55补56个文字锚点；#62统一骑士团OCR。均需实测，不能把PR耗时差当单项因果。
- 原始32MiB夹具缓存与当前128MiB不同，旧版本ONNX未统一单线程，新的逐测工作集修剪也影响耗时。历史受控样本将夹具预算固定32MiB、普通LRU固定2万、OpenCV/ONNX/BLAS线程1、关闭后期工作集修剪，以减少混杂。该配置不是正式发布门禁，只对照样本计算量。

## 三、受控对照

在独立runner、同一Python环境，依次读取#46/#47/#48/#50/#77的完整历史工作树；选15个共同真实回放/导航测试函数，保留所有参数化节点及原断言。实际选集、定义AST指纹、文件字节摘要、节点、各阶段结果、原生调用次数及秒数、环境和JUnit落盘。不会改历史工作树或production；探针仅包装cv2匹配/模糊/缩放/解码、RapidOCR调用及ONNX选项。固定样本不用于正式门禁或全量外推。定义相同不代表辅助函数、帧内容或业务契约相同；须审阅改变的节点和输入。原生嵌套秒数可能重叠，不相加。单轮顺序仍有预热/runner波动，优先分析次数变化；需要确证时只对突出相邻节点做两对配对。历史版本如无法通过同一环境或节点不一致，记录故障，不为比较而篡改断言。当前尚无实测结果。

## 四、取舍与验收

未解决：历史264.2s的确切版本、旧6–7分钟原始日志、12月3日精确本地提交、跨版本共同节点新增计算量。结合当前阶段三报告与本次计数定位后，只在证据充分时设计保留安全契约的候选。禁止回滚严谨识别、漏掉弹窗、改默认后端或删除测试来追求旧数字。本机第一批继续测试；独立工作流只跑指定小样本，不重跑全量。临时探针和工作流不进入main；可复用证据进长期报告PR #85。

首轮 [48191671906](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48191671906) 原始artifact 16232545872已读取：#46实际27节点，25通过2跳过，123.20s；两个远征导航函数虽存在AST却未被收集（不能把源码存在当成实际节点）。选集校验正确阻止继续。缩为其余15个函数，并在缺失时打印具体集合差；不改旧测试。后续必须以实际全节点与结果一致性判断可比性。原首轮只保留诊断，不能与新轮直接配对。
