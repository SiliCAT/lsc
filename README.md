# Linux Socket Collector (LSC)

**LSC.0.0.1** — Linux UDP Socket 飞行记录仪。Python 3.11+ 标准库，单进程，无 pip、venv、ss 子进程、HTTP 服务或 exporter。只采集，不干预目标业务。

## 部署

Linux 宿主机或 Incus 非特权系统容器内执行：

```bash
sudo bash install.sh
sudoedit /etc/linux-socket-collector/config.toml
sudo systemctl start linux-socket-collector.service
sudo systemctl status linux-socket-collector.service
sudo cat /run/linux-socket-collector/status.json
```

安装不启动、不 enable，不覆盖已有配置；需要开机启动时自行执行
`sudo systemctl enable linux-socket-collector.service`。修改配置后重启。
默认 unit 在本环境以 root 运行以便读取目标 FD，未追加 capabilities 或要求 privileged/nesting。实际权限不足时保留原始 socket 数据并计数。

核心不依赖 systemd。开发或非 systemd 环境可直接运行：

```bash
python3 ./linux-socket-collector --config ./config.toml \
    --state-dir ./state --runtime-dir ./runtime
```

Ctrl+C/SIGTERM 正常退出。直接运行没有 unit 的内存/任务限制，长期运行请使用外部资源约束。数据及运行目录必须由单一可信写入者控制，外部读者不得修改。不同实例必须使用不同目录。

卸载（保留 /etc/linux-socket-collector 和 /var/lib/linux-socket-collector）：

```bash
sudo bash uninstall.sh
```

非 systemd 模式须先手工停止前台进程。

## 采集业务

| 业务 | 默认周期 |
| --- | --- |
| 全量 IPv4/IPv6 UDP Netlink + 已知目标 FD 归属 | 200 ms |
| 目标重新发现、进程及系统资源 | 1000 ms |
| 状态、文件系统水位、flush | 5000 ms |

每轮全量发现当前 netns 内的 UDP socket，即使没有匹配目标。配置的目标以 comm 或 exe_prefix 任一匹配；comm 是 Linux task name，通常最多 15 字节，不是完整命令行。目标标签可重叠。动态关联可能迟至下一次目标发现；短命 socket 可能完全遗漏。共享 FD 允许多个 owner。进程身份为 PID/starttime；socket 身份为 boot_id/netns/cookie/inode。消失事件是观察结果，不是精确关闭时间。失败 dump 不更新有效集合。

每条 JSONL 含 type/schema/monotonic_ns/realtime_ns/boot_id/netns。
- collector: start/stop、版本、PID、时钟 tick、页大小。
- socket: sockets 数组；family (2/10)、local/port、peer/peer_port、ifindex、uid、inode、cookie 两个 u32、recv_q/send_q、skmem、owners。
- process: processes 数组；utime/stime/starttime（kernel ticks）、status（原始单位）、fd_count、cgroup。
- system: 原始 procfs 与可见 cgroup v2 数据，保留文本及单位；不计算速率。
- event: socket_discovered/socket_associated/socket_disappeared，附观察到的 socket 快照。

skmem: r/rb 接收内存/额度、t/tb 发送内存/额度、f forward allocated、w 排队发送内存、o option memory、bl backlog、d socket drops。内存额度不是已分配内存。缺失字段不填零。跨机器不能直接比较 monotonic_ns。

## 最小存储

默认 512 MiB 总逻辑容量、8 MiB 分段，文件系统最低余量 256 MiB。编号 JSONL 仅按 FIFO 淘汰最旧关闭段；没有时间保留承诺。状态独立放 /run/linux-socket-collector/status.json，内含采样、错误、丢弃、淘汰、CPU、运行时长及容量计数。状态是运行期累计值，重启归零。外部消费者只读；末尾不完整的行可忽略。

低余量暂停写入，下一水位检查恢复。无无限待写队列，不清理其他业务、不做历史修复、压缩、归档或逐条 fsync。写入/flush 出错导致计数不可信时退出，由 systemd 按正常启动流程恢复一次段计数并从新段开始写。逻辑字节不是物理配额；快照及打开的已删除文件不计入限额。配置缩容遇到无法删除旧段时禁止新增写入，直到正常周期可淘汰。

## 自测

```bash
python3 -m unittest discover -s tests -v
bash -n install.sh
bash -n uninstall.sh
```

测试仅使用临时目录、本地 UDP socket、模拟存储错误，不动宿主 sysctl 或业务配置。受限环境缺少 IPv6/Netlink 时测试会明确 skip。完整 systemd 启停、非特权 Incus 环境权限与长期 CPU/RSS 验收留待实机。

设计：
- [业务需求与架构设计 v0.1](docs/业务需求与架构设计_v0.1.md)
- [防护逻辑限制与复杂度约束](docs/防护逻辑限制与复杂度约束.md)
- [容器兼容性与 systemd 解耦](docs/容器兼容性与systemd解耦.md)
