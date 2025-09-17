import os
import asyncio
import re

# The decky plugin module is located at decky-loader/plugin
# For easy intellisense checkout the decky-loader code repo
# and add the `decky-loader/plugin/imports` path to `python.analysis.extraPaths` in `.vscode/settings.json`
import decky

class Plugin:
    def __init__(self):
        # Serialize enable/disable operations
        try:
            self._op_lock = asyncio.Lock()
        except Exception:
            self._op_lock = None
        self.loop = None
        self._mudfish_opt_dir = None
        self._pid_file = os.path.join(decky.DECKY_PLUGIN_RUNTIME_DIR, "mudfish", "run", "mudrun.pid")
        # Known log files under /opt/mudfish/<ver>/var
        self._log_map = {
            "mudfish": "mudfish_stdout.txt",
            "mudflow": "mudflow_stdout.txt",
            "mudrun": "mudrun_stdout.txt",
        }
        # Settings path
        self._settings_file = os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, "settings.json")

    def _pick_latest_version(self, versions_dir: str) -> str | None:
        try:
            if not os.path.isdir(versions_dir):
                return None
            best_tuple = None
            best_path = None
            for entry in os.listdir(versions_dir):
                full_path = os.path.join(versions_dir, entry)
                if not os.path.isdir(full_path):
                    continue
                parts = entry.split(".")
                version_parts = []
                valid = True
                for part in parts:
                    try:
                        version_parts.append(int(part))
                    except Exception:
                        valid = False
                        break
                if not valid or not version_parts:
                    continue
                version_tuple = tuple(version_parts)
                if best_tuple is None or version_tuple > best_tuple:
                    best_tuple = version_tuple
                    best_path = full_path
            if best_path and os.path.isdir(best_path):
                return best_path
        except Exception:
            pass
        return None
    def _pick_private_ipv4(self, addrs: list[str]) -> str:
        for pref in (r"^192\.168\.", r"^10\.", r"^172\.(1[6-9]|2[0-9]|3[0-1])\."):
            for a in addrs:
                try:
                    if re.match(pref, a):
                        return a
                except Exception:
                    pass
        return ""

    async def get_lan_ip(self) -> str:
        # Try iproute2 for global IPv4s and pick an RFC1918 address
        try:
            proc = await asyncio.create_subprocess_exec(
                "sh", "-c",
                "ip -4 -o addr show up scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            out, _ = await proc.communicate()
            candidates = [x for x in out.decode().split() if re.match(r"^\d+\.\d+\.\d+\.\d+$", x)]
            ip = self._pick_private_ipv4(candidates)
            if ip:
                return ip
        except Exception:
            pass

        # Fallback to hostname -I (all assigned addresses)
        try:
            proc2 = await asyncio.create_subprocess_exec(
                "sh", "-c",
                "hostname -I 2>/dev/null | tr ' ' '\n' | grep -Eo '^[0-9]+(\.[0-9]+){3}$'",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            out2, _ = await proc2.communicate()
            candidates2 = [x for x in out2.decode().split() if re.match(r"^\d+\.\d+\.\d+\.\d+$", x)]
            ip2 = self._pick_private_ipv4(candidates2)
            if ip2:
                return ip2
        except Exception:
            pass

        # Python-only fallback via routing decision (UDP trick)
        try:
            import socket
            for probe in ("192.168.0.1", "10.0.0.1", "172.16.0.1", "1.1.1.1"):
                try:
                    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    s.settimeout(0.2)
                    s.connect((probe, 80))
                    addr = s.getsockname()[0]
                    s.close()
                    if self._pick_private_ipv4([addr]):
                        return addr
                except Exception:
                    pass
        except Exception:
            pass

        return "unknown"
    def _is_mounted(self, path: str) -> bool:
        try:
            with open("/proc/mounts", "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 2 and parts[1] == path:
                        return True
        except Exception:
            pass
        return False
    async def install_mudfish(self) -> str:
        # Begin installation
        decky.logger.info("install: start")
        # Discover the latest installer URL dynamically
        import urllib.request, urllib.parse, re as _re, ssl as _ssl, os as _os
        base_url = "https://mudfish.net/releases/"

        def _mk_ssl_context(allow_insecure: bool = False):
            try:
                if allow_insecure:
                    return _ssl._create_unverified_context()
                cafile = "/etc/ssl/certs/ca-certificates.crt"
                if _os.path.isfile(cafile):
                    return _ssl.create_default_context(cafile=cafile)
                return _ssl.create_default_context()
            except Exception:
                return None

        version = ""
        url = ""
        try:
            req = urllib.request.Request(base_url, headers={
                "User-Agent": "Mozilla/5.0 (DeckyPlugin; +https://deckbrew.xyz)",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            })
            ctx = _mk_ssl_context(False)
            try:
                with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:
                    html = resp.read().decode(errors="ignore")
            except Exception as e1:
                decky.logger.error(f"latest: fetch failed (verifying): {e1}")
                # Retry without verification as a last resort
                try:
                    with urllib.request.urlopen(req, timeout=20, context=_mk_ssl_context(True)) as resp2:
                        html = resp2.read().decode(errors="ignore")
                except Exception as e2:
                    decky.logger.error(f"latest: fetch failed (insecure): {e2}")
                    html = ""

            hrefs = _re.findall(r'href\s*=\s*"([^"]+)"', html) if html else []
            pat = _re.compile(r"mudfish-([0-9]+(?:\.[0-9]+)*)-linux-x86_64\.sh")

            best_ver = None
            best_url = None
            for h in hrefs:
                m = pat.search(h)
                if not m:
                    continue
                v = m.group(1)
                full = urllib.parse.urljoin(base_url, h)
                # parse version tuple inline
                def _vt(s: str):
                    arr = []
                    for p in (s or "").split("."):
                        try:
                            arr.append(int(p))
                        except Exception:
                            arr.append(0)
                    return tuple(arr)
                if best_ver is None or _vt(v) > _vt(best_ver):
                    best_ver, best_url = v, full

            if best_ver and best_url:
                version, url = best_ver, best_url
                decky.logger.info(f"latest: picked v{version} -> {url}")
            else:
                decky.logger.error("latest: no matching linux x86_64 installer found")
        except Exception as e:
            decky.logger.error(f"latest: unexpected error: {e}")

        if not url or not version:
            # Fallback to the previously pinned version if scraping fails
            decky.logger.info("install: fallback to pinned version")
            version = "5.17.19"
            url = "https://mudfish.net/releases/mudfish-5.17.19-linux-x86_64.sh"
        # Resolve install base and versioned paths
        install_base = os.path.join(decky.DECKY_PLUGIN_RUNTIME_DIR, "mudfish")
        versions_dir = os.path.join(install_base, "versions")
        os.makedirs(versions_dir, exist_ok=True)
        installer_basename = os.path.basename(url)
        decky.logger.info(f"install: version {version}")
        target_dir = os.path.join(versions_dir, version)
        current_link = os.path.join(install_base, "current")

        # Download and extract only if this version isn't present
        if not os.path.isdir(target_dir):
            # Prepare temporary installer path
            tmp_dir = os.environ.get("TMPDIR", "/tmp")
            tmp_installer = os.path.join(tmp_dir, f"mudfish-installer-{os.getpid()}.sh")
            # Download installer (streamed, no external deps)
            decky.logger.info("install: downloading")
            try:
                import urllib.request, ssl as _ssl
                req = urllib.request.Request(url, headers={
                    "User-Agent": "Mozilla/5.0 (DeckyPlugin; +https://deckbrew.xyz)",
                    "Accept": "*/*",
                })
                # Try with verification, then fallback to insecure if needed
                def _download(context):
                    with urllib.request.urlopen(req, timeout=120, context=context) as r, open(tmp_installer, "wb") as f:
                        while True:
                            chunk = r.read(1024 * 1024)
                            if not chunk:
                                break
                            f.write(chunk)
                try:
                    _download(_mk_ssl_context(False))
                except Exception as e1:
                    decky.logger.error(f"install: verified download failed: {e1}")
                    _download(_mk_ssl_context(True))
            except Exception as e:
                decky.logger.info(f"install: download failed {e}")
                return "Download failed"

            # Mark installer executable (best-effort)
            try:
                os.chmod(tmp_installer, 0o755)
            except Exception:
                pass

            # Extract self-extracting archive into version directory
            decky.logger.info("install: extracting")
            # Run extraction with a clean environment to avoid library/path conflicts
            env = {
                "PATH": "/usr/bin:/bin",
                "HOME": decky.DECKY_USER_HOME,
                "TMPDIR": tmp_dir,
            }
            try:
                os.makedirs(target_dir, exist_ok=True)
                proc_ex = await asyncio.create_subprocess_exec(
                    "/bin/sh", tmp_installer, "--target", target_dir, "--noexec",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    env=env,
                )
                out_ex, _ = await proc_ex.communicate()
                if proc_ex.returncode != 0:
                    try:
                        decky.logger.info((out_ex or b"").decode(errors="ignore")[-2000:])
                    except Exception:
                        pass
                    try:
                        if os.path.isdir(target_dir):
                            import shutil
                            shutil.rmtree(target_dir, ignore_errors=True)
                    finally:
                        return "Extract failed"
            finally:
                # Cleanup temporary installer file
                try:
                    if os.path.exists(tmp_installer):
                        os.remove(tmp_installer)
                except Exception:
                    pass
            decky.logger.info("install: extracted")

        # Ensure expected runtime subdirectories exist
        os.makedirs(os.path.join(target_dir, "var"), exist_ok=True)
        os.makedirs(os.path.join(target_dir, "bin"), exist_ok=True)

        # Atomically update the "current" version symlink
        tmp_link = os.path.join(install_base, ".current.tmp")
        decky.logger.info("install: update current link")
        try:
            try:
                if os.path.islink(tmp_link) or os.path.exists(tmp_link):
                    os.unlink(tmp_link)
            except Exception:
                pass
            os.makedirs(install_base, exist_ok=True)
            os.symlink(target_dir, tmp_link)
            os.replace(tmp_link, current_link)
        except Exception as e:
            decky.logger.error(f"install: symlink failed {e}")
            return "Install failed"

        decky.logger.info("install: done")
        return "Install/Update completed"

    # Asyncio-compatible long-running code, executed in a task when the plugin is loaded
    async def _main(self):
        self.loop = asyncio.get_event_loop()
        decky.logger.info("MudfishDecky backend started")

    # Function called first during the unload process, utilize this to handle your plugin being stopped, but not
    # completely removed
    async def _unload(self):
        decky.logger.info("MudfishDecky unloading")
        try:
            opt_mount = getattr(self, "_mudfish_opt_dir", None)
            if opt_mount and self._is_mounted(opt_mount):
                decky.logger.info("unload: umount mudfish")
                try:
                    proc_u = await asyncio.create_subprocess_exec(
                        "/usr/bin/umount", opt_mount,
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
                    await proc_u.communicate()
                except Exception:
                    pass
        finally:
            pass

    # Function called after `_unload` during uninstall, utilize this to clean up processes and other remnants of your
    # plugin that may remain on the system
    async def _uninstall(self):
        decky.logger.info("MudfishDecky uninstalled")
        pass

    # --- Settings helpers ---
    def _default_settings(self) -> dict:
        return {
            "web_bind": {"mode": "auto", "addr": ""},  # modes: local|auto|custom
        }

    def _load_settings(self) -> dict:
        s = self._default_settings()
        try:
            os.makedirs(decky.DECKY_PLUGIN_SETTINGS_DIR, exist_ok=True)
            if os.path.isfile(self._settings_file):
                import json
                with open(self._settings_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    s.update(data)
        except Exception as e:
            decky.logger.error(f"settings load failed: {e}")
        return s

    def _save_settings(self, s: dict) -> None:
        try:
            os.makedirs(decky.DECKY_PLUGIN_SETTINGS_DIR, exist_ok=True)
            import json, tempfile
            tmp = os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, ".settings.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(s, f)
            os.replace(tmp, self._settings_file)
        except Exception as e:
            decky.logger.error(f"settings save failed: {e}")

    async def get_web_bind_config(self):
        s = self._load_settings()
        wb = s.get("web_bind", {}) or {}
        mode = wb.get("mode") or "auto"
        addr = wb.get("addr") or ""
        if mode not in ("local", "auto", "custom"):
            mode = "auto"
        return {"mode": mode, "addr": addr}

    async def set_web_bind_config(self, mode: str, addr: str = "") -> str:
        if await self.mudfish_enabled():
            return "Disable Mudfish before changing web binding"
        mode = (mode or "").strip().lower()
        addr = (addr or "").strip()
        if mode not in ("local", "auto", "custom"):
            return "Invalid mode"
        if mode == "custom":
            # Validate IPv4 address, allow 0.0.0.0 and 127.0.0.1
            import re as _re
            if not _re.match(r"^\d+\.\d+\.\d+\.\d+$", addr):
                return "Enter a valid IPv4 address"
        s = self._load_settings()
        s["web_bind"] = {"mode": mode, "addr": addr if mode == "custom" else ""}
        self._save_settings(s)
        return "Web binding updated"

    async def launch_mudfish(self) -> str:
        decky.logger.info("launch: start")
        if os.geteuid() != 0:
            decky.logger.info("launch: not root")
            return "Launch requires root"
        # Resolve install path under Decky runtime
        install_base = os.path.join(decky.DECKY_PLUGIN_RUNTIME_DIR, "mudfish")
        current_link = os.path.join(install_base, "current")
        install_dir = os.path.realpath(current_link) if os.path.exists(current_link) else None

        if not install_dir:
            # Fallback: pick the highest version directory under versions/
            versions_dir = os.path.join(install_base, "versions")
            latest_dir = self._pick_latest_version(versions_dir)
            if latest_dir and os.path.isdir(latest_dir):
                install_dir = latest_dir

        if not install_dir:
            return "Mudfish not installed"

        version = os.path.basename(install_dir)
        opt_dir = os.path.join("/opt", "mudfish", version)
        try:
            os.makedirs(os.path.dirname(opt_dir), exist_ok=True)
            os.makedirs(opt_dir, exist_ok=True)
        except Exception:
            pass

        if not self._is_mounted(opt_dir):
            decky.logger.info(f"launch: bind {install_dir} -> {opt_dir}")
            try:
                proc_m = await asyncio.create_subprocess_exec(
                    "/usr/bin/mount", "--bind", install_dir, opt_dir,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                )
                out_m, _ = await proc_m.communicate()
                if proc_m.returncode != 0:
                    try:
                        decky.logger.info((out_m or b"").decode(errors="ignore")[-2000:])
                    except Exception:
                        pass
                    return "Bind mount failed"
            except Exception as e:
                decky.logger.error(f"bind mount failed: {e}")
                return "Bind mount failed"
        self._mudfish_opt_dir = opt_dir

        bin_path = os.path.join(opt_dir, "bin", "mudrun-headless")
        var_dir = os.path.join(opt_dir, "var")
        os.makedirs(var_dir, exist_ok=True)

        if not os.path.isfile(bin_path):
            return "Mudfish binary missing"

        # Launch mudfish headless with a clean env and stable cwd
        try:
            env = {
                "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
                "HOME": getattr(decky, "HOME", "/root"),
                "LANG": os.environ.get("LANG", "C.UTF-8"),
                "LC_ALL": os.environ.get("LC_ALL", "C.UTF-8"),
            }
            decky.logger.info(f"launch: env HOME={env['HOME']} PATH={env['PATH']}")
            # Start in a new session so we can kill the whole group on disable
            import os as _os
            # Determine bind args from settings
            bind_args: list[str] = []
            try:
                cfg = await self.get_web_bind_config()
                mode = (cfg.get("mode") or "auto").lower()
                addr = (cfg.get("addr") or "").strip()
                if mode == "auto":
                    bind_args = ["-a", "0.0.0.0"]
                elif mode == "custom" and addr:
                    bind_args = ["-a", addr]
                else:
                    # local: rely on default 127.0.0.1, pass no -a
                    bind_args = []
            except Exception:
                bind_args = ["-a", "0.0.0.0"]

            proc = await asyncio.create_subprocess_exec(
                bin_path, *bind_args,
                cwd=opt_dir,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                env=env,
                preexec_fn=_os.setsid,
            )
            try:
                self._write_pid(proc.pid)
            except Exception:
                pass
        except Exception as e:
            decky.logger.error(f"launch failed: {e}")
            return "Launch failed"
        decky.logger.info("launch: spawned")

        # Determine LAN IP address using the same logic exposed to frontend
        return await self.get_lan_ip()

    # --- New: Enable/Disable management ---
    def _pid_is_running(self, pid: int) -> bool:
        try:
            if pid <= 1:
                return False
            os.kill(pid, 0)
            return True
        except Exception:
            return False

    def _read_pid(self) -> int | None:
        try:
            with open(self._pid_file, "r", encoding="utf-8") as f:
                s = f.read().strip()
            pid = int(s)
            return pid if self._pid_is_running(pid) else None
        except Exception:
            return None

    def _write_pid(self, pid: int) -> None:
        try:
            os.makedirs(os.path.dirname(self._pid_file), exist_ok=True)
            with open(self._pid_file, "w", encoding="utf-8") as f:
                f.write(str(pid))
        except Exception:
            pass

    def _clear_pid(self) -> None:
        try:
            if os.path.exists(self._pid_file):
                os.remove(self._pid_file)
        except Exception:
            pass

    async def mudfish_enabled(self) -> bool:
        pid = self._read_pid()
        if pid:
            return True
        # Fallback: pgrep mudrun-headless
        try:
            proc = await asyncio.create_subprocess_exec(
                "sh", "-c", "pgrep -f '/opt/mudfish/.*/bin/' >/dev/null 2>&1" ,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.communicate()
            return proc.returncode == 0
        except Exception:
            return False

    async def set_mudfish_enabled(self, enable: bool) -> str:
        lock = self._op_lock or asyncio.Lock()
        async with lock:
            try:
                if enable:
                    return await self._enable_mudfish()
                else:
                    return await self._disable_mudfish()
            finally:
                pass

    async def _enable_mudfish(self) -> str:
        if os.geteuid() != 0:
            return "Enable requires root"
        if await self.mudfish_enabled():
            return "Mudfish already running"

        # Reuse launch sequence to ensure bind mount and start
        ip_or_err = await self.launch_mudfish()
        # Wait briefly for process to appear
        for _ in range(15):
            if await self.mudfish_enabled():
                break
            await asyncio.sleep(0.2)
        if not await self.mudfish_enabled():
            return f"Enable failed: {ip_or_err}"
        # launch_mudfish returns IP string even on success. We need to capture the PID though.
        # Try to discover the mudrun-headless PID.
        try:
            proc = await asyncio.create_subprocess_exec(
                "sh", "-c", "pgrep -f '^.*mudrun-headless( |$)' | head -n1",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            out, _ = await proc.communicate()
            if proc.returncode == 0:
                pid_s = (out.decode().strip().splitlines() or [""])[0]
                try:
                    pid = int(pid_s)
                    if self._pid_is_running(pid):
                        self._write_pid(pid)
                except Exception:
                    pass
        except Exception:
            pass

        return f"Mudfish enabled (IP: {ip_or_err})"

    async def _disable_mudfish(self) -> str:
        if os.geteuid() != 0:
            return "Disable requires root"
        import signal
        pid = self._read_pid()
        # 1) Try to kill the whole process group for the recorded PID
        if pid:
            try:
                os.killpg(pid, signal.SIGTERM)
            except Exception:
                try:
                    os.kill(pid, signal.SIGTERM)
                except Exception:
                    pass
        # 2) Also target any process launched from our opt dir path
        bin_dir = None
        try:
            bin_dir = os.path.join(self._mudfish_opt_dir or "/opt/mudfish", "bin")
        except Exception:
            bin_dir = None
        try:
            pattern = f"/opt/mudfish/.*/bin/"
            if self._mudfish_opt_dir:
                pattern = f"{re.escape(self._mudfish_opt_dir)}/bin/"
            await asyncio.create_subprocess_exec(
                "sh", "-c", f"pkill -TERM -f '{pattern}' >/dev/null 2>&1 || true"
            )
        except Exception:
            pass

        # Wait up to ~5 seconds for processes to exit
        for _ in range(25):
            if not await self.mudfish_enabled():
                break
            await asyncio.sleep(0.2)

        # 3) Force kill if anything remains
        if await self.mudfish_enabled():
            try:
                if pid:
                    os.killpg(pid, signal.SIGKILL)
            except Exception:
                pass
            try:
                pattern = f"/opt/mudfish/.*/bin/"
                if self._mudfish_opt_dir:
                    pattern = f"{re.escape(self._mudfish_opt_dir)}/bin/"
                await asyncio.create_subprocess_exec(
                    "sh", "-c", f"pkill -KILL -f '{pattern}' >/dev/null 2>&1 || true"
                )
            except Exception:
                pass

        self._clear_pid()
        return "Mudfish disabled"

    async def mudfish_status(self) -> str:
        install_base = os.path.join(decky.DECKY_PLUGIN_RUNTIME_DIR, "mudfish")
        current_link = os.path.join(install_base, "current")
        if os.path.islink(current_link) or os.path.isdir(current_link):
            try:
                resolved = os.path.realpath(current_link)
                version = os.path.basename(resolved)
                if version:
                    return f"Mudfish v{version} installed"
            except Exception:
                pass
        # Fallback: detect any version folder
        versions_dir = os.path.join(install_base, "versions")
        latest_dir = self._pick_latest_version(versions_dir)
        if latest_dir and os.path.isdir(latest_dir):
            version = os.path.basename(latest_dir)
            if version:
                return f"Mudfish v{version} installed"
        return "Mudfish uninstalled"

    # --- Logs: list + read helpers ---
    def _resolve_opt_dir(self) -> str | None:
        try:
            if self._mudfish_opt_dir and os.path.isdir(self._mudfish_opt_dir):
                return self._mudfish_opt_dir
        except Exception:
            pass
        try:
            install_base = os.path.join(decky.DECKY_PLUGIN_RUNTIME_DIR, "mudfish")
            current_link = os.path.join(install_base, "current")
            if os.path.exists(current_link):
                version_path = os.path.realpath(current_link)
                version = os.path.basename(version_path)
                if version:
                    return os.path.join("/opt", "mudfish", version)
        except Exception:
            pass
        # Fallback: look for a version folder and pick highest
        try:
            versions_dir = os.path.join(decky.DECKY_PLUGIN_RUNTIME_DIR, "mudfish", "versions")
            latest_dir = self._pick_latest_version(versions_dir)
            if latest_dir and os.path.isdir(latest_dir):
                version = os.path.basename(latest_dir)
                if version:
                    opt_candidate = os.path.join("/opt", "mudfish", version)
                    if os.path.isdir(opt_candidate):
                        return opt_candidate
        except Exception:
            pass
        return None

    async def mudfish_log_list(self):
        opt_dir = self._resolve_opt_dir()
        items = []
        for log_id, fname in self._log_map.items():
            path = os.path.join(opt_dir, "var", fname) if opt_dir else None
            exists = os.path.isfile(path) if path else False
            size = 0
            try:
                if exists:
                    size = os.path.getsize(path)
            except Exception:
                size = 0
            items.append({
                "id": log_id,
                "label": {
                    "mudfish": "Mudfish Log",
                    "mudflow": "Mudflow Log",
                    "mudrun": "Mudrun Log",
                }.get(log_id, log_id),
                "path": path or "",
                "exists": exists,
                "size": size,
            })
        return items

    async def mudfish_read_log(self, log_id: str, max_kb: int = 256):
        # Only allow known ids
        if log_id not in self._log_map:
            return {"id": log_id, "path": "", "exists": False, "size": 0, "truncated": False, "content": ""}
        opt_dir = self._resolve_opt_dir()
        path = os.path.join(opt_dir, "var", self._log_map[log_id]) if opt_dir else None
        if not path or not os.path.isfile(path):
            return {"id": log_id, "path": path or "", "exists": False, "size": 0, "truncated": False, "content": ""}
        try:
            size = os.path.getsize(path)
        except Exception:
            size = 0
        # Tail last max_kb
        max_bytes = max(1, int(max_kb) if isinstance(max_kb, int) else 256) * 1024
        start = 0
        truncated = False
        if size > max_bytes:
            start = size - max_bytes
            truncated = True
        data = b""
        try:
            with open(path, "rb") as f:
                if start:
                    f.seek(start)
                data = f.read()
        except Exception as e:
            decky.logger.error(f"read_log failed {log_id}: {e}")
            return {"id": log_id, "path": path, "exists": True, "size": size, "truncated": False, "content": ""}
        try:
            text = data.decode("utf-8", errors="replace")
        except Exception:
            text = ""
        return {"id": log_id, "path": path, "exists": True, "size": size, "truncated": truncated, "content": text}

    async def mudfish_web_ui_url(self) -> str:
        # Only meaningful if service enabled
        try:
            if not await self.mudfish_enabled():
                return ""
        except Exception:
            pass
        # Default to LAN IP and known default port if parsing fails
        lan = await self.get_lan_ip()
        # Read desired bind mode to tailor host presentation
        try:
            cfg = await self.get_web_bind_config()
            mode = (cfg.get("mode") or "auto").lower()
            custom = (cfg.get("addr") or "").strip()
        except Exception:
            mode, custom = "auto", ""
        port = None
        # Parse from mudrun log if available
        try:
            res = await self.mudfish_read_log("mudrun", 128)
            content = (res or {}).get("content", "")
            if content:
                import re as _re
                matches = _re.findall(r"Listening\s+([0-9.]+):(\d+)", content)
                if matches:
                    addr, p = matches[-1]
                    port = int(p)
                    # Choose host presentation based on actual bind
                    host = ""
                    if addr.startswith("127."):
                        host = "localhost"
                    elif addr == "0.0.0.0":
                        host = lan if lan and lan != "unknown" else ""
                    else:
                        host = addr
                    if host and port:
                        return f"http://{host}:{port}"
        except Exception:
            pass
        # Fallback: assume default port 8282 using configured mode
        try:
            p = port or 8282
            if mode == "local":
                return f"http://localhost:{p}"
            if mode == "custom" and custom:
                if custom == "0.0.0.0":
                    if lan and lan != "unknown":
                        return f"http://{lan}:{p}"
                elif custom.startswith("127."):
                    return f"http://localhost:{p}"
                else:
                    return f"http://{custom}:{p}"
            # auto
            if lan and lan != "unknown":
                return f"http://{lan}:{p}"
        except Exception:
            pass
        return ""

    async def open_mudfish_web_ui(self) -> str:
        url = await self.mudfish_web_ui_url()
        if not url:
            return "Web UI URL unavailable"
        user = getattr(decky, "DECKY_USER", "deck")
        home = getattr(decky, "DECKY_USER_HOME", "/home/deck")
        env = {"HOME": home, "USER": user, "PATH": "/usr/bin:/bin:/usr/local/bin"}

        # Try SteamOS-specific helper first, then fall back.
        primary_cmd = f"sudo -u {user} steamos-open '{url}'"
        secondary_cmd = f"sudo -u {user} /usr/bin/steam 'steam://openurl/{url}'"
        tertiary_cmd = f"sudo -u {user} xdg-open '{url}'"
        decky.logger.info(f"open_web_ui: url={url}")
        for tag, cmd in (("primary", primary_cmd), ("secondary", secondary_cmd), ("tertiary", tertiary_cmd)):
            try:
                decky.logger.info(f"open_web_ui: trying {tag} cmd: {cmd}")
                proc = await asyncio.create_subprocess_exec(
                    "sh", "-c", cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    env=env,
                )
                out, _ = await proc.communicate()
                rc = proc.returncode
                tail = (out or b"").decode(errors="ignore").strip()[-400:]
                decky.logger.info(f"open_web_ui: {tag} rc={rc} out_tail={tail!r}")
                if rc == 0:
                    return "Opening in Steam browser"
            except Exception as e:
                decky.logger.error(f"open_web_ui: {tag} failed: {e}")
        return "Failed to open in Steam browser (see plugin log)"

    # Migrations that should be performed before entering `_main()`.
    async def _migration(self):
        decky.logger.info("Migrating MudfishDecky paths (if present)")
        # Here's a migration example for logs:
        # - `~/.config/mudfish-decky/mudfish-decky.log` -> `decky.decky_LOG_DIR/mudfish-decky.log`
        decky.migrate_logs(os.path.join(decky.DECKY_USER_HOME,
                                               ".config", "mudfish-decky", "mudfish-decky.log"))
        # Here's a migration example for settings:
        # - `~/homebrew/settings/mudfish-decky.json` -> `decky.decky_SETTINGS_DIR/mudfish-decky.json`
        # - `~/.config/mudfish-decky/` (all) -> `decky.decky_SETTINGS_DIR/`
        decky.migrate_settings(
            os.path.join(decky.DECKY_HOME, "settings", "mudfish-decky.json"),
            os.path.join(decky.DECKY_USER_HOME, ".config", "mudfish-decky"))
        # Here's a migration example for runtime data:
        # - `~/homebrew/mudfish-decky/` and `~/.local/share/mudfish-decky/` -> `decky.decky_RUNTIME_DIR/`
        decky.migrate_runtime(
            os.path.join(decky.DECKY_HOME, "mudfish-decky"),
            os.path.join(decky.DECKY_USER_HOME, ".local", "share", "mudfish-decky"))
