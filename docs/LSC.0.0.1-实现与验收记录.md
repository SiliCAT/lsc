# LSC.0.0.1 — 实现与首轮验收记录

2026-12-20，开发分支，不代表实机验收或 Release。

## 代码规模（物理行，含注释与空行）

| 文件/区块 | 行数 |
| --- | ---: |
| linux-socket-collector | 574 |
| 其中 SegmentStore 区段（含区段注释） | 113 |
| config.toml | 16 |
| systemd unit | 23 |
| install.sh | 15 |
| uninstall.sh | 12 |
| tests/test_collector.py | 284 |
| tests/test_storage.py | 134 |

核心在 550–840 行预算内，存储在 80–150 行预算内。防护逻辑分散于正常业务路径（尤其容量/错误处理），不以整段代码重复计入防护预算，不宣称精确的独立防护行数。

## 复杂度审核

- P0：一次启动扫描、非阻塞 flock、仅规则内普通文件、写前字节核算与 FIFO、statvfs 水位、systemd MemoryMax/TasksMax。失败不积压；不处理其他业务文件。
- P1：一次 TOML/边界检查；有界 Netlink 协议解析和超时；失败关闭 FD、下一周期再建；写入/flush 计数不可信直接退出；SIGTERM 正常结束；systemd 承担重启和启停。
- P2：进程与资源失败仅计数、跳过；不完整 dump 不推进已知集合；绝对周期跳过错过的时隙。状态原子 rename，失败只计数。
- 无 Guardian、无即时重试、无周期目录核查、无哈希/读回、无 WAL、无历史解析修复、无动态升降频和内部导出。采集路径没有 systemctl、D-Bus 或容器识别逻辑。
- 数据区逻辑容量依赖独占写入及可信目录。启动缩容遇不可删旧段不能立即降至新上限，但停止新增写入直到可按 FIFO 淘汰。正常配置默认 512 MiB/8 MiB；水位检查不是磁盘配额。

## 执行结果

环境 Python 3.12.16，Linux 6.18.64。未部署到 HY2 实机。

```text
python3 -m unittest discover -s tests -v
Ran 22 tests
OK (skipped=4)
18 passed; 4 skipped
python3 -m py_compile linux-socket-collector tests/*.py: PASS
bash -n install.sh: PASS
bash -n uninstall.sh: PASS
systemd-analyze verify: PASS (temporary unit with ExecStart pointing to workspace)
```

通过：1 MiB / 64 KiB FIFO 连续追加、容量/顺序、重启及缩容、未完成尾行不修复、未知文件/符号链接保护、低余量及超大记录丢弃、锁冲突、模拟删除/写入/flush 失败；实际本地 UDP FD inode 关联、procfs 资源、前台进程 SIGTERM、时隙跳过、非法配置、模拟 Netlink 请求/多段回复、字段解码、dump 中断/截断/序号错误及失败集合保持。

跳过：实际 IPv4、IPv6、dual-stack SOCK_DIAG dump 及动态目标进程真实 Netlink 生命周期闭环；执行环境拒绝 NETLINK_SOCK_DIAG (EPERM)。模拟协议测试不替代真实内核验证。

未验收：真实 Incus 非特权容器与宿主机的 unit 安装、启停及强制终止后恢复，目标 UID/FD 可见范围、cgroup 资源限制是否实际生效，长时间磁盘/CPU/RSS 及压力下动态 socket 发现率；Python 3.11 实际运行；接入 HY2 后的资源开销及影响（完整采集器单核 2% 为初始目标）。不修改 HY2、不修改 sysctl、不开启特权权限。
