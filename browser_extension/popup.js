const $ = (id) => document.getElementById(id);

(async () => {
  const s = await dsSettings();
  $("intercept").checked = s.intercept;
  $("intercept").addEventListener("change", (e) => chrome.storage.sync.set({ intercept: e.target.checked }));
  $("options").addEventListener("click", (e) => {
    e.preventDefault();
    chrome.runtime.openOptionsPage();
  });

  const check = await dsCheck();
  if (check.state === "ok") {
    $("dot").className = "dot ok";
    $("status").textContent = `Connected to Downstream ${check.reply.version}`;
  } else {
    $("dot").className = "dot bad";
    $("status").textContent = {
      down: "Downstream isn't running (downloads stay in the browser)",
      unpaired: "Not paired with Downstream: remove this extension and load the folder shown in " +
                "Downstream's Settings > Browser instead",
      impostor: "Something other than your Downstream is answering on its port, so nothing is sent to it. " +
                "Check the port in the extension's options",
    }[check.state];
    $("all").disabled = true;
  }
  $("version").textContent = `extension ${chrome.runtime.getManifest().version}`;

  $("all").addEventListener("click", async () => {
    $("all").disabled = true;
    $("msg").textContent = "Collecting links…";
    try {
      const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
      const count = await dsSendAllLinks(tab);
      $("msg").textContent = count ? `Sent ${count} links — pick the ones you want in Downstream.` : "No links found.";
    } catch (e) {
      $("msg").textContent = String(e.message || e);
    }
    $("all").disabled = false;
  });
})();
