import { ButtonItem, PanelSection, PanelSectionRow, Navigation, staticClasses, ToggleField, Field } from "@decky/ui";
import { callable, definePlugin, toaster } from "@decky/api";
import { useEffect, useState } from "react";
import { FaShip } from "react-icons/fa";

// import logo from "../assets/logo.png";

const installMudfish = callable<[], string>("install_mudfish");
const mudfishStatus = callable<[], string>("mudfish_status");
const getLanIp = callable<[], string>("get_lan_ip");
const mudfishEnabled = callable<[], boolean>("mudfish_enabled");
const setMudfishEnabled = callable<[boolean], string>("set_mudfish_enabled");
const mudfishLogList = callable<[], any>("mudfish_log_list");
const mudfishReadLog = callable<[string], any>("mudfish_read_log");
const mudfishWebUrl = callable<[], string>("mudfish_web_ui_url");
const getWebBindConfig = callable<[], { mode: string; addr: string }>("get_web_bind_config");
const setWebBindConfig = callable<[string, string], string>("set_web_bind_config");
const openWebUi = callable<[], string>("open_mudfish_web_ui");

function Content() {
  const [status, setStatus] = useState<string>("...");
  const [ip, setIp] = useState<string>("...");
  const [enabled, setEnabled] = useState<boolean>(false);
  const [busy, setBusy] = useState<boolean>(false);
  const [view, setView] = useState<"home" | "logs" | "logview">("home");
  const [logs, setLogs] = useState<any[]>([]);
  const [wrap, setWrap] = useState<boolean>(true);
  const [currentLog, setCurrentLog] = useState<any | null>(null);
  const [logContent, setLogContent] = useState<string>("");
  const [webUrl, setWebUrl] = useState<string>("");
  const [bindMode, setBindMode] = useState<"local" | "auto">("auto");
  const [installBusy, setInstallBusy] = useState<boolean>(false);

  const refreshStatus = async () => {
    try {
      const s = await mudfishStatus();
      setStatus(s);
    } catch {
      setStatus("Unavailable");
    }
  };

  const refreshIp = async () => {
    try {
      const v = await getLanIp();
      setIp(v);
    } catch {
      setIp("unknown");
    }
  };

  useEffect(() => {
    (async () => {
      refreshStatus();
      refreshIp();
      try {
        const e = await mudfishEnabled();
        setEnabled(!!e);
      } catch {
        setEnabled(false);
      }
      try {
        const u = await mudfishWebUrl();
        setWebUrl(u || "");
      } catch {}
      try {
        const cfg = await getWebBindConfig();
        let m = (cfg?.mode as any) || "auto";
        if (m !== "local" && m !== "auto") m = "auto";
        setBindMode(m);
      } catch {}
    })();
  }, []);

  const refreshWebUrl = async () => {
    try {
      const u = await mudfishWebUrl();
      setWebUrl(u || "");
    } catch {}
  };

  const openLogs = async () => {
    try {
      const list = await mudfishLogList();
      setLogs(Array.isArray(list) ? list : []);
      setView("logs");
    } catch (e) {
      console.warn("Failed to load logs", e);
    }
  };

  const loadLog = async (id: string) => {
    try {
      const res = await mudfishReadLog(id);
      const item = (logs || []).find((x) => x.id === id);
      setCurrentLog({ ...res, label: item?.label || res?.id });
      setLogContent(res?.content || "");
      setWrap(true);
      setView("logview");
    } catch (e) {
      console.warn("Failed to read log", e);
    }
  };

  return (
    <PanelSection title="Mudfish">
      {view === "home" && (
        <>
          <PanelSectionRow>
            <Field bottomSeparator="standard" padding="compact">{status}</Field>
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem
              bottomSeparator="thick"
              layout="below"
              disabled={installBusy || busy}
              onClick={async () => {
                if (installBusy) return;
                setInstallBusy(true);
                try {
                  const msg = await installMudfish();
                  toaster.toast({ title: "Mudfish", body: msg || "Install/Update completed" });
                  await refreshStatus();
                } catch (e) {
                  console.warn("Install failed", e);
                  toaster.toast({ title: "Mudfish", body: `Install failed: ${e}` });
                } finally {
                  setInstallBusy(false);
                }
              }}
            >
              {installBusy ? "Installing..." : "Install/Update Mudfish"}
            </ButtonItem>
          </PanelSectionRow>
          <PanelSectionRow>
            <ToggleField
              label="Allow LAN Access"
              checked={bindMode === "auto"}
              disabled={busy || enabled}
              bottomSeparator="standard"
              onChange={async (checked: boolean) => {
                const m: "local" | "auto" = checked ? "auto" : "local";
                setBindMode(m);
                try {
                  await setWebBindConfig(m, "");
                } catch (err) {
                  console.warn("bind update failed", err);
                }
              }}
            />
          </PanelSectionRow>
          
          <PanelSectionRow>
            <ToggleField
              label="Enable Mudfish"
              checked={enabled}
              disabled={busy}
              bottomSeparator="standard"
              onChange={async (val: boolean) => {
                if (busy) return;
                setBusy(true);
                try {
                  const msg = await setMudfishEnabled(val);
                  const actual = await mudfishEnabled();
                  setEnabled(!!actual);
                  if (val) {
                    // Only notify when launching/enabling
                    toaster.toast({ title: "Mudfish", body: msg });
                  }
                } catch (e) {
                  if (val) {
                    // Notify failures only on launch attempts
                    toaster.toast({ title: "Mudfish", body: `Operation failed: ${e}` });
                  } else {
                    console.warn("Disable failed", e);
                  }
                } finally {
                  setBusy(false);
                  await refreshIp();
                  await refreshWebUrl();
                }
              }}
            />
          </PanelSectionRow>
          {enabled && webUrl && (
            <>
              <PanelSectionRow>
                <div style={{ width: "100%", wordBreak: "break-all", opacity: 0.8, fontSize: "90%" }}>{webUrl}</div>
              </PanelSectionRow>
              <PanelSectionRow>
                <ButtonItem
                  layout="below" bottomSeparator="thick"
                  onClick={async () => {
                    try {
                      await openWebUi();
                    } catch (e) {
                      console.warn("Open Web UI failed", e);
                    }
                  }}
                >
                  Open in Steam
                </ButtonItem>
              </PanelSectionRow>
            </>
          )}
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={openLogs}>View Logs</ButtonItem>
          </PanelSectionRow>
        </>
      )}

      {view === "logs" && (
        <>
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={() => setView("home")}>Back</ButtonItem>
          </PanelSectionRow>
          {logs.map((l) => (
            <PanelSectionRow key={l.id}>
              <ButtonItem
                layout="below"
                onClick={() => loadLog(l.id)}
                disabled={!l.exists}
              >
                {l.label}{!l.exists ? " (not found)" : ""}
              </ButtonItem>
            </PanelSectionRow>
          ))}
        </>
      )}

      {view === "logview" && (
        <>
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={() => setView("logs")}>Back to Logs</ButtonItem>
          </PanelSectionRow>
          <PanelSectionRow>
            <div style={{ width: "100%" }}>
              <div style={{ marginBottom: 8 }}>
                <div>{currentLog?.label || "Log"}</div>
                <div style={{ opacity: 0.6, fontSize: "90%" }}>{currentLog?.path}</div>
                {currentLog?.truncated ? (
                  <div style={{ opacity: 0.6, fontSize: "90%" }}>
                    Showing last {Math.floor((currentLog?.content?.length || 0)/1024)} KB
                  </div>
                ) : null}
              </div>
              <div style={{ display: "flex", gap: 12, alignItems: "center", marginBottom: 8 }}>
                <ToggleField label="Wrap lines" checked={wrap} onChange={(v: boolean) => setWrap(!!v)} />
                <ButtonItem onClick={() => currentLog?.id && loadLog(currentLog.id)}>Refresh</ButtonItem>
              </div>
              <div
                style={{
                  width: "100%",
                  maxHeight: 360,
                  overflow: "auto",
                  background: "#00000022",
                  padding: 8,
                  borderRadius: 4,
                  fontFamily: "monospace",
                  whiteSpace: wrap ? "pre-wrap" as const : "pre" as const,
                }}
              >
                {logContent || "(empty)"}
              </div>
            </div>
          </PanelSectionRow>
        </>
      )}
    </PanelSection>
  );
};

export default definePlugin(() => {
  console.log("MudfishDecky initializing: frontend startup")

  // serverApi.routerHook.addRoute("/decky-plugin-test", DeckyPluginRouterTest, {
  //   exact: true,
  // });

  return {
    // The name shown in various decky menus
    name: "MudfishDecky",
    // The element displayed at the top of your plugin's menu
    titleView: <div className={staticClasses.Title}>Mudfish VPN</div>,
    // The content of your plugin's menu
    content: <Content />,
    // The icon displayed in the plugin list
    icon: <FaShip />,
    // The function triggered when your plugin unloads
    onDismount() {
      console.log("Unloading")
      // serverApi.routerHook.removeRoute("/decky-plugin-test");
    },
  };
});
