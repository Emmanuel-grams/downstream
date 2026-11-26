// Shared by the service worker, the popup and the options page.

const DS_DEFAULTS = {
  intercept: true,      // hand browser downloads over to Downstream
  port: 7311,           // Downstream's local port (Settings > Browser in the app)
  minSizeKB: 0,         // leave smaller downloads in the browser (0 = take everything)
  sendCookies: true,    // send the site's cookies so signed-in downloads keep working
  skipExts: "",         // file types to leave in the browser, e.g. "html json"
};

// The pairing key, from key.js, which Downstream writes into its own copy of this extension.
const DS_KEY = (typeof self !== "undefined" && typeof self.DS_KEY === "string") ? self.DS_KEY : "";

async function dsSettings() {
  return { ...DS_DEFAULTS, ...(await chrome.storage.sync.get(DS_DEFAULTS)) };
}

function dsHex(buffer) {
  return [...new Uint8Array(buffer)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

// HMAC-SHA256 of the challenge with the pairing key: only the real Downstream can produce it.
async function dsProof(nonce) {
  if (!/^[0-9a-f]{64}$/.test(DS_KEY)) return "";
  const raw = new Uint8Array(DS_KEY.match(/../g).map((h) => parseInt(h, 16)));
  const key = await crypto.subtle.importKey("raw", raw, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return dsHex(await crypto.subtle.sign("HMAC", key, new TextEncoder().encode("downstream-ping:" + nonce)));
}

async function dsRequest(path, body, withKey) {
  const { port } = await dsSettings();
  const headers = { "Content-Type": "application/json", "X-Downstream-Client": "extension" };
  if (withKey) headers["X-Downstream-Key"] = DS_KEY;
  const res = await fetch(`http://127.0.0.1:${port}${path}`, {
    method: body ? "POST" : "GET",
    headers,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    let detail = "";
    try { detail = (await res.json()).error || ""; } catch (_) { /* not JSON */ }
    throw new Error(`Downstream answered ${res.status}${detail ? ": " + detail : ""}`);
  }
  return res.json();
}

// Is the Downstream this extension belongs to listening? It must prove it holds the key before
// anything private (links, cookies, the key itself) is sent, so another program sitting on the
// port learns nothing. state: "ok", "down", "unpaired" (no key.js) or "impostor" (wrong proof).
async function dsCheck() {
  let reply;
  const nonce = dsHex(crypto.getRandomValues(new Uint8Array(16)));
  try {
    reply = await dsRequest(`/ping?nonce=${nonce}`, null, false);
  } catch (_) {
    return { state: "down" };
  }
  if (!reply || reply.app !== "Downstream") return { state: "down" };
  const want = await dsProof(nonce);
  if (!want) return { state: "unpaired", reply };
  if (reply.proof !== want) return { state: "impostor", reply };
  return { state: "ok", reply };
}

async function dsPing() {
  const check = await dsCheck();
  return check.state === "ok" ? check.reply : null;
}

// Only call after dsPing() succeeded: this sends the key.
async function dsApi(path, body) {
  return dsRequest(path, body, true);
}

// The site's cookies with their scope (domain, path, https-only), so Downstream sends each one
// only where the browser itself would.
async function dsCookies(url, incognito) {
  let cookies = [];
  try {
    // Private windows keep their own cookies; Chromium calls that store "1".
    cookies = incognito ? await chrome.cookies.getAll({ url, storeId: "1" }) : await chrome.cookies.getAll({ url });
  } catch (_) { /* no such store, or no permission */ }
  return cookies.map((c) => ({
    name: c.name, value: c.value, domain: c.domain, hostOnly: c.hostOnly, path: c.path, secure: c.secure,
  }));
}

async function dsSend(urls, referer, extra = {}) {
  if (!(await dsPing())) throw new Error("Downstream isn't running, or this extension isn't paired with it");
  const s = await dsSettings();
  const items = [];
  for (const url of urls.slice(0, 5000)) {
    const list = s.sendCookies ? await dsCookies(url, !!extra.incognito) : [];
    items.push({
      url,
      referer: referer || "",
      cookies: list.map((c) => `${c.name}=${c.value}`).join("; "),
      cookie_list: list,
      filename: extra.filename || "",
    });
  }
  return dsApi("/add", { items, batch: !!extra.batch });
}

// Tell Downstream this browser has the extension working (Settings > Browser shows it).
async function dsHello() {
  try {
    if (await dsPing()) await dsApi("/hello");
  } catch (_) { /* not running */ }
}

// Runs inside the page (via chrome.scripting) to list its links and media.
function dsCollectLinks() {
  const urls = new Set();
  for (const a of document.querySelectorAll("a[href]")) {
    if (/^https?:/i.test(a.href)) urls.add(a.href.split("#")[0]);
  }
  for (const m of document.querySelectorAll("video[src], audio[src], source[src]")) {
    if (/^https?:/i.test(m.src)) urls.add(m.src);
  }
  return [...urls];
}

async function dsSendAllLinks(tab) {
  const [{ result }] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: dsCollectLinks });
  if (!result || !result.length) return 0;
  await dsSend(result, tab.url, { batch: true });
  return result.length;
}
