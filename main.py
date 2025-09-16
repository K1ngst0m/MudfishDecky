import os
import asyncio
import re

# The decky plugin module is located at decky-loader/plugin
# For easy intellisense checkout the decky-loader code repo
# and add the `decky-loader/plugin/imports` path to `python.analysis.extraPaths` in `.vscode/settings.json`
import decky

class Plugin:
    async def install_mudfish(self) -> str:
        script_path = os.path.join(decky.DECKY_PLUGIN_DIR, "backend", "utils", "mudfish-sysext-setup.sh")
        if not os.path.isfile(script_path):
            return "Installer script not found"
        # Run via sh to avoid requiring executable bit
        proc = await asyncio.create_subprocess_exec(
            "sh",
            script_path,
            cwd=os.path.dirname(script_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await proc.communicate()
        rc = proc.returncode
        decky.logger.info(f"mudfish installer exited rc={rc}")
        if out:
            try:
                decky.logger.info(out.decode(errors="ignore")[-4000:])
            except Exception:
                pass
        if rc == 0:
            return "Install/Update completed"
        return f"Install failed (rc={rc})"

    # Asyncio-compatible long-running code, executed in a task when the plugin is loaded
    async def _main(self):
        self.loop = asyncio.get_event_loop()
        decky.logger.info("MudfishDecky backend started")

    # Function called first during the unload process, utilize this to handle your plugin being stopped, but not
    # completely removed
    async def _unload(self):
        decky.logger.info("MudfishDecky unloading")
        pass

    # Function called after `_unload` during uninstall, utilize this to clean up processes and other remnants of your
    # plugin that may remain on the system
    async def _uninstall(self):
        decky.logger.info("MudfishDecky uninstalled")
        pass

    async def launch_mudfish(self) -> str:
        runtime_dir = decky.DECKY_PLUGIN_RUNTIME_DIR
        var_dir = os.path.join(runtime_dir, "var")
        os.makedirs(var_dir, exist_ok=True)

        bin_path = "/opt/mudfish/5.17.19/bin/mudrun-headless"
        target_var = "/opt/mudfish/5.17.19/var"
        if not os.path.isfile(bin_path):
            return "Mudfish not installed"
        if not os.path.isdir(target_var):
            return "Mudfish var path missing"

        # Bind mount if not already mounted
        try:
            mounted = False
            with open("/proc/mounts", "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 2 and parts[1] == target_var:
                        mounted = True
                        break
            if not mounted:
                proc_mount = await asyncio.create_subprocess_exec(
                    "mount", "--bind", var_dir, target_var,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await proc_mount.wait()
        except Exception as e:
            decky.logger.error(f"bind mount failed: {e}")
            return "Bind mount failed"

        # Launch mudfish headless
        try:
            proc = await asyncio.create_subprocess_exec(
                bin_path, "-a", "0.0.0.0",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            # Do not await; let it run in background
        except Exception as e:
            decky.logger.error(f"launch failed: {e}")
            return "Launch failed"

        # Determine IP address
        ip = "unknown"
        try:
            proc_ip = await asyncio.create_subprocess_exec(
                "sh", "-c", "ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.*src \([0-9.]*\).*/\1/p'",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            out, _ = await proc_ip.communicate()
            ip_s = out.decode().strip()
            if re.match(r"^\d+\.\d+\.\d+\.\d+$", ip_s):
                ip = ip_s
            else:
                # Fallback to hostname -I first IPv4
                proc_hi = await asyncio.create_subprocess_exec(
                    "sh", "-c", "hostname -I 2>/dev/null | tr ' ' '\n' | grep -Eo '^[0-9]+(\.[0-9]+){3}$' | head -n1",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                out2, _ = await proc_hi.communicate()
                ip2 = out2.decode().strip()
                if re.match(r"^\d+\.\d+\.\d+\.\d+$", ip2):
                    ip = ip2
        except Exception:
            pass

        return ip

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
