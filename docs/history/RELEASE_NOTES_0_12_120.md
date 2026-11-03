# v0.12.120 更新说明

当前为本地发布准备：**v0.12.120 / revision96**，尚未上传。源码本地配置和 staging 发布副本已同步；线上条目绑定及正式 userdata 接收器配置保持不变。版本从本地待发布的 v0.12.119 / revision95 递增；仓库最近已确认的实际发布基线仍是 v0.12.32，本轮未能重新核实线上版本。此前未上传的更新内容继续保留。

## 中文

1. 新增离线模型、动画、材质和贴图导出，支持原生资源包、OBJ、FBX、glTF、GLB、PNG 和 TGA。
2. 支持已存储的关键帧、命名动画片段和骨架蒙皮导出；转换格式需要 Blender，并需同步更新本地 MCP 服务。
3. 新增载具属性倍率调整、镜头与界面扩展、运输诊断和世界操作接口。
4. 修复接口识别、模块加载、预览失效及数据兼容问题，改进异常请求与读档恢复核对。
5. 移除试验道路、车辆与设施，撤销原版资源属性覆盖。

## English

1. Added offline model, animation, material and texture export to native packages, OBJ, FBX, glTF, GLB, PNG and TGA.
2. Added export of stored keyframes, named animation clips and skinning. Interchange conversion requires Blender and an updated local MCP server.
3. Added vehicle modifiers, camera and interface extensions, transport diagnostics and world-action interfaces.
4. Fixed interface detection, module loading, preview validation and data compatibility; improved failed-request and save-load recovery checks.
5. Removed experimental roads, vehicles and facilities, along with native-resource overrides.

## 准备与验收边界

- 更新前在模组目录外备份源码本地配置、完整发布副本和请求账本；工作流锁内确认当前 pending 为空，保留历史未知结果证据。
- 发布副本无 `content/tf3_mcp_bridge/no_gui/` 运行时目录，未清理外部账本、锁或邮箱。
- 发布副本 `check_mod_package.py --require-receiver`：通过，10个文件，无报告问题。
- 发布副本 Lua 离线编译：Lua 5.1–5.5及LuaJIT 2.1，在0和16个保留局部变量下共12项通过；不执行脚本。
- 本次提交前的导出相关测试：32项通过、3项跳过。跳过项需要 Blender，未以离线测试证明真实格式转换通过。导出前提见[资源导出](../reference/ASSET_EXPORT.md)。
- 游戏原生校验已于2026-11-03完成：在 My Mods 的本地 AI Bridge 页面执行“重新验证”，PC 和主机均显示“未发现问题”。本次导出报告修改时间为22:34:45，`modId.name=tnj_tf3_ai_bridge`，`criticalPc=false`、`criticalConsole=false`，两平台等级均为 `Info`，`messages=null`（无消息、警告或错误）。报告副本保留在本机 `output/` 发布准备目录。
- 校验前已另存当前地图为 `pre_mod_validation_0_12_120`，独立确认存档文件本次写入且大小稳定，再返回主菜单。校验后停留在模组中心；不将发布校验作为接口运营或长期模拟验收。
- 模组中心当前未登录，尚未确认登录后的线上更新提示及 Update 按钮，未上传，也未恢复监控。
- 实际 `mod.json`、`modinfo.json`、发布绑定及本机备份继续排除 Git；模型资产仍被忽略。默认不生成 ZIP。

后续按[发布流程](../guides/PUBLISHING.md)登录模组中心，确认更新已有线上条目的提示及 Update 按钮后，再执行获授权的上传。
