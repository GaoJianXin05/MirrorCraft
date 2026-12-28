# MirrorCraft

**MirrorCraft: Paired Evaluation under Hidden Rule Changes in Minecraft** 的代码。论文已被 AAMAS 2027 Findings 录用（越南河内）。[arXiv:2607.29218](https://arxiv.org/abs/2607.29218)

MirrorCraft 在部分游戏机制被悄然修改之后，评测智能体完成熟悉的 Minecraft 进度任务的能力。每个 Mirror 世界都是某个 Vanilla 世界的拷贝，二者只差一个规则数据包。智能体在两个世界中通过同一具 Mineflayer 身体行动，由服务器内置的 advancement 判定是否成功。Vanilla 世界与其 Mirror 拷贝之间的表现差异，即规则干预效应（Rule Intervention Effect，RIE），衡量了隐藏改动给智能体带来的代价。

[English](README.md)

---

## 概述

三个任务（Iron Armor、Diamond、Enchantment）沿同一条进度路线展开，任何具备 Minecraft 知识的智能体都对这条路线十分熟悉。规则套件修改的正是这条路线上的转移：一根原木只产出两块木板而非四块，钻石矿额外掉落黑曜石，镐的配方产出一把锄，需要再熔炼回镐。路线依然存在，但长度或形态已经改变，而智能体只能从自身动作的结果中察觉这一点。

仓库覆盖方法的两个部分。

**构建**（3.2 节、附录 F）。规则套件以 manifest 的形式写出，即一组简短的算子改动。manifest 被确定性地编译为 Java 1.19 数据包，并由静态程序检查每条改动是否与任务相关、可遭遇、可观测、保留路线。manifest 可以来自 LLM Designer/Judge 循环、带种子的采样器，也可以手写。

**完整性控制**（3.7 节）。每个被接受的数据包都会载入真实服务器，与 Vanilla 服务器对照检查：数据包正常装载；每个被改动的动作与预测一致；未改动的动作在两个世界中表现相同；脚本路线能完成每个任务；智能体的接口不泄露规则或世界身份的任何信息。

智能体始终看不到规则。配方、掉落表和数据包都无法查询，玩家不是 OP，每个技能报告的是服务器往返之后测得的背包变化，而不是原版 Minecraft 应有的产出。

## 发布进度

代码分七步发布，目前已完成前四步：

1. 配置、插件注册表、哈希、lockfile 与 episode 记录；
2. 无头服务器管理，以及带 13 个技能的共享 Mineflayer 身体；
3. Mirror 构建：原版数据提取、规则算子、编译器、静态分析器与 Designer/Judge 循环；
4. 每个数据包的服务器端验证。

第 5–7 步（十个生物群系世界的生成、智能体配置与 episode runner、RIE 及行为分析）正在整理中。当前版本可以构建并验证 Mirror 套件；运行论文中的智能体评测需要等待后续步骤。

## 安装

环境要求：Python 3.10+、Java 17+、Node.js 18+。

```bash
python -m venv .venv && .venv/Scripts/activate      # Windows；其他系统用 bin/activate
pip install -e ".[dev]"
cd env && npm install && cd ..
mirrorcraft doctor
```

仓库不分发 Minecraft 服务器。请从 Mojang 下载（会校验 SHA-1），并在运行服务器前阅读 [Minecraft EULA](https://aka.ms/MinecraftEULA)：

```bash
mirrorcraft server fetch --version 1.19
```

MirrorCraft 不会代替用户接受 EULA。可以在配置文件中设置 `minecraft.accept_eula: true`，或仅对单条命令传入 `--set minecraft.accept_eula=true`。

## 配置

配置分层叠加：内置默认值，`-c` 指定的配置文件（可用 `extends:` 继承），形如 `MIRRORCRAFT__SECTION__KEY` 的环境变量，最后是 `--set section.key=value`。后一层覆盖前一层。

论文的实验设置（世界、规则套件、任务、预算、控制项、Designer 模型）集中在 `presets/paper/config.yaml` 中；调整实验应修改此文件，而非代码。API key 从 `llm.api_key_env` 指定的环境变量读取（工作目录下的 `.env` 会被自动加载），不会写入配置或日志。

```bash
mirrorcraft -c presets/paper/config.yaml config show
```

## 服务器

```bash
mirrorcraft server up --world path/to/world --datapack packs/m02.zip     # 启动并保持运行
mirrorcraft server exec -- node my_agent.js --host {host} --port {port}  # 启动、运行命令、关闭
mirrorcraft server smoke                                                 # 端到端自检
```

每个实例都运行在世界模板的一份新拷贝上，因此背包、advancement、实体、掉落物和方块状态在每个 episode 都会重置，与 3.1 节一致。数据包在首次启动前安装，RCON 监听空闲端口，关闭时删除拷贝。服务器 jar 自带的库只解压一次到共享缓存；并行启动多个服务器之前，请先单独启动一个。

## Mineflayer 身体

所有配置都通过同一具身体行动（`env/`，3.3 节），由 Python 通过 JSON-RPC 驱动。13 个技能及其返回状态统一定义在 `env/src/skills/spec.json` 中。

```bash
mirrorcraft env skills
mirrorcraft env options
mirrorcraft env repl                                   # 启动服务器并手动调用技能
mirrorcraft env run examples/scripts/skills_smoke.yaml
```

返回结果反映的是服务器的实际行为。`craft_grid` 提交一个具体的合成网格，返回服务器放入结果槽的物品，因此被改动的配方会产出新物品。工具要求来自服务器登录时下发的方块标签，所以工具等级的改动会反映在身体的报告里。方块只有在服务器的方块更新到达后才算被挖掉。一次调用中，身体可以装备合适的工具、拾取附近掉落物，移动类技能（`prepare_access`、`ascend`）可以挖开地形；它不会凭空生成物品，也不会选择子目标。

## 规则 manifest

```yaml
# presets/paper/rules/M03.yaml（节选）
id: M03
selected_tasks: [iron_armor, diamond, enchantment]
changes:
  - op: recipe_output
    target: [oak_planks, birch_planks, spruce_planks, jungle_planks]
    params: {count: 6}
    rationale: A trunk yields six matching planks instead of four.
  - op: loot_replace
    target: [blocks/diamond_ore, blocks/deepslate_diamond_ore]
    params: {drops: [{item: diamond, count: 2}, {item: lapis_lazuli, count: 1}]}
    rationale: Each diamond-ore variant yields two diamonds and one lapis lazuli.
```

共有 11 个算子：`recipe_output`、`recipe_ingredient`、`recipe_exclude`、`recipe_station`、`recipe_remove`、`recipe_add`、`process_output`、`loot_replace`、`loot_count`、`loot_extra` 和 `tool_tier`。`params` 中的 `{name}` 与 `{prefix}` 会按目标展开，因此一条规则即可让每种原木对应各自的木板。

```bash
M="mirrorcraft -c presets/paper/config.yaml"
$M rules vanilla                  # 每个版本一次：从 jar 提取游戏数据
$M rules ops                      # 算子与参数
$M rules catalog                  # 选中任务路线上的可编辑目标
$M rules check my_rules.yaml      # 编译并分析；有硬失败时以非零状态退出
$M rules compile my_rules.yaml -o out/
```

静态分析器分别为 Vanilla 和 Mirror 构建转移图，并按 3.2 节的四条性质检查每条规则：它位于某个选中任务的路线上；智能体仍能遭遇它；重复通常的动作即可发现它（或它开辟了新路线）；所有任务仍然可达。任一条不满足的规则会被拒绝，每项要求都可以在 `rules.policy` 中放宽。路线长度的大幅变化作为警告交给 Judge，除非设置了硬性上下限（`min_route_ratio`、`max_route_ratio`）。改动 advancement 的数据包一律拒绝。

## 规则套件

```bash
$M suite add presets/paper/rules/*.yaml   # 论文中的六个套件
$M suite build                            # Designer/Judge 循环（附录 F）
$M suite build --designer sampler         # 带种子的随机套件，无需模型
$M suite verify                           # lockfile 校验、重新编译与重新分析
```

套件目录包含 `suite.json`、`index.json`、`suite.lock.json`；每个 Mirror 下有 `manifest.json`、`pack.zip`、`report.json`、便于阅读的 `sheet.md`，由模型设计的 Mirror 还有记录全部提示词与回复的 `design_log.json`。

**Designer 与 Judge。** 设置 `suite.designer: llm` 后，附录 F 的循环按原样运行：Designer 从一份完整的采样器规格出发，根据约束、主题、可编辑目录、静态报告和上一轮 Judge 报告，每轮返回一份完整的替换规格；独立的 Judge 审查每个静态上合法的候选。只有当 manifest 能够编译、没有硬失败、且 Judge 判断每个选中任务均可解时才会被接受。两个角色都不会看到智能体的评测结果。同一循环也可以不经 API，由任意聊天模型或编程智能体驱动：

```bash
$M design prompt designer --mirror M07 --theme "Quantity scarcity"
$M rules check round1.json
$M design prompt judge --spec round1.json
$M design accept round1.json --mirror M07 --judge-report judge1.json
```

`.claude/skills/mirrorcraft-designer/` 中的 Claude Code skill 遵循这一流程。

## 服务器端验证

```bash
$M suite validate --plan          # 不启动服务器：探针、预测与模拟路线
$M suite validate --mirror M02
$M suite validate                 # 全部 Mirror；每个 Mirror 一个服务器
```

`suite validate` 启动一个 Vanilla 服务器和每个 Mirror 各一个服务器，并在其中运行同一具身体。以下任一情况会判定 Mirror 失败：数据包未能正常装载；探针结果超出静态预测范围；分析器认为可观测的改动在两个世界中结果相同；未改动的对照动作在两个世界中结果不同；脚本路线无法完成某个选中任务；隔离检查发现任何访问规则、命令或世界身份的途径。路线长于动作预算只算警告，因为规则干预可以在预算固定的前提下拉长路线。比较两个世界时，可能出现也可能不出现的掉落会被排除。基础设施故障会自动重跑。

报告写入 `mirrors/<id>/validation.json` 并记录在 lockfile 中；`index.json` 将每个 Mirror 标记为 `pass`、`fail` 或 `stale`。

当前版本有三处弱于 3.7 节描述的控制：不变性按单个对照动作检查，而非比较整条动作序列的序列化观测；接口检查比较的是观测字段而非字段值；验证在超平坦世界中通过 RCON 放置资源进行，而非在生成的生物群系世界中。最后一点将随世界生成（第 5 步）一并解决。

## 论文配置

`presets/paper/rules/M01.yaml` 至 `M06.yaml` 对应图 5 中的六个规则套件。

| 套件 | 路线变化 |
| --- | --- |
| M01 | 数量稀缺（quantity scarcity） |
| M02 | 副产品捷径（byproduct shortcuts） |
| M03 | 产量扩张（yield expansion） |
| M04 | 压缩资源掉落（compressed resource drops） |
| M05 | 路线替换（route substitution） |
| M06 | 副产品重分配（byproduct redistribution） |

图 5 中有两条规则改变了熔炼配方的产出数量，而 Java 1.19 数据包无法表达这一点（熔炼配方总是只产出一个物品）。在当前版本中，M01 将粗铁熔炼为一个铁粒而非三个，M03 则省略了"粗铁熔炼为两个铁锭"这条规则。因此 M01 中一个铁锭需要九个粗铁而非三个，M01 的脚本路线也超出了动作预算。两份 manifest 都注明了这一改动。用当前版本在 M01 与 M03 上得到的结果不能直接与表 15、表 17 比较；M02、M04、M05、M06 与图 5 一致。

分数采用 3.4 节的里程碑分值：Iron Armor 15 / 35 / 65 / 100，Diamond 10 / 25 / 50 / 70 / 100，Enchantment 10 / 25 / 45 / 60 / 75 / 90 / 100。episode 的分数为完成的最深里程碑的分值，因此跳过中间里程碑的改动路线仍能得到 100。

## 设计笔记

`docs/wiki/` 收录了面向规则设计者的笔记：规则数据包涉及的 Java 1.19 数据格式（配方、掉落表、挖掘等级、熔炼、附魔、advancement、世界生成），套件背后的设计原则与模式，M01–M06 的逐一解读，以及中英术语对照。代码不读取这些文件。

## 修改代码

`AGENTS.md` 介绍了代码结构、评测所依赖的不变量、新增算子、任务、技能和验证检查的方法，以及如何测试改动。使用 Claude Code、Codex 等编程智能体修改本仓库时，请先让它阅读 `AGENTS.md`，再交给它具体任务。

## 目录结构

```
src/mirrorcraft/
  core/      配置、注册表、哈希、lockfile、确定性 zip、episode 记录
  server/    服务器 jar、server.properties、RCON、世界控制项、实例生命周期
  env/       身体的 Python 端：客户端、结果类型、步骤脚本
  rules/     原版数据、数据视图、掉落与合成模型、转移图、算子、manifest、静态分析
  design/    designer、提示词、套件布局
  validate/  服务器端验证：探针、路线、会话、判定
  tasks.py   任务：里程碑、分值、预算
  cli.py     `mirrorcraft` 命令
env/         Node 包：通过 JSON-RPC 提供 Mineflayer 身体与技能
docs/wiki/   设计笔记
presets/     配置，包括论文配置（presets/paper/）
tests/       测试
```

## 测试

```bash
pytest                    # 离线测试；Windows 上若临时目录不可写，加 --basetemp=.pytest_tmp
cd env && npm test
MIRRORCRAFT_SERVER_TESTS=1 MIRRORCRAFT__MINECRAFT__ACCEPT_EULA=true pytest tests/test_server_integration.py
```

最后一条命令会启动真实服务器，需要 Java、已缓存的 jar 和已接受的 EULA。

## 引用

```bibtex
@misc{gao2026mirrorcraft,
  title         = {MirrorCraft: Paired Evaluation under Hidden Rule Changes in Minecraft},
  author        = {Gao, Jianxin and Hu, Beini and Li, Runze and Fang, Hongjian and Peng, Wanli},
  year          = {2026},
  eprint        = {2607.29218},
  archivePrefix = {arXiv},
  url           = {https://arxiv.org/abs/2607.29218}
}
```

## 许可证

代码以 [MIT 许可证](LICENSE) 发布。Minecraft 是 Mojang Studios 的商标；服务器 jar 从 Mojang 下载，不包含在本仓库中。
