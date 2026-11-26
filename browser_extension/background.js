try {
  importScripts("key.js"); // the pairing key; only Downstream's own copy of the extension has it
} catch (_) { /* not paired: Downstream won't be trusted until it's loaded from Downstream's folder */ }
importScripts("common.js");

function flash(text, color) {
  chrome.action.setBadgeBackgroundColor({ color });
  chrome.action.setBadgeText({ text });
  setTimeout(() => chrome.action.setBadgeText({ text: "" }), 4000);
}

// Say hello when the browser starts and when the extension is loaded, so Downstream can show
// this browser as connected in Settings > Browser (it recognises the browser by its process).
chrome.runtime.onStartup.addListener(() => dsHello());

chrome.runtime.onInstalled.addListener(() => {
  dsHello();
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({ id: "ds-link", title: "Download with Downstream", contexts: ["link"] });
    chrome.contextMenus.create({
      id: "ds-media", title: "Download this with Downstream", contexts: ["image", "video", "audio"],
    });
    chrome.contextMenus.create({ id: "ds-all", title: "Download links on this page with Downstream…", contexts: ["page"] });
  });
});

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  try {
    if (info.menuItemId === "ds-link") {
      await dsSend([info.linkUrl], info.pageUrl);
    } else if (info.menuItemId === "ds-media") {
      await dsSend([info.srcUrl], info.pageUrl);
    } else if (info.menuItemId === "ds-all") {
      if (!(await dsSendAllLinks(tab))) {
        flash("0", "#868e96");
        return;
      }
    }
    flash("✓", "#2f9e44");
  } catch (e) {
    console.warn("Downstream:", e);
    flash("!", "#e8590c");
  }
});

// Downloads we gave back to the browser after a failed hand-over; don't intercept them again.
const passThrough = new Set();

chrome.downloads.onCreated.addListener(async (item) => {
  const url = item.finalUrl || item.url;
  if (passThrough.delete(url)) return;
  const s = await dsSettings();
  if (!s.intercept) return;
  if (!/^https?:/i.test(url)) return; // blob:, data: and file: downloads stay in the browser
  if (item.state !== "in_progress" || item.byExtensionId === chrome.runtime.id) return;
  const size = item.totalBytes > 0 ? item.totalBytes : item.fileSize;
  if (s.minSizeKB > 0 && size > 0 && size < s.minSizeKB * 1024) return;
  const ext = (url.split(/[?#]/)[0].split("/").pop().split(".").slice(1).pop() || "").toLowerCase();
  const skip = s.skipExts.toLowerCase().split(/[\s,]+/).filter(Boolean);
  if (ext && skip.includes(ext)) return;
  if (!(await dsPing())) return; // Downstream isn't running: let the browser carry on

  try {
    await chrome.downloads.cancel(item.id);
    await chrome.downloads.erase({ id: item.id });
  } catch (_) {
    return; // it finished or vanished before we could take it
  }
  try {
    const name = (item.filename || "").split(/[\\/]/).pop();
    await dsSend([url], item.referrer, { filename: name, incognito: item.incognito });
    flash("✓", "#2f9e44");
  } catch (e) {
    console.warn("Downstream: hand-over failed, giving the download back to the browser", e);
    passThrough.add(url);
    chrome.downloads.download({ url });
    flash("!", "#e8590c");
  }
});
