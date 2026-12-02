"""Controlling-TTY/foreground-PGID tests; both endpoints are owned PTYs."""
import copy
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import tempfile
import termios
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
JMAKE = Path(os.getenv("JMAKE_ROOT", ROOT.parent / "jmake-core"))
CLI = JMAKE / "bin/jmake.mjs"
EVIDENCE = ROOT / "evidence"
SCRATCH = EVIDENCE / "scratch"
SCRATCH.mkdir(parents=True, exist_ok=True)
spec = importlib.util.spec_from_file_location("terminal", ROOT / "native/terminal.py")
terminal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(terminal)


def record(name, **fields):
    with (EVIDENCE / "cases.jsonl").open("a") as file:
        file.write(json.dumps({"case": name, **fields}, ensure_ascii=False) + "\n")


def plain(attrs):
    return attrs[:6] + [[value[0] if isinstance(value, bytes) else value for value in attrs[6]]]


def read_bytes(fd, count, timeout=4):
    data = bytearray()
    deadline = time.monotonic() + timeout
    while len(data) < count and time.monotonic() < deadline:
        if select.select([fd], [], [], max(0, deadline - time.monotonic()))[0]:
            data.extend(os.read(fd, count-len(data)))
    if len(data) != count:
        raise AssertionError(f"read {len(data)}/{count}: {bytes(data)!r}")
    return bytes(data)


def children(pid):
    try:
        return [int(value) for value in Path(f"/proc/{pid}/task/{pid}/children").read_text().split()]
    except FileNotFoundError:
        return []


def inactive(pid):
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().split(") ", 1)[1].split()
        return fields[0] == "Z"
    except (FileNotFoundError, ProcessLookupError):
        return True


class Session:
    def __init__(self, project, args=(), serial=None, env=None, api=None, use_cli_port=True):
        self.local_master, self.local_slave = os.openpty()
        self.owns_serial = serial is None
        self.serial_master, self.serial_slave = serial if serial else os.openpty()
        self.old_local = termios.tcgetattr(self.local_slave)
        self.old_serial = termios.tcgetattr(self.serial_slave)
        self.expected_serial = copy.deepcopy(self.old_serial)
        self.expected_serial[2] &= ~(termios.HUPCL | termios.CRTSCTS)
        self.monitor = self.writer = None
        self.stderr = bytearray()
        command = ["node", str(CLI), "-P", str(project), "console", *(["--port", os.ttyname(self.serial_slave)] if use_cli_port else []), *args] if api is None else ["node", "--input-type=module", "-e", api.replace("PORT", json.dumps(os.ttyname(self.serial_slave)))]
        def controlling():
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)
            os.tcsetpgrp(0, os.getpgrp())
        self.process = subprocess.Popen(command, stdin=self.local_slave, stdout=self.local_slave,
                                        stderr=subprocess.PIPE, preexec_fn=controlling,
                                        env={**os.environ, **(env or {})}, cwd=project)
        self.command = command

    def ready(self):
        deadline = time.monotonic()+5
        while b"Ctrl+C exits\n" not in self.stderr and time.monotonic()<deadline:
            if select.select([self.process.stderr], [], [], .1)[0]:
                block = os.read(self.process.stderr.fileno(), 4096)
                self.stderr.extend(block)
                if not block and self.process.poll() is not None:
                    break
        if b"Ctrl+C exits\n" not in self.stderr:
            raise AssertionError(f"console not ready {self.process.poll()}: {bytes(self.stderr)!r}")
        monitors = children(self.process.pid)
        self.monitor = next(pid for pid in monitors if b"terminal.py" in Path(f"/proc/{pid}/cmdline").read_bytes())
        self.writer = children(self.monitor)[0]
        assert os.getpgid(self.writer) == self.process.pid
        assert os.tcgetpgrp(self.local_master) == self.process.pid
        assert os.getsid(self.monitor) == self.monitor
        assert os.getpgid(self.monitor) != os.getpgid(self.writer)
        record("ready", node=self.process.pid, monitor=self.monitor, writer=self.writer,
               foreground=os.tcgetpgrp(self.local_master), writerPGID=os.getpgid(self.writer),
               monitorSID=os.getsid(self.monitor), localBefore=plain(self.old_local),
               serialBefore=plain(self.old_serial), localRaw=plain(termios.tcgetattr(self.local_slave)),
               serialRaw=plain(termios.tcgetattr(self.serial_slave)), diagnostic=bytes(self.stderr).decode())
        return self

    def wait(self, expected=None):
        code = self.process.wait(timeout=5)
        self.stderr.extend(self.process.stderr.read())
        record("exit", command=self.command, code=code, diagnostic=bytes(self.stderr).decode(errors="replace"))
        if expected is not None:
            assert code == expected, (code, bytes(self.stderr))
        return code

    def restored(self, keep=False, serial_gone=False):
        deadline = time.monotonic()+4
        while termios.tcgetattr(self.local_slave) != self.old_local and time.monotonic()<deadline:
            time.sleep(.01)
        assert termios.tcgetattr(self.local_slave) == self.old_local
        if not serial_gone:
            attrs = termios.tcgetattr(self.serial_slave)
            if keep:
                assert not attrs[3] & (termios.ECHO | termios.ICANON)
                assert attrs[4:6] == [termios.B115200, termios.B115200]
            else:
                assert attrs == self.expected_serial, (plain(attrs), plain(self.expected_serial))
        for pid in (self.monitor, self.writer):
            if pid:
                deadline = time.monotonic()+4
                while not inactive(pid) and time.monotonic()<deadline:
                    time.sleep(.01)
                assert inactive(pid), f"active process remains: {pid}"
                # A zombie under an external init has no fd and cannot write.
                try:
                    if Path(f"/proc/{pid}").exists():
                        assert not list(Path(f"/proc/{pid}/fd").iterdir())
                        record("external-init-zombie", pid=pid, active=False, openFDs=0)
                except (FileNotFoundError, ProcessLookupError):
                    pass
                deadline = time.monotonic()+3
                while Path(f"/proc/{pid}").exists() and time.monotonic()<deadline:
                    time.sleep(.01)
                assert not Path(f"/proc/{pid}").exists(), f"process was not reaped: {pid}"
        record("restored", local=plain(termios.tcgetattr(self.local_slave)), keep=keep, serialGone=serial_gone)

    def stop(self):
        os.write(self.local_master, b"\x03")
        self.wait(0)
        self.restored()

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
        for pid in (self.writer, self.monitor):
            if pid and not inactive(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        for fd in [self.local_master, self.local_slave] + ([self.serial_master, self.serial_slave] if self.owns_serial else []):
            try:
                os.close(fd)
            except OSError:
                pass
        self.process.stderr.close()


class ConsoleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = cls.project_at()

    @staticmethod
    def project_at(console="{}", source=None):
        project = Path(tempfile.mkdtemp(prefix="project 中文 ", dir=SCRATCH))
        (project / "package.json").write_text('{"type":"module"}')
        source = source or 'file:'+str(ROOT)
        (project / "jmake.js").write_text(f"export const install={{modules:{{'jmake-console':{json.dumps(source)}}}}};export const console={console};")
        response = subprocess.run(["node", str(CLI), "-P", str(project), "install", "--json"], capture_output=True)
        record("install", project=str(project), source=source, code=response.returncode, stderr=response.stderr.decode())
        assert response.returncode == 0, response.stderr
        return project

    def session(self, *args, **kwargs):
        session = Session(self.project, *args, **kwargs)
        self.addCleanup(session.close)
        return session

    def test_01_binary_both_directions_ctrl_c_and_foreground_group(self):
        session = self.session().ready()
        local = bytes(n for n in range(256) if n != 3)
        remote = bytes(range(256))
        os.write(session.local_master, local)
        self.assertEqual(read_bytes(session.serial_master, len(local)), local)
        os.write(session.serial_master, remote)
        self.assertEqual(read_bytes(session.local_master, len(remote)), remote)
        os.write(session.local_master, b"before-stop\x00\xff\x03after-stop")
        session.wait(0)
        session.restored()
        self.assertEqual(read_bytes(session.serial_master, len(b"before-stop\x00\xff")), b"before-stop\x00\xff")
        self.assertFalse(select.select([session.serial_master], [], [], .05)[0])
        self.assertFalse(select.select([session.local_master], [], [], .05)[0], "diagnostics polluted payload")

    def test_02_external_signals_restore_and_port_can_reopen(self):
        for sig in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=sig):
                session = self.session().ready()
                session.process.send_signal(sig)
                self.assertNotEqual(session.wait(), 0)
                session.restored()
                again = self.session(serial=(session.serial_master, session.serial_slave)).ready()
                again.stop()

    def test_03_node_monitor_and_writer_sigkill_restore(self):
        for target in ("node", "monitor", "writer"):
            with self.subTest(target=target):
                session = self.session().ready()
                pid = session.process.pid if target == "node" else getattr(session, target)
                os.kill(pid, signal.SIGKILL)
                self.assertNotEqual(session.wait(), 0)
                session.restored()
                again = self.session(serial=(session.serial_master, session.serial_slave)).ready()
                again.stop()

    def test_04_keep_configuration_and_control_lines_are_explicit(self):
        session = self.session(args=["--keep-configuration"]).ready()
        os.write(session.local_master, b"\x03")
        session.wait(0)
        session.restored(keep=True)
        os.write(session.serial_master, b"async\x03\x00\xff\r\n")
        self.assertEqual(read_bytes(session.serial_slave, 10), b"async\x03\x00\xff\r\n")
        self.assertFalse(select.select([session.serial_master], [], [], .05)[0])
        with mock.patch.object(terminal.fcntl, "ioctl") as ioctl:
            terminal.set_lines(123, {})
            ioctl.assert_not_called()
            terminal.set_lines(123, {"dtr": False, "rts": True})
            self.assertEqual(ioctl.call_args_list[0].args[1], termios.TIOCMBIC)
            self.assertEqual(ioctl.call_args_list[1].args[1], termios.TIOCMBIS)

    def test_05_port_lock_rejects_second_session_then_releases(self):
        first = self.session().ready()
        second = self.session(serial=(first.serial_master, first.serial_slave))
        self.assertNotEqual(second.wait(), 0)
        self.assertIn(b"already in use", second.stderr)
        self.assertEqual(termios.tcgetattr(second.local_slave), second.old_local)
        first.stop()
        third = self.session(serial=(first.serial_master, first.serial_slave)).ready()
        third.stop()

    def test_06_serial_disconnect_restores_local_and_releases_resources(self):
        session = self.session().ready()
        os.close(session.serial_master)
        session.serial_master = -1
        self.assertNotEqual(session.wait(), 0)
        session.restored(serial_gone=True)
        again = self.session().ready()
        again.stop()

    def test_07_no_tty_bad_options_and_unsupported_speed_do_not_open_serial(self):
        response = subprocess.run(["node", str(CLI), "-P", str(self.project), "console", "--port", "/missing"], input=b"", capture_output=True)
        self.assertNotEqual(response.returncode, 0)
        self.assertIn(b"interactive TTY", response.stderr)
        bad = self.session(args=["--baud", "12345"])
        self.assertNotEqual(bad.wait(), 0)
        self.assertIn(b"unsupported baud rate", bad.stderr)
        self.assertEqual(termios.tcgetattr(bad.local_slave), bad.old_local)
        self.assertEqual(termios.tcgetattr(bad.serial_slave), bad.old_serial)
        unknown = subprocess.run(["node", str(CLI), "-P", str(self.project), "console", "--unknown"], capture_output=True)
        self.assertNotEqual(unknown.returncode, 0)
        self.assertIn(b"Unknown option", unknown.stderr)
        missing = self.session(use_cli_port=False)
        self.assertNotEqual(missing.wait(), 0)
        self.assertIn(b"port is required", missing.stderr)
        self.assertEqual(termios.tcgetattr(missing.serial_slave), missing.old_serial)
        query = self.session(args=["--json"])
        self.assertNotEqual(query.wait(), 0)
        self.assertIn(b"--json is not supported", query.stderr)
        self.assertEqual(termios.tcgetattr(query.serial_slave), query.old_serial)
        for baud in ("", "0", "1.5", " 115200", "1e5", "-1"):
            item = self.session(args=["--baud="+baud])
            self.assertNotEqual(item.wait(), 0)
            self.assertIn(b"positive decimal", item.stderr)
            self.assertEqual(termios.tcgetattr(item.serial_slave), item.old_serial)

    def test_08_api_exception_recovers_after_snapshot(self):
        api = f"import {{openSession}} from {json.dumps((ROOT/'src/index.js').as_uri())};try{{await openSession({{port:PORT}},{{onReady(){{throw new Error('injected ready callback')}}}})}}catch(e){{console.error(e.message);process.exitCode=1}}"
        session = self.session(api=api)
        self.assertEqual(session.wait(), 1)
        self.assertIn(b"injected ready callback", session.stderr)
        session.restored()

    def test_09_settings_env_precedence_and_help_install_are_lazy(self):
        source = "{settings(){appendFileSync(new URL('settings.called',import.meta.url),'called\\n');const v=parseEnv(readFileSync(new URL('.env',import.meta.url),'utf8'));return {port:process.env.TEST_CONSOLE_PORT??v.PORT,baud:process.env.TEST_CONSOLE_BAUD??v.BAUD}},baud:9600}"
        project = self.project_at()
        config = f"import {{appendFileSync,readFileSync}} from 'node:fs';import {{parseEnv}} from 'node:util';export const install={{modules:{{'jmake-console':{json.dumps('file:'+str(ROOT))}}}}};export const console={source};"
        (project / "jmake.js").write_text(config)
        for args in (["console", "--help"], ["help", "console"], ["install", "--list", "--json"], ["install", "--json"]):
            result = subprocess.run(["node", str(CLI), "-P", str(project), *args], capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((project / "settings.called").exists())
        session = Session(project, args=["--baud", "19200"], env={"TEST_CONSOLE_PORT": "/wrong-env-port", "TEST_CONSOLE_BAUD": "38400"})
        self.addCleanup(session.close)
        (project / ".env").write_text(f"PORT=/wrong-file-port\nBAUD=57600\n")
        session.ready()
        self.assertIn(b"19200 8N1", session.stderr)
        session.stop()
        self.assertEqual((project / "settings.called").read_text().count("called"), 1)

    def test_10_two_projects_env_layers_and_public_default(self):
        settings = "{settings(){const v=parseEnv(readFileSync(new URL('.env',import.meta.url),'utf8'));return {port:process.env.TEST_CONSOLE_PORT??v.PORT,baud:process.env.TEST_CONSOLE_BAUD??v.BAUD}}}"
        for label, static, environment, file_baud, expected in [
            ("project", ",baud:9600", {"TEST_CONSOLE_BAUD": "38400"}, "57600", 9600),
            ("environment", "", {"TEST_CONSOLE_BAUD": "38400"}, "57600", 38400),
            ("env-file", "", {}, "57600", 57600),
            ("default", "", {}, None, 115200),
        ]:
            with self.subTest(layer=label):
                master, slave = os.openpty()
                self.addCleanup(os.close, master)
                self.addCleanup(os.close, slave)
                if label == "project":
                    static += ",port:"+json.dumps(os.ttyname(slave))
                    environment = {**environment, "TEST_CONSOLE_PORT": "/wrong-env-port"}
                elif label == "environment":
                    environment = {**environment, "TEST_CONSOLE_PORT": os.ttyname(slave)}
                domain = settings[:-1]+static+"}"
                project = self.project_at()
                (project / "jmake.js").write_text(f"import {{readFileSync}} from 'node:fs';import {{parseEnv}} from 'node:util';export const install={{modules:{{'jmake-console':{json.dumps('file:'+str(ROOT))}}}}};export const console={domain};")
                file_port = "/wrong-file-port" if label == "environment" else os.ttyname(slave)
                (project / ".env").write_text(f"PORT={file_port}\n"+(f"BAUD={file_baud}\n" if file_baud else ""))
                session = Session(project, serial=(master, slave), env=environment, use_cli_port=False)
                self.addCleanup(session.close)
                session.ready()
                self.assertIn(f"{expected} 8N1".encode(), session.stderr)
                os.write(session.local_master, label.encode())
                self.assertEqual(read_bytes(master, len(label)), label.encode())
                session.stop()

    def test_11_background_process_group_rejected_before_serial_open(self):
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        serial_master, serial_slave = os.openpty()
        self.addCleanup(os.close, serial_master)
        self.addCleanup(os.close, serial_slave)
        old_serial = termios.tcgetattr(serial_slave)
        script = "import os,subprocess,sys; p=subprocess.Popen(sys.argv[1:],preexec_fn=os.setpgrp);sys.exit(p.wait())"
        def controlling():
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)
            os.tcsetpgrp(0, os.getpgrp())
        result = subprocess.run(["python3", "-c", script, "node", str(CLI), "-P", str(self.project), "console", "--port", os.ttyname(serial_slave)], stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.PIPE, preexec_fn=controlling, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"foreground process group", result.stderr)
        self.assertEqual(termios.tcgetattr(serial_slave), old_serial)
        record("background-rejected", code=result.returncode, diagnostic=result.stderr.decode())

    def test_12_stopped_monitor_abort_escalates_and_recovers(self):
        session = self.session().ready()
        os.kill(session.monitor, signal.SIGSTOP)
        session.process.send_signal(signal.SIGTERM)
        self.assertNotEqual(session.wait(), 0)
        session.restored()

    def test_13_packaged_worker_is_installed_and_runs_foreground(self):
        response = subprocess.run(["npm", "pack", "--json", "--pack-destination", str(SCRATCH)], cwd=ROOT, capture_output=True, check=True)
        info = json.loads(response.stdout)[0]
        files = {item["path"] for item in info["files"]}
        self.assertTrue({"src/index.js", "native/terminal.py", "LICENSE", "README.md"}.issubset(files))
        self.assertFalse(any("__pycache__" in item or item.endswith(".pyc") for item in files))
        (EVIDENCE / "pack.json").write_text(json.dumps(info, indent=2))
        project = Path(tempfile.mkdtemp(prefix="packed 中文 ", dir=SCRATCH))
        (project / "package.json").write_text('{"type":"module"}')
        (project / "jmake.js").write_text(f"export const install={{modules:{{'jmake-console':{json.dumps('file:'+str(SCRATCH/info['filename']))}}}}};")
        installed = subprocess.run(["node", str(CLI), "-P", str(project), "install", "--json"], capture_output=True)
        self.assertEqual(installed.returncode, 0, installed.stderr)
        session = Session(project)
        self.addCleanup(session.close)
        session.ready()
        os.write(session.serial_master, b"packed\x03\x00\xff\r\n")
        self.assertEqual(read_bytes(session.local_master, 11), b"packed\x03\x00\xff\r\n")
        session.stop()
        record("packed", filename=info["filename"], integrity=info["integrity"], files=sorted(files), code=0)

    def test_14_node_retains_lock_through_monitor_death_until_helper_finishes(self):
        first = self.session().ready()
        os.kill(first.process.pid, signal.SIGSTOP)
        try:
            os.kill(first.monitor, signal.SIGKILL)
            deadline = time.monotonic()+3
            while not inactive(first.writer) and time.monotonic()<deadline:
                time.sleep(.01)
            self.assertTrue(inactive(first.writer))
            second = self.session(serial=(first.serial_master, first.serial_slave))
            self.assertNotEqual(second.wait(), 0)
            self.assertIn(b"already in use", second.stderr)
            record("lock-survived-monitor", pausedNode=first.process.pid, deadMonitor=first.monitor, deadWriter=first.writer, competitorRejected=True)
        finally:
            os.kill(first.process.pid, signal.SIGCONT)
        self.assertNotEqual(first.wait(), 0)
        first.restored()
        third = self.session(serial=(first.serial_master, first.serial_slave)).ready()
        third.stop()

    def test_15_fixed_local_git_commit_installs_and_runs(self):
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        project = self.project_at(source="git+"+ROOT.as_uri()+"#"+commit)
        session = Session(project)
        self.addCleanup(session.close)
        session.ready()
        os.write(session.local_master, b"fixed-git\x00\xff\r\n")
        self.assertEqual(read_bytes(session.serial_master, 13), b"fixed-git\x00\xff\r\n")
        session.stop()
        record("fixed-git", commit=commit, code=0)

    def test_16_backend_preflight_never_opens_port_for_bad_speed_or_no_tty(self):
        for is_tty, baud, text in [(True, 12345, "unsupported baud"), (False, 115200, "TTY stdin")]:
            with mock.patch.object(terminal, "parent_death"), mock.patch.object(terminal.signal, "signal"), \
                 mock.patch.object(terminal.os, "isatty", return_value=is_tty), \
                 mock.patch.object(terminal.os, "tcgetpgrp", return_value=10), \
                 mock.patch.object(terminal.os, "getpgrp", return_value=10), \
                 mock.patch.object(terminal, "lock_port") as lock, \
                 mock.patch.object(terminal.os, "open") as opened, \
                 mock.patch.object(terminal, "send") as send:
                self.assertEqual(terminal.monitor({"port": "/must-not-open", "baud": baud}), 1)
                lock.assert_not_called()
                opened.assert_not_called()
                self.assertIn(text, send.call_args.args[1]["error"])


if __name__ == "__main__":
    unittest.main()
