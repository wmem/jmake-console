# jmake-console

Linux 前台 raw 串口终端，适合人在控制终端里与设备交互。需要 Node.js 24、Python 3.9+；Python 只使用标准库，不依赖 PySerial 或 npm 运行库。本地 Ctrl+C 会结束会话，因此不能把它当作 CTest 机器协议 transport。

## 快速配置

先取得本包 tgz 并安装 Jmake。下面是本工作区可用路径；其它机器改为自己已取得文件的绝对路径。

```sh
export JMAKE_CONSOLE_TGZ="$(realpath ../jmake-core/.cache/clean-release/jmake-console-0.1.0-dev.1.tgz)"
test -f "$JMAKE_CONSOLE_TGZ"
```

在 `jmake.js` 填实际端口。这里只声明配置；导入、安装和帮助不打开串口。

```js
export const install = {
  modules: {'jmake-console': process.env.JMAKE_CONSOLE_TGZ}
}
export const console = {port: '/dev/ttyUSB0', baud: 115200}
export default () => {}
```

## 执行命令

```sh
jmake install
jmake console --help
```

授权连接设备后，在真正的前台控制 TTY 执行 `jmake console`。需要覆盖配置时用 `jmake console --port /dev/ttyACM0 --baud 19200`；保持退出后的串口配置用 `--keep-configuration`。串口字节只送 stdout，诊断送 stderr；交互 `--json` 在打开设备前拒绝。

## API 与限制

普通 API 为 `openSession(config,options)`，等待退出后返回原因、字节计数与恢复错误；`resolveSettings` 可只做配置合并与验证。端口必填，baud 默认 115200，格式为 8N1、无软件/硬件流控；默认不主动设置 DTR/RTS。完整字段、.env 示例、合并顺序、取消和恢复规则见[会话参考](docs/usage/session.md)。

单进程被杀时由独立 monitor 或 helper 恢复终端和合作锁；同时杀死全部恢复参与者、内核故障或断电无法保证用户态恢复。真实 UART/USB 断线与控制线电压仍 **E BLOCKED**，PTY 和模拟 ioctl 不代表实机通过。

## 排障

无控制 TTY、后台进程组、无效波特率或未知参数会在配置/前置检查阶段失败。端口 busy 时先确认是否有使用同一锁协议的会话，不能偷锁；断线后查看恢复错误并确认本地终端可用。默认串口退出会清 HUPCL/CRTSCTS；完整恢复差异见[恢复设计](docs/usage/recovery.md)。

## 测试与文档

维护者按[任务路由](docs/agent/routes.md)定位 Node 参数/monitor/PTY 测试；`npm test` 运行独占 PTY 的 Python 回归，不打开真实串口。既有结果在 `evidence/`，新版文档检查在 `docs/quality/`，离线手册在 `docs/preview/index.html`。版本 0.1.0-dev.1；来源与 MIT 声明见 `LICENSE`。

维护任务从[任务路线](docs/agent/routes.md)进入；仓库约定和使用文档均归入 docs/。
