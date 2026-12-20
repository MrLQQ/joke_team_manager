# 迭代、领取、派修与收尾

使用 Python 3.10+。以下从仓库根目录演示，安装后替换为 Skill 内脚本的绝对路径。只操作与当前项目绑定的私有状态目录。初始化与成员管理见 [建队与通信](adoption.md)。命令最后一个参数是 JSON 对象，省略时为 `{}`，传 `-` 则从标准输入读取。所有示例均为模拟值，不要写入真实台账。

## 只读查询

```sh
python3 joke_team_manager/scripts/team.py --state "$STATE" status '{"iteration":"v1","limit":10}'
python3 joke_team_manager/scripts/team.py --state "$STATE" queue '{"actor":"a"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" show '{"id":"D1"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" history '{"id":"D1","limit":5}'
```

- `status` 的 counts 和 tasks 可按 iteration、role、assignee、kind、status、priority 组合筛选。waiting_seconds 按首次入队计时，包含此前已用的处理时间。候选、迭代、待接手、待唤醒摘要提供项目级线索。取历史候选的完整验收情况用 `quality`。
- `queue` 查本人正在执行的编号、可领取列表、待定责缺陷和待接手事项。空闲指 active 且无执行中任务，standby 已退出本轮排班。`show` 查看任务、创建时原始详情、依赖与交接。以顶层字段为当前状态。
- `history` 按最近事件倒序显示。编号指工单、成员、候选或迭代，缺省返回项目近期事件。按需加载。status、queue 和 history 可用 limit 为 1 至 100 和非负 offset 翻页。first_at 和 updated 为 Unix 纳秒。大整数 token 和这些时间戳须原值传递。
- 查询进度时只报告已核实事实和未决事项，不触发领取或补发。查询不会生成缺失的数据库。

## 开始迭代

以下演练沿用建队示例中的 pm、product、lead、a、b、qa、rel。只有一位开发时，可用 lead 代替 a，省略 backup 和额外开发成员。最前面的只读查询中，show 和 history 要等 D1 创建后再执行。

用户已启动任务后，PM 登记调研目标和暂定验收条件。保留原有确认点。

```sh
python3 joke_team_manager/scripts/team.py --state "$STATE" iteration '{"actor":"pm","id":"v1","goal":"CSV 预览","criteria":"最多 20 行数据"}'
```

先执行 [调研与 PRD 评审示例](prd.md)，等 `prd` 返回 `ready`。定稿的目标和验收条件会同步至迭代。之后开发组长制定技术方案、分配任务，QA 负责人安排测试计划与用例，注明边界、依赖、交付证据和停止条件。

```sh
python3 joke_team_manager/scripts/team.py --state "$STATE" task '{"actor":"lead","id":"D1","iteration":"v1","kind":"dev","scope":"读取本地 CSV","criteria":"表头不计入行数","assignee":"a","backup":"b","priority":1}'
python3 joke_team_manager/scripts/team.py --state "$STATE" task '{"actor":"qa","id":"Q1","iteration":"v1","kind":"qa","scope":"实测预览边界","criteria":"覆盖 19、20、21 行","assignee":"qa","depends":["D1"]}'
```

- 新迭代定稿确认前只开放 product（独立产品调研与需求工作）、research（PM 交叉调研）。确认后开放 dev、qa、release、plan，缺陷单用 bug。计划类单交给 PM、组长或 QA 负责人。组长拆子单，必要时记录额外的 parent、paths、baseline 等上下文，这些字段保存在创建详情。只有已通过的前置任务才解除 depends，取消前置单不会自动放开下游。
- 优先级 P0 紧急风险、P1 交付阻断、P2 常规、P3 可延期。priority 用数字 0 至 3，默认 2。相同优先级按首次入队时间和编号领取。PM 在授权内用 `priority` 调整，字段 actor、id、priority、note。必要时通过 `cancel` 提供 actor、id、note，先确认停止点和所有下游影响。
- 开发任务默认 assignee 是本轮主开发。临时改变处理人用交接，不覆盖模块分工。调整在途任务的主备用 `pair`，传 actor、id、primary 以及可选 backup（省略即取消备份）。已结单的主备历史保留，跨版本修复以目标版本的新任务为准。

## 成员工作循环

启用[动态选型](models.md)后，由派单方在建单时一并提供 `profile`。换人、重新关联 PRD、集成复测或风险变化时按当前工作重评。下一轮由发起人核实队首，传递预检返回的完整 `claim` 字段，接收人带上这些字段领取。分工变化导致选型失效时重新预检。不按过期消息领取别的工单。

Max 或 Ultra 轮次在 `checkpoint`、`finish`、`block`、`retest` 中提供实际 `session`，即使无人等待接续。并行开始前、正式分工变化时和汇总前复核范围，先收回重叠工作再继续。若 `switch.deferred` 为真，保留现场和待领取工单，报告需要复核的条件。禁止直接用高档继续领单或擅自唤醒。

```sh
python3 joke_team_manager/scripts/team.py --state "$STATE" claim '{"actor":"a"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" checkpoint '{"actor":"a","note":"已保存改动，准备开始自测"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" finish '{"actor":"a","id":"D1","evidence":"模拟自测记录 test-01"}'
```

1. 接受工作时 `claim` 原子领取一单。仅 acquired 为 true 时取得新任务。若返回原任务，先核对现场再续做，禁止重复执行同一张单。每项工作按验收点自测，确认是否需要更新 Landing。
2. 在自测前、长耗时操作前等安全节点执行 `checkpoint`，写明进度。如果有更高优先级的 P0 或 P1，会保留原任务排队顺序并切换。以返回的 current 为准。写入或部署途中不可直接切换。
3. `finish` 写证据，`block` 写 note 描述待决定的事项和恢复条件。两者都在同一次事务内尝试领取 next。只推进已启动并获必要授权的工单。若 `finish`、`block`、`retest` 或 `checkpoint` 返回 `switch`，在本会话向等待方交代接续信息并结束，保留队首待领取。其余 next 为空则正常结束，禁止空转。
4. `resume` 使用 actor、id 和 note 记录解除阻塞的依据。高风险或长时间操作在原请求中附 `version` 为最近 show 的工单版本，过期写入将被拒绝。
5. 用 `wakes` 查询待唤醒成员。仅发送方实际得到授权、目标仍需唤醒且没有已有相应回执时，由当前发起会话通过 Codex 发送。发送前重新核对。成功后若仍未接单，执行 `wake-sent`，传 actor、recipient、purpose、原始整数 token 和真实 receipt。sent 非空时先核对，禁止重复发送。若已接单，记录可能已自动清除。
6. 一个任务指定一位发起方。发生超时或中断时，先核实数据库、原消息、代码和外部动作，再恢复。起初尚未完成授权时，沿用已有 PM 通道。数据库不触发消息，全部会话停止后只能在下一次执行活动中恢复。

## 缺陷与复测

任一 QA 查重后在用户许可范围内登记缺陷。环境问题先找 QA 组长。业务预期问产品，实现限制问开发组长。范围变化或争议未决交 PM。来源工单 source 用于追踪历史，target 指修复目标迭代、当前 PRD 的开发单。没有可靠归属就省略 target，不能按标题、最近提交人或模块名猜测。

```sh
python3 joke_team_manager/scripts/team.py --state "$STATE" bug '{"actor":"qa","id":"F1","iteration":"v1","source":"D1","target":"D1","found_in":"C1","scope":"预览少一行","criteria":"20 行","observed":"19 行","steps":"预览 21 行 CSV","priority":1,"severity":"影响验收","fingerprint":"csv-header-count","evidence":"用例记录 01"}'
```

| 场景 | 处理 |
|---|---|
| 主开发在岗且无更高优先级工作 | 直接入主开发队列。若主开发不可用，改查备开发 |
| 备开发可接 | 分派到备开发队列，原任务的主备不受影响 |
| 都忙、归属有争议或无 target | 进入 triage，开发组长亲修或指定开发。无在岗组长交 PM 协调，不能直接跳过定责 |
| 重复缺陷 | 同迭代同 fingerprint 合并在原编号的历史中。多版本分别登记。已关闭的问题在新版本复发时用新指纹，source 关联旧编号 |

组长用 `dispatch` 指定修复人，包含 actor、id、assignee、note。只可处理待定责或未开工的缺陷。组长亲修时 assignee 填自己。开发领取 F1 并完成 `finish` 后缺陷为 fixed，等待集成。遵循 [独立验收](quality.md) 先登记本轮新的候选，组长再执行 integrate。

首测单 Q1 记录初次测试的完成情况。QA 实际完成首轮检查后，先登记用例结论和缺陷，再用 `finish` 提交 Q1 的证据，注明首测发现 F1。这里完成的是检查工作，不表示候选通过。若 next 已返回 F1，则继续执行该复测，跳过重复领取。否则确认复测单已就绪并按队列领取，current 必须为 F1。

```sh
python3 joke_team_manager/scripts/team.py --state "$STATE" integrate '{"actor":"lead","id":"F1","candidate":"C2"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" claim '{"actor":"qa"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" retest '{"actor":"qa","id":"F1","candidate":"C2","result":"pass","evidence":"复测记录 02"}'
```

原 QA 实测后使用 `retest`。失败填 fail，原单回到 triage，组长指定修复人。成功关闭。候选换版时旧回执失效，正在测试先 block，再由集成人对更新后的候选重新 integrate。已签署的测试项和发布记录独立于工单状态，不能用关闭缺陷代替质量验收。

## 交接

- 交出人确认现场安全后执行 `offer`，字段 actor、id、to、note。记录版本、分支、未提交改动、独占资源、证据与下一步。默认 field 为 assignee，转移未完成缺陷的复测责任时用 tester。
- 接手人在 `queue` 的 incoming 核对后，用 `receive` 提供 actor、id 接手。原负责人或 PM 可 `withdraw` 撤回未确认移交。交接中冻结该工单，不允许两人同时执行。
- 缩编先停止派单。任务、复测、主备、设备和证据全部落实到人，才进入待命或退组。
