# 独立验收与发布核验

在提测、复测、产品验收或记录发布结果前阅读。以下命令只向本项目的 SQLite 台账写入或查询事实，不会执行 Git 命令、访问远端、部署或修改安装。所有身份、版本、测试结果和授权引用必须由当前 Codex 会话据实核对。数据库只能检查已登记信息的一致性，无法证明用户授权、实测或远端结果真实。

## 1. 提测

产品在开发期间持续解答业务规则问题。开发组长和 QA 负责人发现需求与实现边界不一致时，直接与产品核对，并请产品把结论写回需求文档。新增范围或更改验收标准时，先重新评审和确认，不能只在测试清单里变更预期。

开发组长在集成后登记候选。只有一名开发时可由该开发提交。先把定稿 PRD 的验收条目转成完整的必验清单，用唯一的用例名对应测试计划。记录全部实现人的成员 ID、完整提交 SHA 或唯一构建标识、可访问位置。不能用分支名、最新版本、未提交改动所在目录的 HEAD 代替实际交付物。不同迭代分别维护当前候选。候选编号在本项目内唯一，后续命令始终使用同一编号。

以下示例需在仓库根目录执行，先将 `STATE` 指向已初始化的隔离台账。示例假定迭代 v1 的定稿 PRD-1 已由产品、研发、QA 确认，成员有 lead、qa、product、pm、rel。请勿将示例记录写入真实项目。

```sh
python3 joke_team_manager/scripts/team.py --state "$STATE" candidate '{"actor":"lead","iteration":"v1","candidate":"C1","revision":"build-101","location":"dist/app","authors":["lead"],"cases":["preview"]}'
python3 joke_team_manager/scripts/team.py --state "$STATE" quality '{"candidate":"C1"}'
```

先核对 `quality` 返回的 `prd_revision`、实际构建与必验项。每轮测试只接收该迭代最新登记的候选。新候选不继承旧版证据。原候选可查询，迟到的旧版回执不得用于新版。验收标准或实际构建改变时登记新编号。

## 2. QA 实测与签署

QA 先核对实际运行版本，使用隔离样例测试。组长亲测至少一项高风险必验用例，其他用例可直接采用成员提供的有效证据。执行人记录实际步骤、预期、观察和证据。证据用可核实的报告路径或记录编号，不写凭据或整份日志。提交人、实现人即使后来换岗也不能独立验收该候选。

```sh
python3 joke_team_manager/scripts/team.py --state "$STATE" check '{"actor":"qa","candidate":"C1","case":"preview","method":"tested","result":"pass","environment":"isolated","steps":"打开包含 21 行数据的样例","expected":"显示前 20 行","actual":"显示 20 行，第 21 行不可见","evidence":"reports/C1/preview.md"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" signoff '{"actor":"qa","candidate":"C1"}'
```

| 项目 | 规则 |
|---|---|
| `method` | `tested` 代表独立实测，省略时默认采用。仅审查代码 `review`、仅有开发自测 `self_test` 或未测 `untested` 只能登记 `blocked`，写出具体障碍 |
| `result` | 实测结果为 `pass`、`fail` 或 `blocked`。任一必验失败则整体失败，否则有缺项或阻塞则整体阻塞，全部必验项有通过证据才通过 |
| `supersedes` | 同一候选补测同一项时，先用 `quality` 查询 `checks` 中该项的数字 `id`，将该值作为 `supersedes` 提交。证据变更后须重新签署和验收 |
| `signoff` | 脚本按证据计算结论。单 QA 可独立签署。多人时须由 QA 组长汇总。未亲测、同轮有未关闭缺陷时不能签署通过 |

实测失败后查重并按目标迭代的主备关系派修，保留原缺陷编号和复测人。修复集成后登记新候选，由原 QA 验证原问题和受影响的回归路径。关闭对应缺陷后再签署。不能在原候选上把失败改写为通过。

## 3. 产品核验需求符合性

QA 签署后，在岗产品负责人对照候选绑定的定稿 PRD 逐条走查，重点核实主流程、异常场景、边界和明确排除的行为。产品用 `product-check` 留下结论和证据。实现人、提交人和参与同一轮独立测试的 QA 不能转岗代签。

```sh
python3 joke_team_manager/scripts/team.py --state "$STATE" product-check '{"actor":"product","candidate":"C1","prd_revision":"PRD-1","decision":"accept","evidence":"PRD-1 预览条目，表头不计数，第 21 行不可见，详见 review/C1-product.md"}'
```

发现偏差时登记 `reject` 并给出条目和证据。实现偏离定稿要求，由 QA 建缺陷跟进并复测。若现有实现符合 PRD 但产品判断需求需要调整，产品给出取舍方案，由 PM 协调决策，重大未决问题交用户。产品回写后按新版本重新确认。QA 签署通过且本轮无未关缺陷，产品才能登记 `accept`。

## 4. PM 最终验收

PM 综合产品走查、QA 证据、项目方向、成本收益与交付风险决定是否接收，使用 `accept` 或 `reject` 并写明依据。PM 可以退回候选。新迭代接收候选要求 QA 已签署通过、产品对同版 PRD 核验通过且本轮无未关闭缺陷。PM 不能兼签产品核验。没有绑定 PRD 的旧候选沿用原有验收记录，不补造产品意见。

```sh
python3 joke_team_manager/scripts/team.py --state "$STATE" accept '{"actor":"pm","candidate":"C1","decision":"accept","evidence":"review/C1.md"}'
```

替换用例证据后重新执行 QA 签署、产品核验和 PM 验收。重新签署 QA 结论后，产品和 PM 都需重新确认。产品重评后，PM 原验收结论失效。如果项目只要求验收，完成后向用户汇报，到此为止。

## 5. 发布逐项核验

发布人独立核对用户明确授权的执行人、仓库、版本、目标及单个动作。操作名可选 `push`、`pr`、`merge`、`tag`、`release`、`deploy`、`install` 或 `rollback`。产品验收不授予任何一种操作权限。

1. 执行前核实目标现状。若已达到目标，保留真实核验证据，跳过重复执行。触发未经授权的后续部署、分支保护冲突、权限不明、版本漂移或超时时立即停下。
2. `release` 只登记一次动作的结果。未获授权、执行不确定或核验异常时记为 `stopped`，写明 `reason` 和证据，先排查实际状态。不得因超时再次触发外部动作。
3. 仅在亲自核验后登记 `verified`。字段 `revision` 为候选版本，`observed` 为实际读回的完整版本，二者须相同。Git 操作用完整提交 SHA，构建产物用可回查的唯一版本。合并或重建产生新标识时，先记录停止原因，再用新的候选复核验收。
4. `authorization` 写已核对的授权来源，不含令牌。每种操作单独确认，禁止将已推送写成已上线。通过 `quality` 回读候选的 `prd_revision`、`checks`、`signoff`、`open_bugs`、`product_check`、`acceptance` 和 `releases`，分别汇报质量、产品符合性、PM 决定与交付状态。

例如，下面的记录表示部署因权限不足停止。第二条记录仅在已有明确的发布包授权，并且已实际核实产物为 build-101 时才适用。

```sh
python3 joke_team_manager/scripts/team.py --state "$STATE" release '{"actor":"rel","candidate":"C1","operation":"deploy","repo":"demo","target":"production","revision":"build-101","result":"stopped","reason":"未获部署授权","evidence":"review/C1.md"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" release '{"actor":"rel","candidate":"C1","operation":"release","repo":"demo","target":"preview","revision":"build-101","observed":"build-101","result":"verified","authorization":"scope/C1-package.md","evidence":"reports/C1/package.md"}'
```
