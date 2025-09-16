import { ButtonItem, PanelSection, PanelSectionRow, Navigation, staticClasses } from "@decky/ui";
import { callable, definePlugin, toaster } from "@decky/api";
import { useEffect, useState } from "react";
import { FaShip } from "react-icons/fa";

// import logo from "../assets/logo.png";

const installMudfish = callable<[], string>("install_mudfish");
const launchMudfish = callable<[], string>("launch_mudfish");
const mudfishStatus = callable<[], string>("mudfish_status");
const getLanIp = callable<[], string>("get_lan_ip");

function Content() {
  const [status, setStatus] = useState<string>("...");
  const [ip, setIp] = useState<string>("...");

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
    refreshStatus();
    refreshIp();
  }, []);

  return (
    <PanelSection title="Mudfish">
      <PanelSectionRow>
        <div>{status}</div>
      </PanelSectionRow>
      <PanelSectionRow>
        <div>IP: {ip}</div>
      </PanelSectionRow>
      <PanelSectionRow>
        <ButtonItem layout="below" onClick={async () => {
          try {
            const msg = await installMudfish();
            toaster.toast({ title: "Mudfish", body: msg });
            await refreshStatus();
          } catch (e) {
            toaster.toast({ title: "Mudfish", body: `Install failed: ${e}` });
          }
        }}>
          Install/Update Mudfish
        </ButtonItem>
      </PanelSectionRow>
      <PanelSectionRow>
        <ButtonItem layout="below" onClick={async () => {
          try {
            const ip = await launchMudfish();
            toaster.toast({ title: "Mudfish launched", body: `IP: ${ip}` });
          } catch (e) {
            toaster.toast({ title: "Mudfish", body: `Launch failed: ${e}` });
          }
        }}>
          Launch Mudfish
        </ButtonItem>
      </PanelSectionRow>

      {/* <PanelSectionRow>
        <div style={{ display: "flex", justifyContent: "center" }}>
          <img src={logo} />
        </div>
      </PanelSectionRow> */}

      {/*<PanelSectionRow>
        <ButtonItem
          layout="below"
          onClick={() => {
            Navigation.Navigate("/decky-plugin-test");
            Navigation.CloseSideMenus();
          }}
        >
          Router
        </ButtonItem>
      </PanelSectionRow>*/}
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
