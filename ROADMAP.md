# Roadmap

Plans that are agreed but not started, and work that's parked. Newest first.

## Waiting on you

Features left out of the 1.15–1.19 run because each needs something installed, a decision, or trying on real
sites. Rough sizes from the planning list.

- **Drag and drop** (links and files onto the window): Tk has no drop support of its own. Either a small
  package (tkinterdnd2, which brings a DLL) or Windows' OLE drop interface by hand; then trying it from Comet.
- **Video from web pages:** yt-dlp and ffmpeg (and Deno, which yt-dlp now wants for some sites). About 100 MB
  more, or a separate download, which ends the one-file design. Your call on how it's shipped.
  (Since 1.28 unprotected `.m3u8` streams are downloaded as they are, given their playlist's address: `engine/hls.py`,
  `engine/streams.py` and `engine/mp4.py`.)
- **7z and rar extraction:** 7-Zip (its command-line `7z.exe`, or the 7z.dll). Zip and tar already work.
- **Tk 9 and Python 3.14:** 1.25 is built with Python 3.13, the last with Tk 8.6 (security fixes until October 2029).
  Tk 9 draws and scales differently, so both looks need going over.
- **Screen readers:** Tk tells Windows' UI Automation nothing about its widgets, so Narrator and NVDA can't read the
  windows (notifications can be read aloud since 1.24.0). Doing it properly means a UI Automation provider for the
  list, the buttons and the fields, by hand, or another toolkit.
- **File-host pages** (the "wait 30 seconds, then download" sites): needs trying on real sites, one by one.

## Design

`design/film/` makes the README's film (`docs/film.webp`) from the app's own windows; `shoot.py` says how.

`design/icons/` holds the nine icon samples of November 2026 (`samples.html`, and each as an SVG) and the script
that draws them. The one chosen is number 4, Fold: `downstream/ui/logo.py` draws it in the app and
`tools/make_icons.py` in the icon files. The legacy look keeps the original logo in its window icon and About page.

## Other languages (groundwork in)

Since 1.19.0 the interface's text can come from translation tables, but no translation ships yet.

### Where it is now

- `downstream/i18n.py`: `tr()` looks text up in the chosen language's table and falls back to the English;
  `ntr()` picks plural forms by the language's rule (English, French, Slavic, Polish, Czech, East Asian);
  `N_()` marks text written down before a language is chosen. Values go in after the lookup, so a
  translation can reorder them.
- Tables are `downstream/locales/<code>.json`. `python -m tools.strings` writes `_template.json` with every
  text (184 so far), and reports for each table what's missing, what's no longer used, and any `{value}`
  that doesn't match the English. The tests run the same check.
- Settings > General gets a Language choice (Same as Windows, or a language) once there's a table besides
  English; it takes effect when Downstream starts again. The build carries every table.
- `DOWNSTREAM_LANGUAGE=pseudo` shows the interface in a made-up language: accented, a third longer and in
  brackets. Anything still in plain English hasn't been put through `tr()` yet, and a cramped layout shows.
- **Put through so far:** the main window: menu bar and every menu, toolbar (both looks), sidebar,
  column headings, statuses, status bar, details pane, the empty list, keyboard shortcuts, and the tray
  menu and tooltip. Category names show translated but stay English on disk, as folder names.

### Still to do

1. **The dialogs** (`ui/dialogs.py`, about 450 texts; `ui/stats.py`, `ui/widgets.py`), and the
   notifications and messages in `ui/main_window.py`.
2. **Dialogs that read their own labels back** (If the file exists, Proxy, the speed presets'
   "Unlimited", Look, Theme): they need to map by position or key instead, before their labels change.
3. **Engine messages shown to you** (errors in the Status column, the download log): they're English
   text made in the engine; give them a code and values, and translate where they're shown.
4. **Units and dates:** "MB/s", "2m 3s" and dates follow English; Windows' own formats could be used.
5. **A first translation,** by someone fluent, checked with the pseudo-language for layouts that overflow
   (German runs about a third longer than English).
6. Legacy look: translated text shows in both looks. Say if the legacy look should stay English.

## Browser extension (work in progress)

Taken out of the app in 1.15.0. Installing it meant turning on Developer mode and loading an unpacked
folder in each browser, which isn't fit for everyone. It comes back once it can be installed from the
browsers' stores.

Until then (since 1.22.0), Downstream takes downloads from extensions made for aria2, such as Aria2 Explorer, through
the part of aria2's JSON-RPC they use: `downstream/integration/aria2.py`, off until turned on in Settings > Browser.
Their author controls them, their setup has a few steps, and their cookies come without the scope the browser gave
them; our own extension does better on all three.

### Where it is now

- **One switch:** `BROWSER_EXTENSION` in `downstream/integration/__init__.py`, now `False`. Set it to
  `True` and everything below is back, and the build carries the extension again.
- **Parked, not deleted:**
  - The extension itself, in `browser_extension/` (Manifest V3). It catches downloads, adds the
    right-click entries and "Download links on this page", sends each link's cookies scoped as the
    browser would, works in private windows, and has an options page.
  - Its side of the local API: `/hello`, and `/add` with cookies (`integration/server.py`).
  - Pairing through `key.js`, written into Downstream's copy of the extension (`integration/pairing.py`).
  - Which browsers are installed and connected (`browsers.py`).
  - Settings > Browser and the per-browser setup window (`ui/dialogs.py`), the status bar's "Browser"
    item, the Tools and Help menu entries, and the tray's "Take downloads from browsers".
- **Still on:** the local API, which a second launch of Downstream uses to hand its links over, and
  `pairing.key`, which guards it. The local port moved to Settings > Connection.
- **Still tested:** the API's checks and the pairing code keep their tests; the window tests check that
  nothing of the extension shows while the switch is off.
- Requests from browser extensions get "turned off" replies, so a browser that still has the old
  extension keeps its own downloads.

### Before it comes back

1. **Pairing that doesn't live in the extension's files.** A store copy is the same for everyone, so it
   can't carry a key. Either the first time a browser connects, Downstream asks you to allow it (a short
   code to match), and the key is then kept in the extension's own storage; or native messaging (see the
   installer below), where the browser itself vouches for the extension.
2. **A lighter review:** ask for access to sites (needed for cookies) when setting up, not at install.
   Google says broad access at install is what slows reviews down.
3. **Keep the extension thin:** links and cookies in, everything else decided by Downstream. Every
   extension update is reviewed again, so the less it changes, the better.
4. **Publish:**
   - The Chrome Web Store (a one-time developer fee). Chrome, Brave, Comet, Opera and Vivaldi install from
     it. As of 2026 the first review takes about one to three weeks for an extension with this much
     access.
   - Microsoft Edge Add-ons (free; up to about seven business days). Edge can also install from the
     Chrome Web Store.
   - A privacy policy page: the extension handles links and cookies.
5. **Setup in Downstream:** Set up… opens the extension's store page; you add it, then allow it in
   Downstream. Loading it unpacked stays as a fallback.
6. **Optional: browsers offer it by themselves.** A registry entry naming the store extension makes Chrome
   ask "New extension added — turn it on?". Google documents it in the PC-wide registry, which needs admin
   rights, so it fits the installer. Check whether the per-user registry works too, and where Edge, Brave
   and Comet look.
7. **Later: Firefox,** through Mozilla's signing (free; unlisted works too). Its background script needs
   small changes.

Things to say again when it's back: an extension can't hand over downloads made by submitting a form
(POST); and downloads Downstream takes over skip the browser's own malware check (Safe Browsing), which
the Mark of the Web, SmartScreen and the antivirus scan cover.

## Installer rollout

Since 1.26.0 the portable `Downstream.exe` can install itself for one Windows account (README > Installing;
`downstream/install.py`): the folder build, Settings > Apps, the right-click options, `downstream://` links, the
taskbar list, and updates. Below is the whole plan as it was, for what's left of it.

### With a normal installer (per user, no admin rights needed)

Downstream installs itself ("Install on this PC") into `%LOCALAPPDATA%\Programs\Downstream`, with no
extra build tools. Done but for: the browser starting Downstream, the Send to entry, and Windows' own notifications.

- **Listed in Settings > Apps,** with a clean uninstall. The uninstall also removes the shortcuts, the
  registry entries and the browser hookup.
- **Faster, steadier startup:** a one-folder build instead of one file, so it no longer unpacks on every
  launch. That unpacking is also what makes antivirus rescan it and hold up the first start.
- **The browser can start Downstream when it's needed** (once the extension is back, see above). Register
  a native messaging host for Chrome, Edge, Brave, Comet and other Chromium browsers. A click on a
  download then launches Downstream if it's closed; the extension only worked while Downstream was
  running. It's also safer than the local network port and pairing key it used.
- **Explorer right-click options:**
  - "Check MD5 / SHA-256" on any file.
  - "Download with Downstream" on `.url` files and text files of links.
  - A Send to entry.

  (On Windows 11 these appear under "Show more options"; see MSIX below.)
- **`downstream://` links,** so a web page or another program can hand Downstream a download.
- **A taskbar jump list:** right-click the taskbar icon for Add download, Pause all, Resume all.
- **Updates** are in since 1.20.0, for the portable .exe too (GitHub releases, signed with Ed25519). An
  installed copy would update the same way, into its own folder.
- **Optional, Windows' own notifications:** they would appear in the notification center and respect Do
  Not Disturb. This changes how notifications look, so it must stay a choice. The current notification
  style stays the default.
- **A per-machine install** (to Program Files, with admin rights) would also protect the exe from being
  replaced by other programs.

### As an MSIX package (the Microsoft Store style)

Everything above, plus:

- **Windows 11's main right-click menu,** not under "Show more options".
- **Share target:** share a link from any app straight to Downstream.
- **Microsoft Store distribution.** Microsoft signs the app, so the "Windows protected your PC" warning
  goes away without buying a code-signing certificate. Updates come through the Store or App Installer.
- **Costs and limits:**
  - A one-time Store developer account.
  - Writes to AppData are redirected into the package.
  - It needs the one-folder build.

### What installing does not change

- **The "unknown publisher" warning.** It stays unless the exe is signed, through the Store or with a
  bought code-signing certificate.
- **The browser extension.** Each browser still needs it once; browsers don't let programs add unpacked
  extensions silently. If the extension were published on the Chrome Web Store, the installer could
  offer it to Chromium browsers for one-click approval, and it would update itself.
- **Admin rights.** Downloading for everyone, or while nobody is signed in, would need a Windows service.
  That's possible, but not recommended: it means more risk for little gain.

### Recommendation

Start with a per-user install plus native messaging and the Explorer options. Go for MSIX and the Store
only if getting rid of the SmartScreen warning matters.
