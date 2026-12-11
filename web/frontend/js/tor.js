// Tor Centre – its own page (it used to be a tab inside the VPN page). Everything shown comes from /api/tor/*: installation detection,
// start/stop, bootstrap progress, circuit/exit information where Tor reports it, configuration and diagnostics.
import { h } from "./ui.js";
import { lifecycle } from "./lifecycle.js";
import { torPanel } from "./privacy.js";

export async function tor(root) {
  let current = null;
  const box = h("div");
  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Tor Centre"),
    h("div", { class: "sub" }, "JARVIS-managed Tor (user mode) as a verified local proxy. Status is read from the running Tor process and checked against the Tor Project, never assumed. NordVPN lives in the ", h("a", { href: "#/vpn" }, "VPN Centre"), "."))), box);
  const mount = async () => { current?.destroy?.(); current = await torPanel(box, () => {}); };
  await mount();
  return lifecycle(() => current?.destroy?.(), { onShow: mount, onHide: () => { current?.destroy?.(); current = null; } });
}
