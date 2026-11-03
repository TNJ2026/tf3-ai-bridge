# v0.12.119 更新说明

本地模组信息已准备，尚未上传。以上次实际发布的 **v0.12.32** 为比较基线；本次只更新介绍，模组版本仍为 **v0.12.119 / revision95**。

## 中文

### 新增功能

1. 载具属性倍率：读取和调整单车速度、噪音、污染及舒适度倍率，支持预览、存档备份、确认提交和独立结果核对。
2. 原生界面扩展：提供镜头定位与跟随、驾驶舱切换、地图标记、范围与路径展示、界面引导，以及声音、语音和过场相关接口。通过能力查询确定当前游戏支持的入口。
3. 运输与环境诊断：新增游戏性能、列车阻塞、线路终端分配建议、目的地市民及环境噪音／污染采样查询。
4. 世界操作目录：新增产业生产与发展、车辆发车控制、城市与建筑属性、日期和环境、库存及自定义实体等操作的查询、预览与执行入口。按接口支持范围开放，保留备份、单次提交和结果核对保护。

### 修复与调整

1. 修复部分原生接口被误判为不可用，以及世界操作模块无法加载的问题。
2. 修复游戏暂停时内部计数变化导致有效预览被误判失效的问题，继续核对实际游戏状态变化。
3. 修复城市相关操作因读取无关字段导致预览失败的问题。
4. 修复库存、自定义实体及模型状态数据读取、参数适配和嵌套数据转换的兼容问题。
5. 改进异常请求及读档恢复后的状态核对，避免将失败或尚未确认的操作误判为完成。
6. 清理开发期间新增的试验道路、车辆、直升机、农场及运输维护设施，撤销原版资源属性覆盖；当前模组只保留 AI 桥接及其界面资源。

## English

### New features

1. Vehicle modifiers: read and adjust per-vehicle speed, noise, pollution and comfort multipliers, with previews, save backups, confirmed submission and independent result checks.
2. Native interface extensions: camera focus and follow, cockpit switching, map markers, areas and paths, interface guides, and sound, voice-over and cutscene interfaces. Capability queries identify the entry points supported by the current game.
3. Transport and environmental diagnostics: query game performance, blocked trains, suggested line-terminal assignments, destination citizens, and sampled noise and pollution values.
4. World-action catalog: discover, preview and execute supported operations for industry production and development, vehicle departures, town and building properties, dates and environment, stocks and custom entities. Actions retain backup, single-submission and result-check safeguards.

### Fixes and changes

1. Fixed native interfaces being incorrectly reported as unavailable and the world-action module failing to load.
2. Fixed valid previews being rejected when internal counters changed while the game was paused, while retaining checks for actual game-state changes.
3. Fixed town-action previews failing when unrelated fields were read.
4. Fixed compatibility issues with stock and custom-entity data, model states, parameter handling and nested-data conversion.
5. Improved checks for failed requests and state reconciliation after save-load recovery, avoiding premature completion reports.
6. Removed experimental roads, vehicles, helicopters, farms and transport or maintenance facilities added during development, together with native-resource overrides. The mod now contains only the AI bridge and its interface resources.

## 使用说明

新增接口仍需配套本地 MCP 服务及兼容客户端。具体可执行操作取决于游戏支持情况和用户授权；接口存在不等于所有场景或效果均已验收。

源码和本地 staging 的 `_metadata/modinfo.json` 使用上述内容的中英文精简摘要，本页保留详细说明。现有模组名称、作者、标签、链接、接收器及线上更新绑定保持不变；本次没有上传、重载或恢复监控。
