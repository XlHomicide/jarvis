// Face ID (WebAuthn passkeys): approve privileged requests on the iPhone, and add/remove Face ID devices.
// The private key never leaves the phone's Secure Enclave; JARVIS keeps only the public key. See security/faceid.py.
import { del, get, isDesktop, post } from "./api.js";
import { card, h, pill, toast } from "./ui.js";

const b64u = {
  dec: (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4)), (c) => c.charCodeAt(0)).buffer,
  enc: (buf) => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""),
};
export const faceIdSupported = () => !!(window.PublicKeyCredential && navigator.credentials && window.isSecureContext);

function toCreate(o) {
  return { ...o, challenge: b64u.dec(o.challenge), user: { ...o.user, id: b64u.dec(o.user.id) },
    excludeCredentials: (o.excludeCredentials || []).map((c) => ({ ...c, id: b64u.dec(c.id) })) };
}
function toGet(o) {
  return { ...o, challenge: b64u.dec(o.challenge), allowCredentials: (o.allowCredentials || []).map((c) => ({ ...c, id: b64u.dec(c.id) })) };
}
function credJSON(c) {
  const r = c.response, out = { id: c.id, rawId: b64u.enc(c.rawId), type: c.type, clientExtensionResults: c.getClientExtensionResults?.() || {},
    authenticatorAttachment: c.authenticatorAttachment || undefined, response: { clientDataJSON: b64u.enc(r.clientDataJSON) } };
  if (r.attestationObject) { out.response.attestationObject = b64u.enc(r.attestationObject); out.response.transports = r.getTransports?.() || []; }
  if (r.authenticatorData) { out.response.authenticatorData = b64u.enc(r.authenticatorData); out.response.signature = b64u.enc(r.signature);
    if (r.userHandle) out.response.userHandle = b64u.enc(r.userHandle); }
  return out;
}

// approve one privileged request with Face ID; resolves the decide() result or throws
export async function approveWithFaceId(aid) {
  if (!faceIdSupported()) throw new Error("Face ID needs the JARVIS iPhone app opened from its https address.");
  const { options } = await post(`/api/faceid/approve/${aid}/options`, {});
  const cred = await navigator.credentials.get({ publicKey: toGet(JSON.parse(options)) });
  return post(`/api/faceid/approve/${aid}`, { credential: credJSON(cred) });
}

// Settings → Face ID
export async function faceIdCard() {
  const box = h("div", {});
  const render = async () => {
    const st = await get("/api/faceid");
    const list = st.devices.length ? st.devices.map((d) => h("div", { class: "row wrap", style: { gap: "8px" } },
      pill("Face ID", "ok"), h("b", {}, d.name), h("span", { class: "muted", style: { fontSize: "12px" } }, `added ${new Date(d.created_at * 1000).toLocaleDateString()}${d.last_used ? ` · last used ${new Date(d.last_used * 1000).toLocaleString()}` : ""}`),
      isDesktop ? h("button", { class: "btn sm danger", onclick: async () => { await del(`/api/faceid/devices/${d.id}`); toast({ title: "Face ID", body: `Removed ${d.name}` }); render(); } }, "Remove") : null))
      : [h("div", { class: "muted" }, "No Face ID device yet.")];
    let action;
    if (isDesktop) {
      const out = h("div", {});
      action = h("div", { class: "col" }, h("button", { class: "btn", onclick: async () => {
        const r = await post("/api/faceid/enrol-code", {});
        out.replaceChildren(h("div", { class: "row wrap" }, h("span", {}, "On your iPhone, open JARVIS → Settings → Face ID and enter:"),
          h("b", { class: "mono", style: { fontSize: "22px", letterSpacing: "4px" } }, r.code), h("span", { class: "muted" }, `valid ${Math.round(r.expires_in / 60)} minutes, once`)));
      } }, "Add an iPhone (Face ID)"), out);
    } else if (!st.secure_origin || !faceIdSupported()) {
      action = h("div", { class: "muted" }, `Face ID works in the JARVIS app opened from https://${st.tailnet || "<this computer's tailnet name>"}.`);
    } else {
      const code = h("input", { class: "input", inputmode: "numeric", maxlength: 6, placeholder: "6-digit code from the desktop", style: { maxWidth: "220px" } });
      const name = h("input", { class: "input", value: "iPhone", style: { maxWidth: "180px" } });
      const go = h("button", { class: "btn primary" }, "Set up Face ID");
      go.addEventListener("click", async () => {
        go.disabled = true;
        try {
          const { options } = await post("/api/faceid/register/options", { code: code.value });
          const cred = await navigator.credentials.create({ publicKey: toCreate(JSON.parse(options)) });
          await post("/api/faceid/register/verify", { credential: credJSON(cred), name: name.value });
          toast({ title: "Face ID", body: "Set up – privileged requests can now be approved with Face ID." });
          render();
        } catch (e) { toast({ title: "Face ID", body: e.message, level: "error" }); }
        finally { go.disabled = false; }
      });
      action = h("div", { class: "row wrap" }, code, name, go);
    }
    box.replaceChildren(card("Face ID approvals", h("div", { class: "col" },
      h("div", { class: "muted", style: { fontSize: "12px" } }, "Privileged requests can be approved on the desktop, or on your iPhone with Face ID. Adding a device needs a one-time code from the desktop. Five failed checks lock Face ID approvals for 15 minutes."),
      st.locked_until ? pill(`locked until ${new Date(st.locked_until * 1000).toLocaleTimeString()}`, "err") : null,
      ...list, action)));
  };
  render().catch((e) => box.replaceChildren(card("Face ID approvals", h("div", { class: "muted" }, `Unavailable: ${e.message}`))));
  return box;
}
