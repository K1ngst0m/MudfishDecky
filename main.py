import os
import asyncio
import re

# The decky plugin module is located at decky-loader/plugin
# For easy intellisense checkout the decky-loader code repo
# and add the `decky-loader/plugin/imports` path to `python.analysis.extraPaths` in `.vscode/settings.json`
import decky

class Plugin:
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
        # Installer URL (pin exact build)
        url = "https://mudfish.net/releases/mudfish-5.17.19-linux-x86_64.sh"
        # Resolve install base and versioned paths
        install_base = os.path.join(decky.DECKY_PLUGIN_RUNTIME_DIR, "mudfish")
        versions_dir = os.path.join(install_base, "versions")
        os.makedirs(versions_dir, exist_ok=True)
        installer_basename = os.path.basename(url)
        # Parse version from URL for target directory name
        m = re.search(r"mudfish-([0-9.]+)-linux", installer_basename)
        if not m:
            decky.logger.info("install: parse version failed")
            return "Invalid installer URL"
        version = m.group(1)
        decky.logger.info(f"install: version {version}")
        target_dir = os.path.join(versions_dir, version)
        current_link = os.path.join(install_base, "current")

        # Download and extract only if this version isn't present
        if not os.path.isdir(target_dir):
            # Prepare temporary installer path
            tmp_dir = os.environ.get("TMPDIR", "/tmp")
            tmp_installer = os.path.join(tmp_dir, f"mudfish-installer-{os.getpid()}.sh")
            # Download installer (Python, no external deps)
            decky.logger.info("install: downloading")
            try:
                import urllib.request
                with urllib.request.urlopen(url) as r, open(tmp_installer, "wb") as f:
                    while True:
                        chunk = r.read(1024 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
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
            if os.path.isdir(versions_dir):
                try:
                    versions = sorted(
                        [d for d in os.listdir(versions_dir) if os.path.isdir(os.path.join(versions_dir, d))]
                    )
                    if versions:
                        install_dir = os.path.join(versions_dir, versions[-1])
                except Exception:
                    pass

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
            await asyncio.create_subprocess_exec(
                bin_path, "-a", "0.0.0.0",
                cwd=opt_dir,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                env=env,
            )
        except Exception as e:
            decky.logger.error(f"launch failed: {e}")
            return "Launch failed"
        decky.logger.info("launch: spawned")

        # Determine LAN IP address using the same logic exposed to frontend
        return await self.get_lan_ip()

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
        if os.path.isdir(versions_dir):
            try:
                versions = sorted(
                    [d for d in os.listdir(versions_dir) if os.path.isdir(os.path.join(versions_dir, d))]
                )
                if versions:
                    return f"Mudfish v{versions[-1]} installed"
            except Exception:
                pass
        return "Mudfish uninstalled"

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
