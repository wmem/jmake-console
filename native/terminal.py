"""Linux foreground pump with independent dual-terminal recovery monitor.

Serial configuration and the raw byte loop derive from x-console (MIT).
The snapshot handshake and monitor lifecycle are new Jmake implementation.
"""
import argparse
import base64
import ctypes
import errno
import fcntl
import json
import os
from pathlib import Path
import select
import signal
import stat
import struct
import sys
import termios
import time
import tty


def packed(attributes):
    return attributes[:6] + [[x[0] if isinstance(x, bytes) else x for x in attributes[6]],
                             [isinstance(x, bytes) for x in attributes[6]]]


def unpacked(attributes):
    return attributes[:6] + [[bytes([n]) if b else n for n, b in zip(attributes[6], attributes[7])]]


def parent_death(sig):
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, sig, 0, 0, 0):
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_PDEATHSIG)")


def raw_serial(old, speed):
    attributes = unpacked(packed(old))
    attributes[:6] = [0, 0, termios.CS8 | termios.CLOCAL | termios.CREAD, 0, speed, speed]
    attributes[6][termios.VMIN] = attributes[6][termios.VTIME] = 0
    return attributes


def set_lines(fd, config):
    for key, flag in (("dtr", termios.TIOCM_DTR), ("rts", termios.TIOCM_RTS)):
        if key in config:
            fcntl.ioctl(fd, termios.TIOCMBIS if config[key] else termios.TIOCMBIC,
                        struct.pack("I", flag))


def restore(snapshot, serial_fd=None, configured=True):
    errors = []
    try:
        termios.tcsetattr(0, termios.TCSANOW, unpacked(snapshot["local"]))
    except OSError as error:
        errors.append("local: " + str(error))
    opened = False
    try:
        if serial_fd is None:
            serial_fd = os.open(snapshot["port"], os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
            opened = True
        if snapshot["keepConfiguration"] and configured:
            final = unpacked(snapshot["configured"])
        else:
            final = unpacked(snapshot["serial"])
        final[2] &= ~(termios.HUPCL | getattr(termios, "CRTSCTS", 0))
        termios.tcsetattr(serial_fd, termios.TCSANOW, final)
    except OSError as error:
        errors.append("serial: " + str(error))
    finally:
        if opened and serial_fd is not None:
            os.close(serial_fd)
    return errors


def lock_port(port, inherited=None):
    canonical = os.path.realpath(port)
    info = os.stat(canonical)
    if not stat.S_ISCHR(info.st_mode):
        raise ValueError("port must be a character device")
    directory = Path("/tmp") / ("jmake-console-" + str(os.getuid()))
    directory.mkdir(mode=0o700, exist_ok=True)
    owner = directory.lstat()
    if not stat.S_ISDIR(owner.st_mode) or owner.st_uid != os.getuid() or owner.st_mode & 0o077:
        raise ValueError("unsafe console lock directory")
    key = str(info.st_rdev)
    filename = directory / (key + ".lock")
    descriptor = inherited if inherited is not None else os.open(filename, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    try:
        lock_info = os.fstat(descriptor)
        if not stat.S_ISREG(lock_info.st_mode) or lock_info.st_uid != os.getuid() or lock_info.st_nlink != 1:
            raise ValueError("unsafe console port lock")
        actual = os.stat(filename)
        if actual.st_ino != lock_info.st_ino or actual.st_dev != lock_info.st_dev:
            raise ValueError("inherited console lock does not match device")
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor, canonical, str(filename)


def send(fd, message):
    data = json.dumps(message, separators=(",", ":")).encode() + b"\n"
    while data:
        data = data[os.write(fd, data):]


def pump(config, snapshot, serial_fd, gate, status, lock_fd, monitor_pid):
    stopped = [None]
    configured = False
    reason, code, received, sent = "local-eof", 0, 0, 0
    def stop(number, _frame):
        stopped[0] = number
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop)
    parent_death(signal.SIGTERM)
    if os.getppid() != monitor_pid:
        os._exit(1)
    def write_all(fd, data):
        while data and not stopped[0]:
            if not select.select([], [fd], [], .1)[1]:
                continue
            try:
                count = os.write(fd, data)
                if count <= 0:
                    raise OSError(errno.EIO, "zero-length write")
                data = data[count:]
            except BlockingIOError:
                pass
        return not data
    try:
        if os.read(gate, 1) != b"G":
            return
        set_lines(serial_fd, config)
        termios.tcsetattr(serial_fd, termios.TCSANOW, unpacked(snapshot["configured"]))
        configured = True
        tty.setraw(0, termios.TCSANOW)
        send(status, {"event": "ready", "writerPid": os.getpid(), "writerPgid": os.getpgrp(),
                      "foregroundPgid": os.tcgetpgrp(0)})
        while not stopped[0]:
            readable, _, _ = select.select([0, serial_fd], [], [], .1)
            if serial_fd in readable:
                data = os.read(serial_fd, 4096)
                if not data:
                    reason, code = "serial-disconnected", 1
                    break
                received += len(data)
                if not write_all(1, data):
                    break
            if 0 in readable:
                data = os.read(0, 4096)
                if not data:
                    break
                before, interrupt, _after = data.partition(b"\x03")
                if before:
                    if not write_all(serial_fd, before):
                        break
                    sent += len(before)
                if interrupt:
                    reason = "local-interrupt"
                    break
        if stopped[0]:
            reason, code = "signal", 128 + stopped[0]
    except BaseException as error:
        reason, code = "io-error", 1
        try:
            send(status, {"event": "diagnostic", "stage": "pump", "error": str(error)})
        except OSError:
            pass
    finally:
        errors = restore(snapshot, serial_fd, configured)
        try:
            send(status, {"event": "result", "reason": reason, "code": code,
                          "received": received, "sent": sent, "restoreErrors": errors})
        except OSError:
            pass
        for descriptor in (gate, status, serial_fd, lock_fd):
            try:
                os.close(descriptor)
            except OSError:
                pass


def monitor(config):
    control = 3
    serial_fd = lock_fd = gate_write = status_read = None
    writer = None
    snapshot = None
    configured = False
    stop_requested = [False]
    def stop(_number, _frame):
        stop_requested[0] = True
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop)
    parent = os.getppid()
    parent_death(signal.SIGTERM)
    if os.getppid() != parent:
        return 1
    try:
        if not os.isatty(0):
            raise ValueError("interactive TTY stdin required")
        if os.tcgetpgrp(0) != os.getpgrp():
            raise ValueError("console must own the controlling TTY foreground process group")
        speed = getattr(termios, "B" + str(config["baud"]), None)
        if speed is None:
            raise ValueError("unsupported baud rate " + str(config["baud"]))
        lock_fd, port, lock_path = lock_port(config["port"], inherited=4)
        serial_fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        local, serial = termios.tcgetattr(0), termios.tcgetattr(serial_fd)
        snapshot = {"local": packed(local), "serial": packed(serial),
                    "configured": packed(raw_serial(serial, speed)), "port": port,
                    "lockPath": lock_path, "keepConfiguration": config["keepConfiguration"],
                    "monitorPid": os.getpid(), "parentPid": parent, "foregroundPgid": os.tcgetpgrp(0)}
        gate_read, gate_write = os.pipe()
        status_read, status_write = os.pipe()
        writer = os.fork()
        if writer == 0:
            os.close(control)
            os.close(gate_write)
            os.close(status_read)
            try:
                pump(config, snapshot, serial_fd, gate_read, status_write, lock_fd, snapshot["monitorPid"])
            finally:
                os._exit(0)
        os.close(gate_read)
        os.close(status_write)
        snapshot["writerPid"] = writer
        # Fork first: the pump keeps the original controlling TTY and PGID.
        os.setsid()
        send(control, {"event": "snapshot", "snapshot": snapshot})
        buffer, status_buffer = b"", b""
        result, dead = None, False
        stopping_since = None
        allowed = False
        def consume_status(data):
            nonlocal status_buffer, configured, result
            status_buffer += data
            while b"\n" in status_buffer:
                line, status_buffer = status_buffer.split(b"\n", 1)
                message = json.loads(line)
                if message["event"] == "ready":
                    configured = True
                if message["event"] == "result":
                    result = message
                try:
                    send(control, message)
                except OSError:
                    stop_requested[0] = True
        while not dead:
            if os.getppid() != parent:
                stop_requested[0] = True
            if stop_requested[0]:
                if stopping_since is None:
                    stopping_since = time.monotonic()
                    try:
                        os.kill(writer, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                elif time.monotonic() - stopping_since > 1:
                    try:
                        os.kill(writer, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            readable, _, _ = select.select([control, status_read], [], [], .05)
            if control in readable:
                data = os.read(control, 4096)
                if not data:
                    stop_requested[0] = True
                buffer += data
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    command = json.loads(line)
                    if command.get("allow") and not allowed and not stop_requested[0]:
                        os.write(gate_write, b"G")
                        os.close(gate_write)
                        gate_write = None
                        allowed = True
                    if command.get("stop"):
                        stop_requested[0] = True
            if status_read in readable:
                consume_status(os.read(status_read, 4096))
            found, status = os.waitpid(writer, os.WNOHANG)
            if found:
                dead = True
                # Child can exit between select() and waitpid(). Drain its
                # completed pipe before deciding whether it confirmed success.
                while True:
                    data = os.read(status_read, 4096)
                    if not data:
                        break
                    consume_status(data)
                if result is None:
                    result = {"event": "result", "reason": "writer-died", "code": os.waitstatus_to_exitcode(status) or 1, "restoreErrors": []}
        errors = restore(snapshot, serial_fd, configured)
        result["restoreErrors"] = list(dict.fromkeys(result.get("restoreErrors", []) + errors))
        if result["restoreErrors"]:
            result["code"] = 1
        try:
            send(control, {**result, "event": "closed"})
        except OSError:
            pass
        return 0 if result["code"] == 0 else 1
    except BaseException as error:
        if writer:
            try:
                os.kill(writer, signal.SIGKILL)
                os.waitpid(writer, 0)
            except (OSError, ChildProcessError):
                pass
        if snapshot:
            restore(snapshot, serial_fd, configured)
        try:
            message = "serial port is already in use (cooperative lock)" if isinstance(error, BlockingIOError) else str(error)
            send(control, {"event": "error", "stage": "monitor", "error": message})
        except OSError:
            pass
        return 1
    finally:
        for descriptor in (serial_fd, lock_fd, gate_write, status_read):
            if descriptor is not None:
                try:
                    os.close(descriptor)
                except OSError:
                    pass


def recover(snapshot):
    # The monitor may have died after sending the snapshot but before READY.
    signal.signal(signal.SIGTTOU, signal.SIG_IGN)
    termios.tcsetattr(0, termios.TCSANOW, unpacked(snapshot["local"]))
    try:
        if os.getpgid(snapshot["writerPid"]) == snapshot["foregroundPgid"]:
            os.kill(snapshot["writerPid"], signal.SIGKILL)
    except ProcessLookupError:
        pass
    lock_fd = None
    try:
        # Node retained the same open-file-description; there is no unlock gap
        # when the monitor dies or this replacement helper starts.
        lock_fd, _port, _path = lock_port(snapshot["port"], inherited=4)
        errors = restore(snapshot, configured=snapshot.get("ready", False))
        if errors:
            raise RuntimeError("; ".join(errors))
        return 0
    finally:
        if lock_fd is not None:
            os.close(lock_fd)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["monitor", "recover"])
    parser.add_argument("payload")
    args = parser.parse_args()
    value = json.loads(base64.b64decode(args.payload))
    try:
        sys.exit(monitor(value) if args.mode == "monitor" else recover(value))
    except BaseException as error:
        if isinstance(error, SystemExit):
            raise
        print("jmake-console recovery: " + str(error), file=sys.stderr)
        sys.exit(1)
