# Roadmap

Plans that are agreed but not started, and work that's parked. Newest first.

## Modernized: what's left

Built on 2026-12-03: Modernized is the default look, legacy's controls and stillness with the modern look's layout (and the
layout planned for it: each group of settings on a card, the dialogs' buttons on a footer band) in the EG house style of
Keyrondo (the EG-Macros repository). The modern look stays retired behind `config.MODERN_LOOK`, its code kept "just in
case we ever want to bring it back" and kept working by the tests. Still to do:

- From Keyrondo, not yet: shortcut keys shown as small keycaps, and its choice of square, normal or round corners.
- Keyrondo's motion is in (`ui/motion.py`), but for two parts: a button's press glowing out (ttk has only two spare
  states left for its pictures, too few for a smooth fade) and smooth wheel scrolling of the downloads page (each
  frame would draw the page again).

## Waiting on you

Features left out of the 1.15–1.19 run because each needs something installed, a decision, or trying on real
sites. Rough sizes from the planning list.

- **Video from web pages:** yt-dlp and ffmpeg (and Deno, which yt-dlp now wants for some sites). About 100 MB
  more, or a separate download, which ends the one-file design. Your call on how it's shipped.
  (Since 1.28 unprotected `.m3u8` streams are downloaded as they are, given their playlist's address: `engine/hls.py`,
  `engine/streams.py` and `engine/mp4.py`.)
- **Tk 9 and Python 3.14:** 1.25 is built with Python 3.13, the last with Tk 8.6 (security fixes until October 2029).
  Tk 9 draws and scales differently, so both looks need going over.
- **Screen readers, further:** since 1.30 the controls are annotated (`ui/reader.py`), which is checked through UI Automation but not
  by someone who uses a screen reader. Reading fields letter by letter, and lists as tables, would need a provider of our own.
- **winget:** 1.31.0 is proposed to microsoft/winget-pkgs (pull request 494958), waiting for its checks, Microsoft's
  reviewers and the Contributor License Agreement. Later versions are an update to the same package, from `packaging/winget`.
- **BitTorrent** and **remote control** (from a phone or another PC) were left out on purpose.
- **File-host pages** (the "wait 30 seconds, then download" sites): needs trying on real sites, one by one.

## Design

`design/film/` makes the README's film (`docs/film.webp`) from the app's own windows; `shoot.py` says how.

`design/icons/` holds the nine icon samples of November 2026 (`samples.html`, and each as an SVG) and the script
that draws them; the first logo chosen from them was number 4, Fold. In December 2026 came two rounds in the EG apps'
icon style (`make_eg_samples.py`: `eg-samples.html`, then `eg-river-samples.html` with the download in it), and the
logo is now round two's number 5, Level: `downstream/ui/logo.py` draws it in the app and `tools/make_icons.py` in the
icon files. The legacy look keeps the original logo in its window icon and About page.

## Other languages

Since 1.30 every window can be in another language, and Spanish ships.

### Where it is now

- `downstream/i18n.py`: `tr()` looks text up in the chosen language's table and falls back to the English;
  `ntr()` picks plural forms by the language's rule (English, French, Slavic, Polish, Czech, East Asian);
  `N_()` marks text written down before a language is chosen. Values go in after the lookup, so a
  translation can reorder them.
- Tables are `downstream/locales/<code>.json`. `python -m tools.strings` writes `_template.json` with every
  text, and reports for each table what's missing, what's no longer used, and any `{value}`
  that doesn't match the English. The tests run the same check.
- Settings > Appearance has a Language choice (Same as Windows, or a language). The build carries every table.
- `ui/wording.py` looks up the windows' texts that are in plain English in the code, on their way to the screen (`i18n.auto`).
  The code keeps the English, and so do the variables behind lists to choose from. Texts that are put together
  (`f"{n} downloads added"`) are in the tables as `"{0} downloads added"`.
- `DOWNSTREAM_LANGUAGE=pseudo` shows the interface in a made-up language: accented, a third longer and in
  brackets. Anything still in plain English hasn't been put through `tr()` yet, and a cramped layout shows.
- Category names show translated but stay English on disk, as folder names. The log stays English.

### Still to do

1. **A native speaker's check of the Spanish.**
2. **Plurals in the plain texts** are the English one with an "s": Spanish gets by with that, other languages need `ntr()`.
3. **Units:** "MB/s" and "2m 3s" follow English.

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
