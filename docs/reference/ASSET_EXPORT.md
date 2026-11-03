# 模型、材质与贴图导出

项目提供离线资源导出接口。它们在本机 MCP 服务中读取明确指定的游戏／模组资源目录或 ZIP，无需连接游戏、启用新道具或改写模组安装件。不会安装资源、恢复已移除内容、上传或改变存档。运行中的 MCP 服务需要重启才能注册新增工具；游戏侧桥接脚本无需更新。

## 支持内容

| 内容 | 输出与行为 |
|---|---|
| 原生完整资源包 | 原样保留 `.mdl`、`.msh`、`.msh.blob`、`.mtl`、动画、引用的贴图、声音及可解析的脚本依赖；逐文件 SHA-256、来源资源路径和缺失清单 |
| OBJ | 每个 LOD 单独输出 OBJ、通用 MTL 及所需图片；保留静态网格、UV、法线、部件名称及材质分组，层级变换烘焙到坐标 |
| FBX | 每个 LOD 单独输出二进制 FBX；包含网格、骨架、蒙皮、命名动作片段、UV、法线及可转换的材质，嵌入适用贴图 |
| glTF / GLB | 每个 LOD 输出 glTF+BIN+贴图或 GLB；包含网格、节点／骨架层级、蒙皮、命名动作片段、UV、法线及 PBR 材质 |
| 单独贴图 | 批量导出原始文件、PNG、TGA；支持来源为 DDS、TGA、PNG、JPEG、BMP，解码范围由 Pillow 支持决定 |
| 全部材质贴图 | 随模型收集 albedo、normal、metal/gloss/AO、颜色／污渍／锈蚀遮罩、发光等被引用的文件；原生材质参数原样保留 |

转换后的通用材质连接基础颜色／透明度、法线、金属度、粗糙度和 AO；可表示的发光贴图也会连接。金属／光泽／AO 转为通用 PBR 语义，粗糙度取 `1 - gloss`。双通道法线为转换材质重建 Z 分量，原图仍原样保留。TF3 特有颜色混合、污渍、锈蚀、时段控制等着色效果不会被烘焙成同等游戏画面。

FBX、glTF、GLB 默认转换模型中存储的关键帧动画和蒙皮，同一事件的多部件轨道合并为一个命名片段；各 LOD 独立导出。原始动画、事件、蒙皮数据及运营参数仍保留在原生包中。OBJ 导出静态初始姿态，不表达动画或节点层级。glTF 使用米和 Y 向上；OBJ 使用米和 Z 向上；FBX 使用文件声明的单位及坐标轴，部分读取器读出厘米，需要按其单位信息换算。

## 动画与骨骼

| 原生数据 | 转换方式 |
|---|---|
| `FILE_REF` / `.ani` | 读取 `times` 与 `transfs`；毫秒换算为秒；保留事件名及片段时长 |
| `KEYFRAME` | 采样内嵌平移、XYZ欧拉角及旋转原点；旋转角度按度解释，保留0→360等整圈动作 |
| `KEYFRAME_MATRIX` | 读取内嵌矩阵关键帧，分解为平移、旋转、缩放轨道 |
| `forward=false` | 反转关键帧播放次序，时间重新从0开始 |
| 单关键帧状态 | 输出持续一帧的常量姿态片段，包含缩放为0的隐藏状态；原始时长0与实际烘焙时长分别记录 |
| 刚性部件动画 | 为节点建立绑定骨架，以权重1绑定对应网格，支持同一事件的多个车门等部件同步播放 |
| `skin` / `skinMaterials` / `jointWeights` | 依骨架子树次序映射关节，读取独立权重索引，创建骨架及最多四关节影响的蒙皮；分裂UV顶点同步保留权重 |

蒙皮编码以本机原生 `rendering/programs/shaders/mat/vs/skinning/util.vs` 为核对依据：整数部分是关节索引，小数部分除以`.999`得到权重，再消除浮点舍入误差归一化。网格使用骨架根节点**父级**的绑定空间，不能把骨架根的变换重复施加到皮肤上。

`include_animations=False` 可只输出初始姿态；`animation_names=["open_all_doors", "close_all_doors"]` 可只转换指定事件，未知名称会报错。动画事件的运行时触发、循环规则、混合权重及速度控制器不会在外部软件中自动恢复。车轮、旋翼、转向、随风变形等仅由程序／着色器计算的动作不属于存储关键帧，本工具不会运行这些游戏脚本或录制游戏运行现场。

`animation_fps` 为采样下限，范围1～120，默认30。为避免 Blender 截断非整帧片段的最后一帧，会按 LOD 自动提高采样率，使片段时长对齐到帧，时长误差不超过1微秒；实际帧率见 `animations.samplingFPSByLOD`，片段烘焙时长见 `conversion.json`。上限3000 FPS、合计两百万个节点采样帧，超限会拒绝导出，可缩小事件／LOD选择。矩阵轨道在采样间隔内用平移／缩放线性插值和四元数球面插值；欧拉关键帧先插值未折返的角度，再转为旋转。

不支持的存储动画类型、无效时间序列、权重越界、奇异绑定矩阵或无法以骨骼TRS表达的剪切会明确报错；可显式关闭动画转换或仅保留原生包，不会静默丢掉轨道后报告成功。

## 工具

| MCP 工具 | 用途 |
|---|---|
| `asset_export_capabilities()` | 查询导出能力和当前 Blender 是否配置 |
| `discover_asset_sources(content_root, namespace="")` | 从指定 content 根目录发现松散资源与 ZIP 挂载；不推断当前游戏加载来源或优先级 |
| `list_asset_resources(sources, kind="model", search="", offset=0, limit=100)` | 列出模型、网格、材质或贴图，返回可直接用于导出的完整资源名；上限500项／页 |
| `export_model_assets(sources, model_resource, output_dir, formats=None, lods=None, blender_executable=None, allow_missing=False, include_animations=True, animation_names=None, animation_fps=30)` | 默认全部 LOD、存储动画，以及 native、obj、fbx、gltf、glb 五类输出；`lods` 使用从0开始的下标 |
| `export_texture_assets(sources, resources, output_dir, formats=None, flip_dds=True)` | 每批1～256张；默认 original、png、tga；无需 Blender |

`sources` 为明确挂载列表，例如：

```json
[
  {"path": "C:/Games/TF3/base/content/vehicle/truck/example.zip", "namespace": "", "prefix": "vehicle/truck"},
  {"path": "C:/Games/TF3/base/content/vehicle/shared.zip", "namespace": "", "prefix": "vehicle"},
  {"path": "C:/MyMods/custom_bus/content", "namespace": "custom_bus", "prefix": ""}
]
```

ZIP 内 `example/example.mdl` 在这个挂载中对应 `::/vehicle/truck/example/example.mdl`。模组目录中的 `vehicle/bus/example.mdl` 对应 `custom_bus::/vehicle/bus/example.mdl`。导出原版完整依赖时，先发现实际 `base/content` 下的全部挂载；只给车型 ZIP 可能遗漏共享材质、声音和脚本。相同资源出现在多个来源时会拒绝读取，须明确删选挂载，不能把本地搜索结果当成实际游戏加载顺序。

## Blender 与命令行

原生包和单独贴图导出只需要项目现有的 Pillow。OBJ、FBX、glTF、GLB 转换需要 [Blender 4.3或更新版本](https://www.blender.org/download/)。可以逐次传 `blender_executable`，也可为 MCP 进程设置 `TF3_MCP_BLENDER` 为实际可执行文件绝对路径，或将 Blender 加入 PATH；不会自动下载或安装它。

Windows 还会检查 `%LOCALAPPDATA%/TF3MCP/tools/blender/blender.exe`。历史开发环境曾在该位置配置经官方 SHA-256 核对的 Blender 4.3.2 便携副本；使用前须重新检查文件是否存在，当前机器需自行配置上述任一路径。导出接口本身不会安装软件。

命令行入口为 `tf3-assets`，也可运行 `python -m tf3_mcp.asset_export`。在已配置项目依赖的环境中：

```powershell
# 保存发现结果为 UTF-8 JSON，再按资源名查询。
tf3-assets discover --content-root "C:/Games/TF3/base/content" > sources.json
tf3-assets list --sources sources.json --kind model --search example

# 默认导出五种格式、全部 LOD，目标必须是一个新目录。
tf3-assets model --sources sources.json `
  --resource "::/vehicle/truck/example/example.mdl" `
  --output "D:/Exports/example" --blender "C:/Tools/Blender/blender.exe"

# 可重复 --animation 选择事件；不指定则导出全部存储事件。
tf3-assets model --sources sources.json `
  --resource "::/vehicle/truck/example/example.mdl" `
  --output "D:/Exports/example-doors" `
  --animation open_all_doors --animation close_all_doors --animation-fps 30

# 仅导出静态初始姿态时添加 --no-animations。

# 单独导出贴图；--resource 可重复，--formats 可选 original,png,tga。
tf3-assets textures --sources sources.json `
  --resource "::/vehicle/truck/example/mat/tex/example.dds" `
  --output "D:/Exports/example-textures"
```

原始 DDS 文件逐字节保留。默认将 DDS 解码后的转换图上下翻转，以对齐 TGA／通用 UV 约定；不会同时对 UV 再翻一次。MCP 可传 `flip_dds=False` 获取原始解码像素朝向。Blender 的 glTF 导出器自行处理 glTF 的 UV 约定。

## 输出与失败处理

输出包包括 `native/base/`、`native/mods/<modId>/`、`textures/`、`converted/` 和 `manifest.json`；转换时另保留中间场景、转换器版本与日志。`sourceFiles` 用于核对原始来源与字节一致性；`outputs` 记录模型包内生成文件的校验值；纹理独立导出记录原文件校验值。

依赖发现依据资源中的字面量引用，支持相对路径、命名空间、网格 blob、原生省略的 `.lua` 后缀以及唯一脚本入口的 Lua／Teal 文件。动态拼接路径无法静态穷尽。**资源 Lua 从不执行**：声明式 `data()` 表可转换；需要 `require` 或运行任意代码生成几何的模型，可保留原生文件，但当前不能直接转换。不要将已收集字面量依赖解释为任意生成器的运行时完整依赖保证。

默认缺少任一已识别依赖就失败，`allow_missing=True` 仅允许显式不完整的 native 单独输出，并返回 `complete=False`；不能用于掩盖通用格式的缺失资源。歧义资源、非法网格索引、越界读取及目录穿越同样拒绝。输入只读；输出必须是源目录之外的新目录。全部工作在临时目录完成后一次发布，失败不留下看似成功的目标包。单文件限制128 MiB、依赖总量1 GiB、最多4096个文件；转换器超时10分钟。

## 验证

基础回归沿用项目的 `test` extra；完整转换回归需要 Python 3.12及以上及 Blender：

```powershell
uv sync --project server --python 3.12 --extra test --extra export-test
$env:PYTHONPATH = 'server/src;scripts'
$env:TF3_MCP_BLENDER = 'C:/Tools/Blender/blender.exe'
server/.venv/Scripts/python.exe -m pytest server/tests/test_asset_export.py server/tests/test_asset_animation.py -q
```

基础服务继续支持 Python 3.11；`assimp_py` 只在 Python 3.12及以上安装。未设置 `TF3_MCP_BLENDER` 时，3项真实转换回归会跳过，不能据此报告转换验收通过。

自动化覆盖原生字节及哈希、跨命名空间依赖、独立顶点／UV／权重索引、嵌套与镜像变换、LOD、贴图方向、脚本后缀、路径防护、缺失依赖、失败后的原子性以及离线 MCP 注册。动画另覆盖正反向播放、毫秒单位、非整帧时长、整圈旋转、旋转原点、隐藏状态、混合蒙皮和关闭／筛选动画。使用 Python 3.12及以上、设置 `TF3_MCP_BLENDER` 并安装 `server[export-test]` 后，独立 Assimp 读取器重新打开四种转换格式，并在多个时间点实际计算FBX/glTF/GLB的蒙皮顶点，核对预期位置；glTF另用独立访问器读取器验证。

本次另用本机原版 Urban eTruck 的三个 LOD 验证实际资源导出；证据保留在 `output/asset-export-validation/`。这是离线文件验证，不代表游戏内新资源已安装、加载或运营验收。

动画验证另见 `output/asset-animation-validation/`，实际导出示例在 `exports/animation-export-examples/`；包括车门、人物骨架及内嵌旋转关键帧。游戏侧桥接脚本和安装模组无需为此更新。

格式依据：[TF3模型](https://wiki.transportfever3.com/doku.php?id=modding:general:resourcetypes:mdl)、[网格](https://wiki.transportfever3.com/doku.php?id=modding:general:resourcetypes:msh)、[材质](https://wiki.transportfever3.com/doku.php?id=modding:general:resourcetypes:mtl)、[glTF 2.0](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html)。
