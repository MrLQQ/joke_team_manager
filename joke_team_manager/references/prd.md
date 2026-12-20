# 从需求调研到同版确认

**产品是日常需求决策人，PM 对项目方向、投入和最终取舍负责。** 用户继续找 PM 讨论项目。产品直接参与开发和测试中的业务判断，负责让团队始终能找到同一个版本的需求依据。

## 1. PM 随讨论分派调研

只讨论或只查询时保持只读。已授权启动调研或迭代后，PM 在与用户沟通时发现新的假设，可随时把其中一个问题交给产品，约定希望拿到的证据、交付物、限制和停止点。PM 自行核实可行性、成本、替代方案和放弃其他工作的代价，再对照产品结论。不要把同一条转述当作两份独立证据。

产品整理用户原始诉求、适用人群、真实场景、已知事实和推测，主动追问缺失的目标、边界和验收方式。需要联系用户时由 PM 集中澄清。资料不足时标出未知项，禁止编造访谈或验证结果。用户仅授权调研时，交付结论后停止。PM 可据此决定是否深入。

以下是离线示例，承接 [建队](adoption.md) 和 [登记迭代 v1](work.md)。在仓库根目录运行，`STATE` 指向同一份临时台账。仅演练时允许模拟多个岗位。实际运行时各会话使用本人的 actor，按真实证据分别执行。所有文档位置和证据都是示意值。

```sh
python3 joke_team_manager/scripts/team.py --state "$STATE" task '{"actor":"pm","id":"P1","iteration":"v1","kind":"product","scope":"调研打开 CSV 时的核对需求","criteria":"区分首屏预览与统计需求，给出依据","assignee":"product"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" task '{"actor":"pm","id":"M1","iteration":"v1","kind":"research","scope":"独立核实预览和精确计数的代价","criteria":"对照读取量与首屏价值","assignee":"pm"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" claim '{"actor":"product"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" claim '{"actor":"pm"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" finish '{"actor":"product","id":"P1","evidence":"模拟需求记录 P1，优先校验列内容，也希望知道总行数"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" finish '{"actor":"pm","id":"M1","evidence":"模拟对照 M1，无索引时精确计数需要读完整文件"}'
```

## 2. 产品起草，四方交换意见

产品使用 [PRD 模板](../assets/PRD.md) 先写真实草稿。沿用项目需求文档目录，无约定时使用 `docs/requirements/<迭代>/<版本>.md`。每个版本单独保留，或引用可回看的固定提交。先核对所有评审人都能读取同一份内容。台账记录版本、文档位置及证据摘要，脚本不会代写或验证文档正文。

在已有通信授权内，让四方看到相同的 PRD、争议条目和最新答复。每次回复附迭代、版本、具体条目、证据、建议和需要谁回答的问题。允许彼此追问、多轮讨论。只允许 PM 转达的存量团队，由 PM 原样转达关键意见并收齐回应。遵循[通信权限](adoption.md)，禁止代替其他人表态。将问题和分歧交给具体负责人，不要求用户搬运消息。

| 参与者 | 必须回答的问题 |
|---|---|
| 开发组长 | 如何落地，有哪些技术选择，难度、工期、依赖和维护成本如何？哪些需求应当挑战，有无更省的替代方案？ |
| QA 负责人 | 哪个测试场景可能出现多种解释？向产品追问期望行为，向开发组长追问实际支持边界，指出实现与验收间的差异。单人由 QA 参加，多人由 QA 组长汇总 |
| 产品 | 收齐研发和 QA 最新反馈后逐项回应。对照需求完整性与用户价值，决定哪些规则需要坚持，哪些建议接纳、简化或延期，并解释影响 |
| PM | 独立交叉核实的结论和产品判断是否一致？投入是否值得，分歧能否在本轮解决？重要冲突及时介入，给出决策或需要用户选择的选项 |

```sh
python3 joke_team_manager/scripts/team.py --state "$STATE" prd-submit '{"actor":"product","iteration":"v1","revision":"DRAFT-1","document":"docs/requirements/v1/DRAFT-1.md","findings":"P1 建议首屏显示 20 行并展示总数"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" prd-review '{"actor":"lead","iteration":"v1","revision":"DRAFT-1","feedback":"R-01 流式预览可以提前停止，大文件精确计数需扫描全文件，建议拆出总数"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" prd-review '{"actor":"qa","iteration":"v1","revision":"DRAFT-1","feedback":"AC-01 表头是否占一行？带表头与 21 条数据时应展示几条？"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" prd-review '{"actor":"product","iteration":"v1","revision":"DRAFT-1","feedback":"坚持核对前 20 条完整记录，表头另列，建议暂缓总数以保证首屏响应"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" prd-review '{"actor":"pm","iteration":"v1","revision":"DRAFT-1","comparison":"M1 对照 P1，精确计数需全量读取，首屏核对只需局部读取","feedback":"本轮优先快速核对，接受产品建议"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" prd '{"iteration":"v1"}'
```

评审意见和定稿确认分别留存。开发或 QA 修改意见后，产品必须重新回应。PM 当轮决策前重新查阅最新四方意见。用 `history '{"id":"v1"}'` 按迭代回看各轮原始记录。

换岗前先核对待处理的 PRD。等待用户答复期间保留当轮 PM，等待答复或已批准待回写时保留产品作者。其他评审人换岗后，由接任负责人在相应环节重新提交意见或确认。定稿确认期间若需更换产品作者，接任产品应以新草稿重新提审。

## 3. PM 或用户裁决，产品回写

PM 依据用户授权记录结果。涉及超出授权的选择，或 PM 也无法判断的重大事项，先以 `ask_user` 进入 `await_user`，主动告诉用户可选方案、成本、风险与推荐理由。等待期间不覆盖草案，不能用超时或其他成员同意替代用户答复。收到真实答复后再由 PM 调用同一 `prd-decide`，补充 `user_evidence` 记录答复索引和决定。

- `rework` 退回产品修订。用新版本号重新提审。
- `defer` 暂缓投入。恢复时重新提审。
- `approve` 据最终取舍定稿。此时仍不可拆单。

产品把决定落实到目标、非目标、各条需求和可验收行为中，保存独立版本，再登记 `prd-final`。这里的 `revision` 指所评草稿，`final` 指新定稿。

```sh
python3 joke_team_manager/scripts/team.py --state "$STATE" prd-decide '{"actor":"pm","iteration":"v1","revision":"DRAFT-1","outcome":"approve","reason":"首屏核对价值明确，暂缓总数统计，表头不占预览额度"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" prd-final '{"actor":"product","iteration":"v1","revision":"DRAFT-1","final":"PRD-1","document":"docs/requirements/v1/PRD-1.md","changes":"移除总数，明确表头和条数边界","goal":"快速核对 CSV 首屏","criteria":"表头另列，预览前 20 条完整数据，不足则全部显示，不统计总数"}'
```

## 4. 产品、研发、QA 分别确认

三方打开定稿，逐条核对决定、实现边界和验收例子。用自己的话写明确认的行为。任一方有异议时提交 `agree: false` 与具体问题，流程回到 `rework`。未回复不能算同意。定稿前的赞同不会自动转成确认。只有 `ready` 才返回[工单流程](work.md)制定技术方案、拆解开发工作、编写正式测试计划。

```sh
python3 joke_team_manager/scripts/team.py --state "$STATE" prd-confirm '{"actor":"product","iteration":"v1","revision":"PRD-1","note":"核对列内容是目标，总数明确延期"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" prd-confirm '{"actor":"lead","iteration":"v1","revision":"PRD-1","note":"支持按完整数据记录计数，排除表头，无需全文件统计"}'
python3 joke_team_manager/scripts/team.py --state "$STATE" prd-confirm '{"actor":"qa","iteration":"v1","revision":"PRD-1","note":"19、20、21 条分别展示 19、20、20 条，另列表头，无总数"}'
```

## 5. 开发、测试和验收期间

- **已有规则的解释**。产品跟进技术方案和用例，直接回答开发、QA 的业务疑问，引用定稿条目并向受影响者同步。用 `prd-clarify` 登记，不更改验收标准或清空确认。后续读取 PRD 时一起检查 `clarifications`。
- **实际行为违背定稿**。QA 保留失败证据，按工单主备直接派修。修复后回归。不得事后重写标准使失败通过。
- **新增范围、改变行为或验收条件**。先核对价值和受影响工单，由 PM 确定是否启动变更。仅探讨未来优化时不要冻结在途迭代。正式修订时产品以新版本号调用 `prd-submit`，附 `previous` 指向当前草案或定稿。当前迭代进入新一轮评审，旧确认不沿用。其他迭代照常推进。
- **核验**。QA 独立签署后，产品对照候选绑定的版本及验收项走查，再由 PM 最终验收。见[质量与发布](quality.md)。

```sh
python3 joke_team_manager/scripts/team.py --state "$STATE" prd-clarify '{"actor":"product","iteration":"v1","revision":"PRD-1","section":"AC-01","question":"表头加 20 条记录时是否截断？","answer":"表头单独展示，20 条记录全部显示。"}'
```

### 改版后如何恢复

旧交付工单停止领取，执行人到安全点用 `checkpoint` 或 `block` 记录现场。新定稿确认后，有派单权的负责人逐项核对，撤销无效工作或另开单。仍适用的未结单用 `rebind`，例如 `{"actor":"lead","id":"D1","prd_revision":"PRD-2","criteria":"按新版 AC-01 校验","note":"实现范围未变，已复核新边界"}`。暂停单按需 `resume`，复测中的缺陷等新候选 `integrate`。旧候选只能回查，禁止继承签署或放行结论。

旧库只读不升级。首次成功写入后，存量迭代保留为 `legacy`，可沿用原流程收尾。希望主动切换时先核实在途工作，再由产品提交首份草稿。新迭代一律从调研开始。
