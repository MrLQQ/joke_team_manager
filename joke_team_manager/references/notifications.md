# Codex 本机会话的普通完成提醒

仅用于 macOS 或 Linux 上的本地 Codex。依赖标准库 Python 3.10 及以上和可审核的命令 Hook。建队、操作工单、更新成员或查询状态本身都不会安装 Hook。用户要求隔离、只读或保留当前配置时，跳过真实配置同步。不要写入信任记录、全局通知设置或 `config.toml`。

## 先在临时目录演练

以下命令从仓库根运行。只用虚构的两名成员和临时目录，不需要真实会话、网络、用户 Hook 或已安装的 Skill。

```sh
demo_dir="$(mktemp -d)"
tool="joke_team_manager/scripts/notifications.py"
cat > "$demo_dir/roster.json" <<'JSON'
{
  "project": "demo",
  "members": [
    {"id":"pm","host":"local","thread":"00000000-0000-0000-0000-000000000001","role":"pm","status":"active"},
    {"id":"qa","host":"local","thread":"00000000-0000-0000-0000-000000000002","role":"qa","status":"active"}
  ]
}
JSON
python3 "$tool" --config-dir "$demo_dir" plan --roster "$demo_dir/roster.json" --project-root "$demo_dir"
python3 "$tool" --config-dir "$demo_dir" apply --roster "$demo_dir/roster.json" --project-root "$demo_dir"
python3 "$tool" --config-dir "$demo_dir" status
```

预期第一次计划有一名静音成员，列出 `hooks.json` 与 `joke_team_manager.notifications.json`。首次写入返回本次 `backup` 的绝对路径，原样重跑后 `changes` 为空。临时目录中的配置没有连接到 Codex。回退示例只适用于本次演练产生一份备份的临时目录。

```sh
python3 "$tool" --config-dir "$demo_dir" restore --backup "$demo_dir"/jtm-*.bak.json
```

## 正式接入与日常同步

1. **核对授权与路径。** 只在用户明确要求启用团队静音并允许相应目录写入后考虑实际部署。明确指定现有配置目录，脚本不猜测用户主目录。确认当前 Codex 使用该目录下的 `hooks.json`，检查是否有其他配置层冲突。固定 Python 和已审核脚本的安装位置，Hook 将引用两者的绝对路径。不得从临时目录或不可信的项目副本安装长期规则。
2. **导出完整名册并预览。** 为每个本机项目提供唯一的项目标识。以下变量分别表示本项目私有状态目录、核准的配置目录、已核实的工作区绝对路径。多个工作树可重复提供 `--project-root`，传完整集合。省略路径时会沿用已登记路径，首次省略则仅用本机独立会话 ID 过滤。

   ```sh
   python3 joke_team_manager/scripts/team.py --state "$STATE" roster |
     python3 joke_team_manager/scripts/notifications.py --config-dir "$CONFIG_DIR" plan --roster - --project-root "$PROJECT_ROOT"
   ```

3. **检查差异。** `status` 和 `plan` 只读。核对 `add_quiet`、`remove_quiet`、`muted_count` 和 `changes`。报告涉及多个项目时，计数和增减按本机去重。脚本拒绝未知岗位、非本地主机、不合规会话 ID、活跃团队缺 PM、冲突的项目身份、重复规则和异常名单。异常时保留原配置，标记待同步，先排除冲突。
4. **写入与审核。** 确认授权覆盖本次操作后，使用同一份完整名册将 `plan` 改为 `apply`。只管理固定的 `SessionStart` 规则和本机名单。若 `review_hook` 为真，提示用户在 Codex 中审核规则。脚本返回的 `trust` 始终为 `unchecked`。用 Codex 自身的 Hook 管理界面核对启用、信任和加载错误。参见 [OpenAI Hook 审核说明](https://developers.openai.com/codex/hooks/#review-and-trust-hooks)。
5. **同步成员变化。** 若已获准持续维护本项目名单，由 PM 在入组、换岗、待命、退组或轮换 PM 后，再导出最新完整名册并执行同样的预览与同步。日常仅更新名单，无需重复创建 Hook。新成员有正式 ID 后先登记再唤醒。动态名单不保存任务、会话内容、访问凭据或可执行脚本。

## 匹配和例外

- 仅接受 `local` 主机上的规范小写 UUID。普通成员处于 `active`、`draining`、`standby` 时保留静音，`left` 不再计入。某会话在任一有效团队中为 PM 时，优先保留原提醒。所有成员都标为 `left` 的完整快照会移除本团队关系。其他项目仍可使用固定规则。
- Hook 按 `SessionStart` 来源和独立会话的记录文件名判断，已配置项目目录时另核对 `cwd`。不按标题筛选，不以父会话的 `session_id` 代替独立标识。遇到 fork、无记录路径、目标身份不明、名单损坏或目录不符时不产生指令。
- 仅向匹配的普通成员提供完成提醒约定，保留回复和 PM 回执。审批、提问和用户的严格输出要求优先。成员在其他会话的提示词中不要复制静音标记。
- 首条消息可能早于正式 ID 返回。首次说明仅对本轮普通回复提出静音要求，对首声敏感时优先召回已验证的待命会话。已打开的会话可能保留旧上下文。换岗、移出、换 PM 后恢复会话并复查，新 PM 的原提醒应优先恢复。

## 迁移、核验与恢复

- 旧版固定名单只能在确认脚本精确识别旧规则、目标与当前静音成员完全一致时迁移。先运行带 `--migrate-legacy` 的 `plan`，再按迁移授权执行相同选项的 `apply`。确认旧团队后再单独增员。无法识别的规则或其他用户修改须先人工检查，不删除。
- 私有备份包含所改文件的前后内容，不进入版本库。需要撤销时，使用同一配置目录执行 `restore --backup "本次返回的完整备份路径"`，多次修改按时间倒序逐次恢复。目标文件有其他变更时停止，避免覆盖。恢复后重新核验信任状态。
- 在已获准的实机试点中分别检查启动、恢复、新建首轮、转 PM 与退组后的声音、横幅和可见回复。以 PM、无关会话和派生会话作对照，确认审批仍可见。脚本匹配、客户端识别和真实声音是三个不同的验证环节。若客户端版本不支持当前静音约定，标记未生效，恢复原规则。不要改用全局静音。
