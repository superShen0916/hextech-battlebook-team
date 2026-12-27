# 运行维护与恢复

安装和本地开发见[开发指南](TEAM-GUIDE.md)，发布及夜间数据分发见[发布指南](TEAM-PUBLISHING.md)。

## 持久数据与构建缓存

唯一运行库、身份配置、展示/采集/统计排除规则、冻结基准和标尺都是持久状态。恢复或更新必须保持相互匹配，不能按缓存删除。

`work/build/snapshot.full.json` 是完整构建输入，网页摘要不可覆盖它。计算缓存可重建，删除会增加构建耗时；现役dist、固定candidate、dist-previous及正式发布目录需要保留。

## 恢复点

发布机保留一个已验证的数据库/配置/源码恢复包和一个网站回滚ZIP。恢复点清单记录文件哈希、SQLite完整性及外键检查结果；数据Release用于开发分发，不代替本机恢复备份。

```powershell
.\Run-Python.cmd scripts/check_state.py
# 正式发布后额外验证线上身份
.\Run-Python.cmd scripts/check_state.py --online
```

开发副本由 `config/workspace.json` 标记collaborator，核对已安装数据和冻结基准，不需要发布机的本地恢复文件，也不声称已验证正式托管。

## 数据恢复

停止所有写入和数据库连接，在维护窗口取得现有锁。先解压至临时位置，核对成员SHA256，运行 `PRAGMA integrity_check` 与 `PRAGMA foreign_key_check`，再替换唯一运行库及匹配配置。不要覆盖打开中的WAL数据库或恢复成第二套现役库。

评分状态的恢复需要匹配的基准、标尺和源码；主动重建或迁移冻结基准先经维护者明确审阅。不得为了修复缺文件而静默重算基准。

## 网站回滚

正式站为 https://hexbook.supershen.cn/ 。先暂停自动发布并确认发布锁空闲。发布机部署时将静态文件写入杭州服务器的非活动目录，核对完整 artifact_sha256 后原子切换 current。线上验收失败时，部署脚本会尝试切回上一目录。

手动回滚前核实 current 指向、另一目录的完整哈希和上次成功回执。由发布维护者在服务器执行接收脚本的 `rollback <目标槽>`，目标只能是已核实的 a 或 b。缺少可信上一版时，用已核验的恢复点和原发布流程重新部署。禁止凭 build_id 判定版本相同。

回滚后核对 HTTPS、manifest、入口资源及代表数据与目标回执一致，用匹配该版本的发布机源码、产物和验收回执执行 `Workflow.cmd online`。记录实际版本，执行 `Run-Python.cmd scripts/check_state.py --online`，确认问题解决后再恢复自动发布。

## 清理规则

清理前核对绝对路径、链接、引用、可重建性及有效恢复点，按明确清单删除。真实结果留在本机诊断记录；删除被拒绝立即停止，不更改保护开关或换工具绕过。运行日志、恢复包及私有本机配置不进入源码仓库或公开数据Release。
