{% section id="jmake-console:use:recovery" title="前台进程与恢复" %}

Node 直接以继承 stdio、detached:false 启动 monitor，不使用 Core detached ctx.exec。monitor 校验控制前台 PGID、系统 baud，取得合作锁并保存本地/串口两份 termios 快照。它先 fork pump，使 pump 留在 Node 的原前台 PGID，再自己创建独立 session；monitor 不读键盘。

## 快照、锁与单进程死亡

只有 Node 已保存快照并回复 ACK 后才允许 raw 模式。Node、monitor、pump 持有同一个 locked open-file-description；锁按串口字符设备身份区分，路径别名和不同工程也互斥。锁目录为经过校验、仅当前用户可用的 `/tmp/jmake-console-UID`；拒绝 symlink 或其它用户持有文件，第二个会话在打开设备前 busy。Node 保留的描述符避免 monitor 死亡和 helper 替换之间出现解锁空隙。

| 条件 | 负责恢复 |
| --- | --- |
| Node 死亡 | monitor 用 PR_SET_PDEATHSIG 与父 PID 检查停止/reap pump，再恢复 |
| pump 死亡 | monitor 恢复 |
| monitor 死亡 | Node 用已保存快照启动独立 helper，同时保留端口锁 |
| 取消且 monitor 无响应 | 先优雅停止，1.5 秒后 kill，再由 helper 恢复 |

已测试路径均释放 fd 并允许重开。单一 finally 不等于 SIGKILL 恢复；同时杀死所有恢复参与者、内核失败或断电无法执行用户态恢复。合作锁只能约束同一锁协议使用者。

## 退出后的配置

本地终端属性完整恢复。默认串口恢复原属性，但清 HUPCL 和 CRTSCTS，遵守本包 Linux 策略。`keepConfiguration:true` 则保留 raw 8N1/速率，同样清 HUPCL/CRTSCTS，避免后续板端异步输出被主机回显。

设备被移除后可能无法再接受 termios 恢复；错误会报告，本地终端和锁/fd 仍处理。真实 UART/USB 驱动断线与 DTR/RTS 电压仍为 E BLOCKED；PTY 和模拟 ioctl 只验证相应软件控制流。

{% /section %}
