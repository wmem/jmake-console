{% section id="jmake-console:agent:routes" title="维护任务路由" %}

# 串口终端任务路由

本包是人机 raw 终端，不能当 CTP 机器协议 transport。先看配置/字节合同，再看前台进程和恢复；真实 UART/USB/控制线验收与 PTY 软件测试分开记录。

| 任务 | 文档 | 源码 | 准确测试 |
| --- | --- | --- | --- |
| 命令/API、settings/.env、参数、stdio | [会话](../usage/session.md) | `src/index.js` | `tests/test_console.py` 的 test_07、test_08、test_09、test_10、test_16 |
| 字节透传、本地 Ctrl+C、波特率 | [会话](../usage/session.md) | `native/terminal.py` | `tests/test_console.py` 的 test_01、test_07、test_16 |
| foreground PGID、独立 monitor/helper、fd锁 | [恢复](../usage/recovery.md) | `native/terminal.py`、`src/index.js` | `tests/test_console.py` 的 test_02、test_03、test_05、test_11、test_12、test_14 |
| termios、keepConfiguration、DTR/RTS | [恢复](../usage/recovery.md)、[会话](../usage/session.md) | `native/terminal.py` | `tests/test_console.py` 的 test_04、test_06 |
| 发行包安装/惰性帮助 | [README](../../README.md) | `src/index.js` | `tests/test_console.py` 的 test_13、test_15 |

完整 PTY 回归命令为 `python3 -m unittest discover -s tests -v`，各用例拥有自己的 PTY 和控制终端，不打开真实串口。仅文档改动运行 `edoc validate`、`edoc`，不用重跑 PTY 全库或发行。

完整工作区的 Core 当前参考为 `../jmake/docs/reference/core.md`，公开类型源码为 `../jmake/src/core/types.ts`；路径相对本插件仓根；Core与本插件各自生成独立预览。独立包不要求父工程目录存在。

当前文档的检查方式及历史基线说明见[文档检查](../quality/README.md)；旧基线脚本不作为当前通用验证。

{% /section %}
