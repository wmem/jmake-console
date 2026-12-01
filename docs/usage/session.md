{% section id="jmake-console:use:session" title="配置和打开会话" %}

公开描述为 `commands.console`，`configKey='console'`。配置只在显式打开时求值；普通导入、安装、install --list 和帮助不会调用 settings 或打开端口。

## 配置与字节规则

`port` 必填。`baud` 默认公开 `defaultBaud=115200`，接受正整数或严格十进制字符串；空串、空白、小数、符号、指数格式、系统不支持的速率均在打开前拒绝。未知选项、位置参数与字段报错。支持字段为 port、baud、keepConfiguration、可选布尔 dtr/rts、延迟 settings。CLI 使用 `--keep-configuration[=false]`、`--dtr=false/--rts=true`。

会话为 8N1，无软件/硬件流控。默认不发 DTR/RTS set/clear ioctl；显式字段才请求这些操作。驱动 open/close 行为与实际电压需要实机验证。

stdin 必须是前台控制 TTY。串口载荷只写 stdout，没有启动文本、最终换行或结果 JSON；诊断在 stderr，交互 --json 会被拒绝。本地 0x03 结束会话：同次 read 中之前字节先发送，0x03 被消耗，之后字节丢弃。远端 0x03、NUL、0xff、CR/LF 和其它字节保持原样。

## 工程自己的 .env

插件不加载 .env、不搜索父目录、不改变全局环境。工程可以在显式打开时自行取值：

```js
import {readFileSync} from 'node:fs'
import {parseEnv} from 'node:util'
function localSerial(ctx) {
  let local = {}
  try { local = parseEnv(readFileSync(new URL('./.env', import.meta.url), 'utf8')) }
  catch (error) { if (error.code !== 'ENOENT') throw error }
  return {
    port: process.env.BOARD_PORT ?? local.BOARD_PORT,
    baud: process.env.BOARD_BAUD ?? local.BOARD_BAUD
  }
}
export const console = {settings: localSerial}
```

字段优先级为 CLI → 显式工程对象 → settings 结果 → 默认值。undefined 不擦除下层值，显式空字符串会拒绝。上面用户代码选择进程环境优先于本工程 .env；这不是插件隐式行为。settings 可 async，接收公开 Context，打开时只调用一次；权限/解析错误向外传播，不打印凭据或完整环境。

## 普通 API

```js
import {openSession} from 'jmake-console'
const controller = new AbortController()
const result = await openSession({port:'/dev/ttyUSB0', baud:115200}, {
  stdin:process.stdin, stdout:process.stdout, stderr:process.stderr,
  signal:controller.signal
})
```

成功返回 reason、code、sent/received、restoreErrors、port 与实际 baud。本地 Ctrl+C 返回 local-interrupt、code 0；取消以 AbortError reject；其它错误为 ConsoleError，stage 包括 config/settings/preflight/spawn/monitor/session，并带可用恢复细节。远端断线是错误，仍尝试恢复与释放。

stdio 可用真实 fd-backed stream 或非负 fd。options.projectDir 是相对端口路径基准，默认 cwd；overrides 接受相同字段。同步 onReady(info) 在 raw 模式建立后收到 PID/前台信息，抛错会取消并恢复。options.python 选择解释器，默认 python3。resolveSettings(domain,overrides,context) 只返回验证后的合并配置，不打开端口。本包没有隐式 build/install Hook。

{% /section %}
