const $ = (id) => document.getElementById(id);

(async () => {
  const s = await dsSettings();
  $("intercept").checked = s.intercept;
  $("sendCookies").checked = s.sendCookies;
  $("minSizeKB").value = s.minSizeKB;
  $("skipExts").value = s.skipExts;
  $("port").value = s.port;

  $("save").addEventListener("click", async () => {
    const port = parseInt($("port").value, 10);
    await chrome.storage.sync.set({
      intercept: $("intercept").checked,
      sendCookies: $("sendCookies").checked,
      minSizeKB: Math.max(0, parseInt($("minSizeKB").value, 10) || 0),
      skipExts: $("skipExts").value.trim(),
      port: port >= 1024 && port <= 65535 ? port : DS_DEFAULTS.port,
    });
    $("saved").textContent = "Saved";
    setTimeout(() => ($("saved").textContent = ""), 2000);
  });
})();
