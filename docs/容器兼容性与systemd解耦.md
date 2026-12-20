# LSC.0.0.1 — 容器兼容性与 systemd 解耦增补

2026-12-20。适用于第一版实现，与 main 的两份 v0.1 设计共同生效。

- 核心 Python 程序为前台单进程，不调用 systemctl、D-Bus，不依赖 PID 1 类型，也不检测容器类型。直接运行可独立指定配置、数据及状态目录。
- systemd unit 是可选的部署外壳，承担目录管理、启停、失败重启、启动限速、MemoryMax=128M、TasksMax=16。无 CPUQuota、无运行总时限。直接运行时这些外部限制由部署者负责。
- 目标：Linux 宿主机以及运行自身 systemd 的 Incus 非特权系统容器。容器内单元管理的是容器内 LSC，不需要宿主 systemd 介入。普通容器中也可前台运行。
- 默认 unit 以本环境 root 运行，以提高本环境 /proc/PID/fd 的可读性；不等于宿主 root。NoNewPrivileges=yes；不申请额外 capabilities，不默认设置 privileged、nesting、宿主 PID/netns 或扩大容器权限。FD 访问受到实际内核、LSM、UID 映射等约束，失败仅计数，未归属 socket 仍被记录。
- Socket 视野仅当前网络命名空间；进程发现仅当前可见 procfs 且同 netns，cgroup/系统资源按实际可读视野记录。容器内 /proc/stat、meminfo 等不保证均为容器专属指标，cgroup 计数需结合部署解释。
- 安装仅复制文件并在 systemd 可用时 daemon-reload；不启动、不 enable；卸载仅停用自身服务、移除程序和 unit，保留配置及持久存储。非 systemd 前台进程应由操作者先停止。
- 不为容器建设专用守护、兼容分支、权限探测重试或自动提权机制。实际 unit 启停、FD 权限、cgroup 限额、长期开销需在 ct:hysteria2 与 pve:hy2-client 另行验收，此次不部署。
