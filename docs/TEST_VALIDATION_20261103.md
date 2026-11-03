# 离线验证 — 2026-11-03

本轮修复开发环境和导出测试依赖配置，未修改游戏侧模组、安装件或发布元数据，未连接游戏、上传、重载或恢复监控。

## 修复

- 原 `server/.venv` 引用已不存在的 Python 3.14 安装。保留旧环境到 `output/repair_20261103/venv_before/`，使用当前桌面捆绑的 CPython 3.12.14 重建环境，安装 `test` 和 `export-test` extra。此环境依赖本机运行时路径，不随仓库分发。
- `assimp_py>=1.2` 要求 Python 3.12及以上；添加对应 Python marker，保留主项目 Python 3.11兼容声明。Python 3.11未在本轮实际执行测试。
- 同步 `server/uv.lock`，锁文件检查通过。未请求整体升级已有依赖。
- 更新中英文 README 的验证入口；导出文档补充完整测试前提，并将旧机器的 Blender 安装描述明确标记为历史记录。

## 当前结果

- `pytest server/tests scripts/tests -q --tb=short`：**2648 passed, 3 skipped, 4 subtests passed**，用时101.35秒。
- 3项跳过测试为真实 Blender/Assimp 格式与动画转换回归。当前未发现 Blender，未设置 `TF3_MCP_BLENDER`；本轮不能证明真实 OBJ/FBX/glTF/GLB 转换通过。原生文件和贴图导出能力检查可用。
- `scripts/validate_bridge_compile.py`：Lua 5.1–5.5及LuaJIT 2.1，各以0和16个保留局部变量编译，共12项通过；不执行脚本。
- `python -m compileall -q server/src/tf3_mcp`：通过。
- `scripts/check_mod_package.py mod/tf3_mcp_bridge`：通过，12个文件，无报告问题。这是源码普通目录检查，未使用 `--require-receiver`，不代表正式发布接收器或游戏原生校验通过。
- `uv lock --project server --check`：通过。
- 导出CLI帮助及能力查询正常；`nativeReady=true`、`textureReady=true`、`interchangeReady=false`。

原始测试和编译输出保留在 `output/repair_20261103/pytest.txt` 与 `compile.json`。这些本机证据不随源码分发。

## 重跑

```powershell
uv sync --project server --python 3.12 --extra test --extra export-test
$env:PYTHONPATH = 'server/src;scripts'
$env:PYTHONUTF8 = '1'
server/.venv/Scripts/python.exe -m pytest server/tests scripts/tests -q --tb=short
server/.venv/Scripts/python.exe scripts/validate_bridge_compile.py
```

真实转换回归另需配置实际存在的 Blender，见[资源导出](reference/ASSET_EXPORT.md#验证)。历史验证保留在[旧记录](TEST_VALIDATION_20261010.md)，不以旧计数替代本轮结果。
