{% section id="jmake-console:use:session" title="配置和打开会话" %}

公开描述为 `commands.console`，`configKey='console'`。配置只在显式打开时求值；普通导入、安装、install --list 和帮助不会调用 settings 或打开端口。

## 配置与字节规则

配置与 CLI 选项如下；`defaultBaud` 的公开值为 115200。

| 字段 | CLI | 类型和默认值 |
| --- | --- | --- |
| `port` | `--port` | 必须最终取得的非空字符串，可由环境配置提供 |
| `baud` | `--baud` | 正整数或严格十进制字符串，默认 115200 |
| `keepConfiguration` | `--keep-configuration[=false]` | 布尔，默认 false；退出后保留 raw 配置和速率 |
| `dtr`、`rts` | `--dtr=false`、`--rts=true` | 可选布尔，省略时不主动设置控制线 |
| `settings(ctx)` | 无 | 可选异步/同步函数，返回同类配置字段 |

空串、空白、小数、符号或指数形式的波特率，以及系统不支持的速率，均在打开前拒绝。未知选项、位置参数与字段报错。

会话为 8N1，无软件/硬件流控。默认不发 DTR/RTS set/clear ioctl；显式字段才请求这些操作。驱动 open/close 行为与实际电压需要实机验证。

stdin 必须是前台控制 TTY。串口载荷只写 stdout，没有启动文本、最终换行或结果 JSON；诊断在 stderr，交互 --json 会被拒绝。本地 0x03 结束会话：同次 read 中之前字节先发送，0x03 被消耗，之后字节丢弃。远端 0x03、NUL、0xff、CR/LF 和其它字节保持原样。

## 工程自己的 .env

在工程根目录创建 `.env`。使用 `jmake -P <目录> console` 时，插件读取所选工程的文件。

```dotenv
JMAKE_CONSOLE_PORT=/dev/ttyUSB0
JMAKE_CONSOLE_BAUD=115200
```

每个字段按以下顺序取值：命令行参数、工程 `console` 的显式字段、可选的 `settings()` 返回值、同名进程环境变量、工程 `.env`。波特率缺省为 115200，串口必须提供。显式空字符串会触发配置错误。

安装和帮助命令不会读取 `.env`。插件使用 Node 的 `parseEnv` 解析文件，只取上述两个字段，不搜索父目录或修改进程环境。文件缺失时使用其余配置；读取失败会报告文件路径。

## 普通 API

```js
import {openSession} from '@wmem/jmake-console'
const controller = new AbortController()
const result = await openSession({port:'/dev/ttyUSB0', baud:115200}, {
  stdin:process.stdin, stdout:process.stdout, stderr:process.stderr,
  signal:controller.signal
})
```

成功返回 reason、code、sent/received、restoreErrors、port 与实际 baud。本地 Ctrl+C 返回 local-interrupt、code 0；取消以 AbortError reject；其它错误为 ConsoleError，stage 包括 config/settings/preflight/spawn/monitor/session，并带可用恢复细节。远端断线是错误，仍尝试恢复与释放。

stdio 可用真实 fd-backed stream 或非负 fd。options.projectDir 是相对端口路径基准，默认 cwd；overrides 接受相同字段。同步 onReady(info) 在 raw 模式建立后收到 PID/前台信息，抛错会取消并恢复。options.python 选择解释器，默认 python3。resolveSettings(domain,overrides,context) 只返回验证后的合并配置，不打开端口。本包没有隐式 build/install Hook。

`openSession(config = {}, options = {})` 返回 Promise。options 的 stdin/stdout/stderr 默认使用进程标准流，signal 控制取消，context 可传入 Jmake Context；projectDir 优先于 context 中的工程目录。`resolveSettings(domain = {}, overrides = {}, context?, projectDir?)` 返回合并配置的 Promise；其独立调用仅完成配置验证，不代替打开时的 TTY、设备和系统波特率检查。错误对象还可能在 platform、lock、protocol、ready、cancelled 阶段提供信息，处理错误时应检查 stage 和 cause，而非只匹配文案。

{% /section %}
