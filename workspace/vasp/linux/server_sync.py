#!/usr/bin/env python3
"""
server_sync.py - 通过 JumpServer 堡垒机连接学校服务器,管理理论计算文件

工作流程:
  本机 --SSH--> 堡垒机 (hxjs+密钥) --菜单--> 计算节点 (YOUR_ACCOUNT+密码)

用法:
  pip install paramiko
  cp server_config.example.json server_config.json
  nano server_config.json   # 填 target_password
  chmod 600 server_config.json

  python3 server_sync.py list
  python3 server_sync.py ls -p /home/YOUR_ACCOUNT/job1
  python3 server_sync.py download /home/YOUR_ACCOUNT/job1/OUTCAR
  python3 server_sync.py download /home/YOUR_ACCOUNT/job1/ -l ./results/
  python3 server_sync.py status
  python3 server_sync.py exec "qstat"
  python3 server_sync.py shell    # 进入交互式 JumpServer 会话
"""

import argparse
import base64
import getpass
import gzip
import json
import os
import re
import shlex
import sys
import time
from pathlib import Path

try:
    import paramiko
except ImportError:
    sys.exit("缺少 paramiko,请先运行: pip install paramiko")

# Private connection settings live in the user configuration directory; the
# in-project path stays as a fallback for older checkouts.
USER_CONFIG_FILE = Path.home()/".config"/"vasp-research-agent"/"server_config.json"
LEGACY_CONFIG_FILE = Path(os.path.realpath(__file__)).parent / "server_config.json"
CONFIG_FILE = USER_CONFIG_FILE if USER_CONFIG_FILE.exists() else LEGACY_CONFIG_FILE
ANSI = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07|\x1b[=>]|\r")


def load_config():
    if not CONFIG_FILE.exists():
        sys.exit(
            f"未找到 {USER_CONFIG_FILE}\n"
            f"请先: mkdir -p {USER_CONFIG_FILE.parent} && \\\n"
            f"  cp {Path(os.path.realpath(__file__)).parent}/server_config.example.json {USER_CONFIG_FILE}\n"
            "然后编辑填入 target_password (计算节点 YOUR_ACCOUNT 的密码) 并 chmod 600"
        )
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def strip_ansi(s):
    return ANSI.sub("", s)


class JumpSession:
    def __init__(self, cfg):
        self.cfg = cfg
        self.ssh = None
        self.shell = None
        self.connected = False

    def open(self, max_retries: int = 8, retry_delay: float = 4.0):
        """Open connection to JumpServer with retry-on-failure.

        Retries on DNS failures (gaierror) and connection timeouts.
        Before each retry, performs a quick TCP probe (up to 8s) so
        transient bursts on the bastion don't cause long paramiko
        timeouts. Total budget per attempt is bounded so callers can
        wait without a hanging command.
        """
        import socket
        c = self.cfg
        if c.get("auth_method") == "api_token":
            import urllib.error
            attempts = int(os.environ.get("SERVER_SYNC_MAX_RETRIES", max_retries))
            delay = float(os.environ.get("SERVER_SYNC_RETRY_DELAY", retry_delay))
            for attempt in range(1, attempts + 1):
                try:
                    return self._open_api_token()
                except (socket.gaierror, socket.timeout, OSError, urllib.error.URLError) as exc:
                    # HTTP/auth failures are not transient transport failures.
                    if isinstance(exc, urllib.error.HTTPError):
                        raise
                    reason = getattr(exc, "reason", exc)
                    if not isinstance(reason, OSError):
                        raise
                    self.close()
                    if attempt == attempts:
                        raise ConnectionError(
                            f"连接服务器 {c['host']} 失败（已尝试 {attempt} 次）：{reason}；请检查网络或 DNS 后重试"
                        ) from None
                    print(f"  [连接] 网络/DNS 暂时失败（{attempt}/{attempts}），{delay:g} 秒后自动重试...", file=sys.stderr, flush=True)
                    time.sleep(delay)
            return
        host = c["host"]
        port = int(c.get("port", 2222))
        max_retries = int(os.environ.get("SERVER_SYNC_MAX_RETRIES", max_retries))
        retry_delay = float(os.environ.get("SERVER_SYNC_RETRY_DELAY", retry_delay))
        probe_timeout = float(os.environ.get("SERVER_SYNC_PROBE_TIMEOUT", "8"))
        banner_timeout = float(os.environ.get("SERVER_SYNC_BANNER_TIMEOUT", "15"))
        menu_timeout = float(os.environ.get("SERVER_SYNC_MENU_TIMEOUT", "10"))
        shell_timeout = float(os.environ.get("SERVER_SYNC_SHELL_TIMEOUT", "30"))
        verbose = os.environ.get("SERVER_SYNC_VERBOSE") == "1"
        last_exc = None

        def progress(message):
            if verbose:
                print(f"  [连接] {message}", file=sys.stderr, flush=True)

        def tcp_probe(timeout: float = 8.0) -> tuple[bool, str]:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(timeout)
            try:
                s.connect((host, port))
                s.close()
                return True, ""
            except Exception as e:
                return False, f"{type(e).__name__}: {e}"

        for attempt in range(1, max_retries + 1):
            progress(f"正在连接 {host}:{port}（尝试 {attempt}/{max_retries}）")
            ok, why = tcp_probe(timeout=probe_timeout)
            if not ok:
                last_exc = ConnectionError(why)
                print(
                    f"  [连接] TCP 探测失败 (尝试 {attempt}/{max_retries}): {why}",
                    file=sys.stderr,
                )
                if attempt < max_retries:
                    delay = retry_delay * attempt
                    print(
                        f"  [连接] {delay:.1f} 秒后重试...",
                        file=sys.stderr,
                    )
                    time.sleep(delay)
                continue
            progress("TCP 已连接，正在建立 SSH 会话")
            self.ssh = paramiko.SSHClient()
            self.ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            kwargs = dict(
                hostname=host,
                port=port,
                username=c["username"],
                timeout=20,
                look_for_keys=False,
                allow_agent=False,
            )
            if c.get("key_filename") and os.path.exists(c["key_filename"]):
                kwargs["key_filename"] = c["key_filename"]
            elif c.get("bastion_password"):
                kwargs["password"] = c["bastion_password"]
            else:
                sys.exit("配置缺少 key_filename 或 bastion_password")
            try:
                self.ssh.connect(**kwargs)
                last_exc = None
                progress("SSH 已连接，正在进入 JumpServer 菜单")
                break
            except (socket.gaierror, socket.timeout, OSError, ConnectionRefusedError) as e:
                last_exc = e
                print(
                    f"  [连接] SSH 失败 (尝试 {attempt}/{max_retries}): "
                    f"{type(e).__name__}: {e}",
                    file=sys.stderr,
                )
                try:
                    self.ssh.close()
                except Exception:
                    pass
                if attempt < max_retries:
                    delay = retry_delay * attempt
                    print(
                        f"  [连接] {delay:.1f} 秒后重试...",
                        file=sys.stderr,
                    )
                    time.sleep(delay)
        if last_exc is not None:
            raise last_exc
        self.shell = self.ssh.invoke_shell(width=220, height=50)

        banner = self._read_until("Opt>", timeout=banner_timeout)
        if "Opt>" not in strip_ansi(banner):
            sys.exit(f"未识别 JumpServer 菜单:\n{banner}")

        progress("正在选择计算服务器")
        self._send(str(c["asset_id"]))
        self._read_until("ID>", timeout=menu_timeout)

        self._send(str(c["account_id"]))
        buf = self._read_until_regex(r"password:", timeout=menu_timeout)

        pw = c.get("target_password")
        if not pw:
            pw = getpass.getpass("请输入 YOUR_ACCOUNT 密码: ")
        self._send(pw)

        progress("正在登录计算服务器账户")
        self._wait_shell(timeout=shell_timeout)
        self.connected = True
        progress("计算服务器已连接，正在查询任务")


    def _open_api_token(self):
        c = self.cfg
        from jumpserver_api import request
        token = request(c, "/api/v1/authentication/connection-token/", "POST", {
            "asset": c["api_asset_id"],
            "account": c["api_account"],
            "protocol": "ssh",
            "connect_method": "ssh_client",
            "input_secret": c["target_password"],
        })
        self.ssh = paramiko.SSHClient()
        self.ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            self.ssh.connect(
                c["host"], port=int(c.get("port", 2222)),
                username="JMS-" + token["id"], password=token["value"],
                look_for_keys=False, allow_agent=False,
                timeout=20, auth_timeout=20, banner_timeout=20,
            )
            self.shell = self.ssh.invoke_shell(width=220, height=50)
            # Wait for the asset shell before sending commands through KoKo.
            self._read_until_regex(r"[\]\w][#$] ?$", timeout=30)
            self._wait_shell(timeout=30)
            self.connected = True
            return
        except BaseException:
            self.ssh.close()
            raise

    def _send(self, text):
        self.shell.sendall((text + "\n").encode())

    def _read_chunk(self, max_wait=0.5):
        buf = b""
        deadline = time.time() + max_wait
        while time.time() < deadline:
            if self.shell.recv_ready():
                buf += self.shell.recv(65535)
            else:
                time.sleep(0.05)
        return buf

    def _read_until(self, marker, timeout=10):
        deadline = time.time() + timeout
        buf = b""
        marker_b = marker.encode() if isinstance(marker, str) else marker
        while time.time() < deadline:
            chunk = self._read_chunk(0.3)
            buf += chunk
            if marker_b in buf:
                return buf.decode(errors="replace")
        raise TimeoutError(f"等待 '{marker}' 超时\n已收到:\n{strip_ansi(buf.decode(errors='replace'))}")

    def _read_until_regex(self, pattern, timeout=10):
        deadline = time.time() + timeout
        buf = b""
        while time.time() < deadline:
            chunk = self._read_chunk(0.3)
            buf += chunk
            decoded = buf.decode(errors="replace")
            if re.search(pattern, decoded):
                return decoded
        raise TimeoutError(f"等待正则 '{pattern}' 超时")

    def _wait_shell(self, timeout=30):
        marker = f"__JPSYNC_{int(time.time() * 1000)}__"
        self._send(f"echo {marker}")
        deadline = time.time() + timeout
        while time.time() < deadline:
            chunk = self._read_chunk(0.3)
            decoded = chunk.decode(errors="replace")
            if marker in decoded:
                drain_until = time.time() + 1.0
                while time.time() < drain_until:
                    c = self._read_chunk(0.2)
                    if not c:
                        break
                return
        raise TimeoutError(f"未检测到 shell 提示符,内容:\n{strip_ansi(buf.decode(errors='replace'))}")

    def run(self, cmd, timeout=120):
        b = f"__B{int(time.time() * 1000) % 100000000}__"
        e = f"__X{int(time.time() * 1000) % 100000000}__"
        self._send(f"printf '\\n{b}\\n'; {cmd}; printf '{e}\\n'")
        deadline = time.time() + timeout
        buf = b""
        end_marker = e.encode()
        while time.time() < deadline:
            chunk = self._read_chunk(0.5)
            buf += chunk
            norm = buf.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            if (end_marker + b"\n" in norm) or norm.endswith(end_marker):
                break
        text = strip_ansi(buf.decode(errors="replace"))
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        b_idx = text.rfind(b)
        e_idx = text.rfind(e)
        if b_idx >= 0 and e_idx > b_idx:
            text = text[b_idx + len(b):e_idx]
        elif e_idx >= 0:
            text = text[:e_idx]
        elif b_idx >= 0:
            text = text[b_idx + len(b):]
        text = text.strip("\n")
        return text

    def download(self, remote_path, local_path):
        local_path = Path(local_path).expanduser().resolve()
        local_path.parent.mkdir(parents=True, exist_ok=True)
        remote_quoted = shlex.quote(str(remote_path))
        check = self.run(
            f"stat -c '%s' {remote_quoted} 2>/dev/null || echo MISSING"
        )
        if "MISSING" in check:
            raise FileNotFoundError(f"远程文件不存在: {remote_path}")
        size_line = check.strip().splitlines()[-1].strip()
        try:
            size = int(size_line)
        except ValueError:
            raise RuntimeError(f"无法获取远程文件大小: {check}")

        print(f"下载: {remote_path} ({size} bytes)")
        chunk_mb = max(1, int(os.environ.get("SERVER_SYNC_DOWNLOAD_CHUNK_MB", "2")))
        chunk_bytes = chunk_mb * 1024 * 1024
        compress = os.environ.get("SERVER_SYNC_DOWNLOAD_COMPRESS", "1") != "0"
        existing = local_path.stat().st_size if local_path.exists() else 0
        if existing == size:
            print(f"文件已完整下载: {local_path} ({size} bytes)")
            return
        # 小文件 (< 1MB) 不续传,避免旧内容拼接导致错乱
        if existing and size < 1024 * 1024:
            print(f"小文件(本地 {existing}/远端 {size} bytes),不续传,全量重下")
            existing = 0
        if existing > size:
            print(f"本地文件大于远端文件，重新下载: {existing} > {size}")
            existing = 0

        mode = "ab" if existing else "wb"
        offset = existing
        written = existing
        started = time.monotonic()
        if existing:
            pct = existing * 100 // size
            print(f"断点续传: {pct}% ({existing}/{size} bytes)")

        with open(local_path, mode) as f:
            while offset < size:
                length = min(chunk_bytes, size - offset)
                cmd = (
                    f"dd if={remote_quoted} bs=1M skip={offset} count={length} "
                    "iflag=skip_bytes,count_bytes 2>/dev/null"
                    + (" | gzip -1 -c" if compress else "")
                    + " | base64"
                )
                encoded = self.run(cmd, timeout=180).strip()
                encoded = "".join(encoded.split())
                if not encoded:
                    raise RuntimeError(f"远端在偏移 {offset} 处返回空数据")
                try:
                    wire_data = base64.b64decode(encoded)
                    data = gzip.decompress(wire_data) if compress else wire_data
                except Exception as e:
                    raise RuntimeError(f"下载分块解码失败: {e}\n片段: {encoded[:200]}")
                if len(data) != length:
                    raise RuntimeError(
                        f"分块不完整: 偏移 {offset}，期望 {length} bytes，"
                        f"实际 {len(data)} bytes"
                    )
                f.write(data)
                f.flush()
                offset += len(data)
                written += len(data)
                pct = min(100, written * 100 // size) if size else 100
                elapsed = max(time.monotonic() - started, 0.001)
                transferred = written - existing
                speed = transferred / elapsed
                eta = (size - written) / speed if speed else 0
                print(
                    f"\r进度: {pct}% ({written}/{size} bytes)  "
                    f"{speed / 1024 / 1024:.2f} MB/s  剩余约 {eta:.0f} 秒",
                    end="",
                    flush=True,
                )
        print()
        if written != size:
            raise RuntimeError(
                f"下载不完整: 已写入 {written} bytes，远端文件为 {size} bytes"
            )
        print(f"下载完成: {local_path} ({written} bytes)")

    def upload(self, local_path, remote_path, use_sftp_threshold=1024):
        """上传文件或目录。

        目录会打包成 tar.gz 后用 base64 分块传(堡垒机不支持 SFTP)。
        """
        local_path = Path(local_path).expanduser().resolve()
        if not local_path.exists():
            raise FileNotFoundError(local_path)

        if local_path.is_dir():
            self.upload_dir(local_path, remote_path)
            return

        size = local_path.stat().st_size
        print(f"上传: {local_path} -> {remote_path} ({size} bytes)")

        if size >= use_sftp_threshold:
            self._upload_sftp(local_path, remote_path)
        else:
            self._upload_chunked(local_path, remote_path)

    def _upload_sftp(self, local_path, remote_path):
        """用 SFTP 上传单个文件(快,但堡垒机会拦截)。"""
        size = local_path.stat().st_size
        # 用回调:每 64KB 显示一次进度
        transferred = [0]
        last_print = [time.monotonic()]
        def _cb(done, _total):
            transferred[0] = done
            now = time.monotonic()
            if now - last_print[0] >= 1.0 or done == size:
                pct = min(100, done * 100 // size) if size else 100
                dt = max(now - last_print[0], 0.001)
                speed = (done - 0) / max(now - (last_print[0] - 1), 0.001)
                print(f"\r  SFTP 进度: {pct}% ({done}/{size} bytes) {speed/1024:.1f} KB/s", end="", flush=True)
                last_print[0] = now
        try:
            sftp = self.ssh.open_sftp()
            try:
                sftp.put(str(local_path), remote_path, callback=_cb)
                print()
                return
            finally:
                sftp.close()
        except Exception as e:
            err = str(e)
            print()  # 换行让后续输出不乱
            if "select one of the assets" in err or "JumpServer" in err or "channel" in err.lower():
                # 堡垒机拦截 SFTP,回退到 base64
                print(f"  ⚠ SFTP 失败({err[:80]}),改用 base64 分块")
                self._upload_chunked(local_path, remote_path)
            else:
                raise

    def _upload_chunked(self, local_path, remote_path):
        """用 base64 分块传单个文件(堡垒机不允许 SFTP 时的回退路径)。

        块大小由 SERVER_SYNC_UPLOAD_CHUNK_KB 控制(默认 8KB,实测堡垒机最优):
          - 块过小(≤2KB):每块固定 ~0.5s 开销,带宽利用低
          - 块过大(>8KB):堡垒机解析长命令时间随块长非线性增长,反而更慢
        SERVER_SYNC_UPLOAD_TIMEOUT:每块命令的超时(默认 30 秒,8KB 块只需 ~2 秒)。
        SERVER_SYNC_UPLOAD_CHUNK_RETRIES:每块失败重试次数(默认 3)。

        注:oneshot 模式(默认开)对小文件(≤8KB)整条命令传完,但 32KB+ 的命令
        字符串在堡垒机上会被截断或解析出错,所以走分块更稳。
        """
        data = local_path.read_bytes()
        size = len(data)

        self.run(f"mkdir -p \"$(dirname {remote_path})\"")
        self.run(f"> {remote_path}")

        if os.environ.get("SERVER_SYNC_UPLOAD_ONESHOT", "1") == "1" and size <= 8 * 1024:
            encoded = base64.b64encode(data).decode()
            cmd = f"echo -n '{encoded}' | base64 -d >> {remote_path}"
            timeout = int(os.environ.get("SERVER_SYNC_UPLOAD_TIMEOUT", "30"))
            self.run(cmd, timeout=timeout)
            print(f"上传: {remote_path} ({size} bytes, oneshot)")
            return

        chunk_kb = int(os.environ.get("SERVER_SYNC_UPLOAD_CHUNK_KB", "8"))
        chunk_bytes = chunk_kb * 1024
        timeout = int(os.environ.get("SERVER_SYNC_UPLOAD_TIMEOUT", "30"))
        retries = int(os.environ.get("SERVER_SYNC_UPLOAD_CHUNK_RETRIES", "3"))
        offset = 0
        started = time.monotonic()
        while offset < size:
            chunk = data[offset:offset + chunk_bytes]
            encoded = base64.b64encode(chunk).decode()
            cmd = f"echo -n '{encoded}' | base64 -d >> {remote_path}"
            last_err = None
            for attempt in range(1, retries + 1):
                try:
                    self.run(cmd, timeout=timeout)
                    last_err = None
                    break
                except Exception as exc:
                    last_err = exc
                    if attempt < retries:
                        time.sleep(min(2 ** (attempt - 1), 4))
                    else:
                        raise RuntimeError(
                            f"上传分块失败(偏移 {offset}/{size}): {last_err}"
                        ) from last_err
            offset += len(chunk)
            pct = min(100, offset * 100 // size) if size else 100
            elapsed = max(time.monotonic() - started, 0.001)
            speed = offset / elapsed / 1024
            print(f"\r进度: {pct}% ({offset}/{size} bytes) {speed:.1f} KB/s", end="", flush=True)
        print()

    def upload_dir(self, local_dir, remote_dir, skip_hidden=True, max_size_mb=200):
        """递归上传整个目录。

        堡垒机不支持 SFTP,所以采用 tar 打包后 base64 分块传。
        """
        local_dir = Path(local_dir)
        remote_dir = remote_dir.rstrip("/")
        if not local_dir.is_dir():
            raise NotADirectoryError(local_dir)

        import tarfile
        import tempfile

        # 1. 本地打包成 tar.gz
        with tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False) as tmp:
            tmp_path = tmp.name
        try:
            with tarfile.open(tmp_path, "w:gz") as tar:
                for p in local_dir.rglob("*"):
                    if not p.is_file():
                        continue
                    rel = p.relative_to(local_dir)
                    if skip_hidden and any(part.startswith(".") for part in rel.parts):
                        continue
                    tar.add(str(p), arcname=str(rel))
            tar_size = os.path.getsize(tmp_path)
            print(f"上传目录: {local_dir} -> {remote_dir}")
            print(f"  打包: {tar_size} bytes ({tar_size / 1024:.1f} KB)")

            # 2. 在远程建目录
            self.run(f"mkdir -p \"{remote_dir}\"")

            # 3. base64 分块上传
            with open(tmp_path, "rb") as f:
                data = f.read()
            total = len(data)

            remote_tar = f"/tmp/.vasp_upload_{os.getpid()}.tar.gz"
            self.run(f"> {remote_tar}")
            # oneshot:小包(≤8KB)整条命令传完,堡垒机友好
            if os.environ.get("SERVER_SYNC_UPLOAD_ONESHOT", "1") == "1" and total <= 8 * 1024:
                encoded = base64.b64encode(data).decode()
                cmd = f"echo -n '{encoded}' | base64 -d >> {remote_tar}"
                timeout = int(os.environ.get("SERVER_SYNC_UPLOAD_TIMEOUT", "30"))
                self.run(cmd, timeout=timeout)
                print(f"上传(tar): {total} bytes, oneshot")
            else:
                # 分块:默认 8KB/块是堡垒机最优值,过大反而更慢
                chunk_kb = int(os.environ.get("SERVER_SYNC_UPLOAD_CHUNK_KB", "8"))
                chunk_bytes = chunk_kb * 1024
                timeout = int(os.environ.get("SERVER_SYNC_UPLOAD_TIMEOUT", "30"))
                retries = int(os.environ.get("SERVER_SYNC_UPLOAD_CHUNK_RETRIES", "3"))
                offset = 0
                started = time.monotonic()
                while offset < total:
                    chunk = data[offset:offset + chunk_bytes]
                    encoded = base64.b64encode(chunk).decode()
                    cmd = f"echo -n '{encoded}' | base64 -d >> {remote_tar}"
                    last_err = None
                    for attempt in range(1, retries + 1):
                        try:
                            self.run(cmd, timeout=timeout)
                            last_err = None
                            break
                        except Exception as exc:
                            last_err = exc
                            if attempt < retries:
                                time.sleep(min(2 ** (attempt - 1), 4))
                            else:
                                raise RuntimeError(
                                    f"上传分块失败(偏移 {offset}/{total}): {last_err}"
                                ) from last_err
                    offset += len(chunk)
                    pct = min(100, offset * 100 // total) if total else 100
                    elapsed = max(time.monotonic() - started, 0.001)
                    speed = offset / elapsed / 1024
                    print(f"\r  进度: {pct}% ({offset}/{total} bytes) {speed:.1f} KB/s", end="", flush=True)
                print()

            # 4. 服务器上解压
            print(f"  解压...")
            self.run(f"cd '{remote_dir}' && tar xzf '{remote_tar}' && rm -f '{remote_tar}'")
            print(f"  ✓ 完成")
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    def status(self):
        cmds = [
            ("hostname", "主机名"),
            ("date", "时间"),
            ("pwd", "当前目录"),
            (f"ls -lh --time-style=long-iso {self.cfg.get('remote_dir', '.')}", "工作目录"),
            ("df -h $HOME", "磁盘"),
            ("nvidia-smi 2>/dev/null | head -25 || echo '(无 GPU)'", "GPU"),
            ("command -v squeue >/dev/null && squeue -u $USER || command -v qstat >/dev/null && qstat -u $USER || echo '(未找到队列命令)'", "作业队列"),
        ]
        for cmd, desc in cmds:
            print(f"\n>>> [{desc}] {cmd}")
            try:
                out = self.run(cmd, timeout=30)
                print(out if out.strip() else "(空)")
            except Exception as e:
                print(f"失败: {e}")

    def interactive_shell(self):
        print("已进入 JumpServer 交互模式。输入命令;Ctrl+D 或输入 `exit` 退出。")
        try:
            while True:
                line = input("YOUR_ACCOUNT$ ")
                if line.strip() in ("exit", "quit"):
                    break
                out = self.run(line, timeout=120)
                print(out)
        except (EOFError, KeyboardInterrupt):
            pass

    def close(self):
        if self.shell:
            try:
                self.shell.close()
            except Exception:
                pass
        if self.ssh:
            self.ssh.close()


def main():
    p = argparse.ArgumentParser(description="JumpServer 文件管理")
    sub = p.add_subparsers(dest="action", required=True)

    sp = sub.add_parser("list", aliases=["ls"])
    sp.add_argument("--path", "-p", default=None)

    sp = sub.add_parser("download", aliases=["dl"])
    sp.add_argument("remote", help="远程路径")
    sp.add_argument("--local", "-l", default=None)

    sp = sub.add_parser("upload", aliases=["up"])
    sp.add_argument("local", help="本地路径")
    sp.add_argument("--remote", "-r", required=True)

    sub.add_parser("status", help="快捷状态检查(队列/磁盘/GPU)")

    sp = sub.add_parser("exec")
    sp.add_argument("command", nargs=argparse.REMAINDER)

    sub.add_parser("shell", help="进入交互式 shell")

    args = p.parse_args()
    cfg = load_config()
    sess = JumpSession(cfg)
    try:
        sess.open()
    except Exception as e:
        import traceback
        traceback.print_exc()
        sys.exit(f"连接失败: {e} (堡垒机不可达,稍后重试)")

    try:
        if args.action in ("list", "ls"):
            path = args.path or cfg.get("remote_dir", "/home/YOUR_ACCOUNT")
            out = sess.run(f"ls -lh --time-style=long-iso {path}")
            print(f"=== {path} ===")
            print(out)
        elif args.action in ("download", "dl"):
            remote = args.remote
            local = args.local or f"./downloads/{Path(remote).name or 'download'}"
            sess.download(remote, local)
        elif args.action in ("upload", "up"):
            sess.upload(args.local, args.remote)
        elif args.action == "status":
            sess.status()
        elif args.action == "exec":
            cmd = " ".join(args.command) if args.command else "echo (no command)"
            print(f"$ {cmd}")
            print(sess.run(cmd, timeout=600))
        elif args.action == "shell":
            sess.interactive_shell()
    finally:
        sess.close()


if __name__ == "__main__":
    main()
