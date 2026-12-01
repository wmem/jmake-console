# jmake-console

Linux foreground raw serial console for Node 24 and Python 3.9+. The package uses Python's standard `termios`, `fcntl`, `ctypes` and `select` modules, with no PySerial or npm runtime dependency. Version `0.1.0-dev.1` provides the public `commands.console` descriptor (`configKey: 'console'`) and ordinary `openSession` API.

## Project and command

```js
export const install = {
  modules: {'jmake-console': 'file:./tools/jmake-console'}
}
export const console = {port: '/dev/ttyUSB0', baud: 115200}
```

```sh
jmake install
jmake console
jmake console --port /dev/ttyACM0 --baud 19200
jmake console --keep-configuration
jmake console --help
```

`port` is required. `baud` defaults to exported `defaultBaud = 115200`; it accepts a positive integer or strict decimal string. Empty strings, spaces, fractions, signs, exponential strings and unsupported system rates fail before the serial device is opened. Stdin must be the controlling foreground TTY. Unknown CLI flags, positional arguments and configuration fields are errors. Supported configuration fields are `port`, `baud`, `keepConfiguration`, optional boolean `dtr/rts`, and the lazy `settings` callback. CLI uses `--keep-configuration[=false]` and explicit `--dtr=false/--rts=true` spelling.

The session is 8 data bits, no parity, one stop bit and no software/hardware flow control. The plugin makes no DTR/RTS set/clear ioctl by default. Explicit `dtr/rts` values request those operations. Driver behavior on open/close and actual line voltage require device verification.

Serial payload goes only to stdout, without startup text, final newline or result JSON. Startup and errors go to stderr. Interactive `--json` is rejected before opening the device. Local `0x03` ends the session: earlier bytes in that read are sent, that `0x03` is consumed and later bytes are discarded. Remote `0x03`, NUL, `0xff`, CR/LF and all other bytes are forwarded unchanged. This human console loop must not be used as a CTest machine-protocol transport.

## Ordinary project settings and .env

The plugin does not load .env, search parent directories or modify global environment. Project JavaScript can supply values when a session is explicitly opened:

```js
import {readFileSync} from 'node:fs'
import {parseEnv} from 'node:util'

function localSerial(ctx) {
  let local = {}
  try {
    local = parseEnv(readFileSync(new URL('./.env', import.meta.url), 'utf8'))
  } catch (error) {
    if (error.code !== 'ENOENT') throw error
  }
  return {
    port: process.env.BOARD_PORT ?? local.BOARD_PORT,
    baud: process.env.BOARD_BAUD ?? local.BOARD_BAUD
  }
}
export const console = {settings: localSerial}
```

Field precedence is CLI overrides → explicit project object fields → settings result → public defaults. Undefined fields do not erase lower layers; explicit empty strings are rejected. Inside the callback, the shown project code chooses process environment over that project's .env. The callback may be async and receives the public command Context. It runs once when opening, and is not called by module import, installation, `install --list` or command help. Permission and parse errors in user code propagate; credentials and full environment are never printed by this plugin.

## API

```js
import {openSession, resolveSettings, defaultBaud, ConsoleError} from 'jmake-console'

const result = await openSession({port: '/dev/ttyUSB0', baud: 115200}, {
  stdin: process.stdin,
  stdout: process.stdout,
  stderr: process.stderr,
  signal: abortController.signal
})
```

`openSession(config, options)` waits until exit and resolves with `reason`, `code`, `sent/received` byte counts, `restoreErrors`, `port` and effective `baud`. Normal local Ctrl+C returns reason `local-interrupt` and code zero. Cancellation rejects with `name: 'AbortError'`; other errors are `ConsoleError` with a `stage` such as config/settings/preflight/spawn/monitor/session and available recovery details. Remote disconnect is an error, with local restoration and resource release still attempted.

Runtime stdio accepts real fd-backed streams or nonnegative fd numbers. `options.projectDir` supplies a relative-port path base; default is current cwd. `options.overrides` uses the same supported settings fields. An optional synchronous `onReady(info)` callback receives PID/foreground information after raw mode is established; an exception cancels and restores the session. `options.python` selects a Python executable, default `python3`. `resolveSettings(domain, overrides, context)` returns validated merged settings without opening a port and can be reused by project configuration. There is no implicit build/install Hook.

## Foreground and recovery design

The implementation does not use Core's detached `ctx.exec`. Node directly spawns the monitor with inherited stdio and `detached: false`. The monitor verifies the controlling foreground PGID, validates the system baud, obtains the cooperative lock and captures both terminal attribute snapshots. It forks the pump first, leaving the pump in Node's original foreground PGID, then creates its own separate session. The monitor never reads terminal input.

```mermaid
flowchart LR
  N[Node foreground CLI] <-->|fd3 snapshot then ACK| M[Independent Python monitor]
  N -->|same shared lock fd4| M
  M -->|fork before setsid| P[Pump in original foreground PGID]
  P -->|raw binary stdout| O[User terminal or recorder]
  P <-->|8N1 raw bytes| S[Serial port]
  N -->|monitor death: snapshot and fd4| R[Recovery helper]
```

Raw mode is permitted only after Node has received and saved the snapshot and sent ACK. Node, monitor and pump retain descriptors for the same locked open-file-description. The lock key uses the serial character-device identity, so path aliases and different projects cooperate. Lock files live in a validated user-only `/tmp/jmake-console-UID` directory; no lock can be stolen through a symlink or foreign-owned file. A second session fails as busy before opening the serial device. The Node-held descriptor prevents an unlock gap during monitor failure and helper replacement.

Node death triggers monitor `PR_SET_PDEATHSIG` plus parent-PID checks; the monitor stops/reaps the pump and restores the terminals. Pump death is handled by the monitor. Monitor death is handled by Node's saved snapshot and an independent recovery helper, while Node still holds the port lock. Cancellation first requests graceful shutdown; an unresponsive monitor is killed after 1.5 seconds and the helper restores state. Every tested path releases descriptors and permits reopening. A single process's finally block is not presented as SIGKILL recovery.

Local terminal attributes are restored completely. Default serial exit restores its original attributes except that HUPCL and CRTSCTS are cleared, matching the chosen old Linux policy. Explicit `keepConfiguration: true` retains the configured raw 8N1/speed state with HUPCL/CRTSCTS clear, preventing subsequent asynchronous board output from being echoed back by the host. Removed devices may no longer accept termios restoration; that error is reported, local state is restored and the lock/fds are released.

## Validation and A–E status

Run `npm test`; `JMAKE_ROOT` can select the Jmake checkout (default `../..`). Tests own both PTY pairs and establish a real controlling TTY and foreground PGID. They cover all 256 remote bytes, local Ctrl+C boundaries, full settings/.env/default precedence across projects, lazy installation/help, no-TTY/invalid baud/unknown option preflight, background-group rejection, repeated opens, cooperative port locking, keep-configuration, explicit-only modem ioctls, serial disconnect, callback exception, SIGINT/SIGTERM, individual Node/monitor/pump SIGKILL, stalled-monitor cancellation and the no-unlock-gap recovery scenario. Packed tarball installation executes its actual worker. PID/PGID/SID, snapshots, exit status and package integrity are retained in `evidence/`.

| Class | Status |
| --- | --- |
| A — contract defects | None known in the implemented Linux/PTY cases; independent review remains separate. |
| B — implementation quality | No known blocker after the recorded regression; tests verify processes are reaped and fds released. |
| C — operational boundaries | Locks cooperate with other users of this lock protocol. Simultaneously killing every recovery participant, kernel failure or power loss cannot execute a userspace restore. The human loop consumes local Ctrl+C and is unsuitable for machine protocols. |
| D — unapproved new semantics | None introduced. Linux raw, explicit control lines and the documented restore/keep policy follow the task contract; Core API is unchanged. |
| E — environment/permission | **BLOCKED:** real UART/USB driver disconnect behavior and physical DTR/RTS voltage/open-close effects require an authorized device window. PTY and mocked ioctl results do not stand in for that evidence. |

The serial setup and raw-loop behavior derive from read-only x-console runtime/terminal.py under its preserved MIT license. The monitor, private handshake, shared descriptor locking and Node recovery lifecycle are implemented in this repository. No system installation, device access or remote push is part of the recorded tests.
