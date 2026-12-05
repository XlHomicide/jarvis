// Settings → Google: connect the owner's Google account (desktop), show which account and services are connected.
import { get, isDesktop, post } from "./api.js";
import { card, h, pill, toast } from "./ui.js";

export async function googleCard() {
  const box = h("div", {});
  let poll = null;
  const render = async () => {
    const st = await get("/api/google");
    const connectBtn = h("button", { class: "btn primary", disabled: !isDesktop || !st.installed }, st.connected ? "Reconnect" : "Connect Google account");
    connectBtn.addEventListener("click", async () => {
      connectBtn.disabled = true;
      try {
        const r = await post("/api/google/connect", {});
        toast({ title: "Google", body: "Sign in on the Google page that just opened in your browser." });
        out.replaceChildren(h("div", { class: "muted" }, "Waiting for Google sign-in… If no browser opened, ", h("a", { href: r.url, target: "_blank", rel: "noopener" }, "open the sign-in page"), "."));
        clearInterval(poll);
        poll = setInterval(async () => {
          const s = await get("/api/google").catch(() => null);
          if (s && s.connect.state !== "waiting") { clearInterval(poll); render(); toast({ title: "Google", body: s.connect.state === "connected" ? `Connected as ${s.email}` : s.connect.error, level: s.connect.state === "connected" ? "info" : "error" }); }
        }, 2500);
      } catch (e) { toast({ title: "Google", body: e.message, level: "error" }); connectBtn.disabled = false; }
    });
    const disc = st.connected && isDesktop ? h("button", { class: "btn danger", onclick: async () => { const r = await post("/api/google/disconnect", {}); toast({ title: "Google", body: r.revoked_at_google ? "Disconnected and access revoked at Google." : "Disconnected (token deleted)." }); render(); } }, "Disconnect") : null;
    const out = h("div", {});
    box.replaceChildren(card("Google", h("div", { class: "col" },
      h("div", { class: "row wrap" }, st.connected ? pill(st.email ? `connected · ${st.email}` : "connected", st.error ? "warn" : "ok") : pill("not connected", ""),
        st.enabled ? pill("module enabled", "ok") : h("a", { class: "btn sm", href: "#/modules" }, "Enable in Modules"), connectBtn, disc),
      st.error ? h("div", { class: "muted" }, st.error) : null,
      !st.installed ? h("div", { class: "muted" }, st.detail) : null,
      st.connect.missing_scopes?.length ? h("div", { class: "muted" }, `Not granted: ${st.connect.missing_scopes.join(", ")} – those services will not work until you reconnect and allow them.`) : null,
      h("div", { class: "muted", style: { fontSize: "12px" } }, `Gmail (read, drafts; sending always asks you first), Calendar, Drive (read-only), Contacts (read-only), Tasks. The sign-in is stored encrypted on this computer and never shown. ${isDesktop ? "" : "Connecting is done from the desktop app."}`),
      out)));
  };
  render().catch((e) => box.replaceChildren(card("Google", h("div", { class: "muted" }, `Unavailable: ${e.message}`))));
  return box;
}
