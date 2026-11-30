# Downstream

A download manager for Windows 10/11. It splits each file across several parallel connections,
pauses and resumes (even after restarting the PC), and runs a queue with a scheduler. A browser
extension is in the works (see [Downloads from your browser](#downloads-from-your-browser)).

It comes as a single program file, `Downstream.exe`, which runs without Python: get the newest from
the [releases page](https://github.com/Emmanuel-grams/downstream/releases/latest), or build it into
`dist\` yourself. Or you can run it from source with Python, which uses only the standard library.

## Start it

**The .exe:** double-click `dist\Downstream.exe`. You can copy it anywhere, for example to
`C:\Program Files\Downstream`. It needs nothing else. To get a desktop shortcut, choose
**File > Add a shortcut to the desktop**, or tick the shortcut boxes in Settings > General (there is one
for the Start menu too). If you move the .exe later, tick them again so they point to the new place.

The first time, Windows may show "Windows protected your PC", because the file isn't signed by a
publisher. Click **More info**, then **Run anyway**. Some antivirus programs also distrust new
unsigned programs packed this way. If yours does, rebuild it from source (see below) or run it
with Python.

**From source:** you need Python 3.10 or newer from python.org, with "tcl/tk" ticked (it is by
default). It was built and tested on Python 3.12.

- Double-click **`Downstream.pyw`** (or `run.bat`). No console window appears.
- Or, from a terminal in this folder:

```powershell
python -m downstream
```

Passing links on the command line adds them. If Downstream is already open, the links go to that
copy (only one copy runs at a time):

```powershell
python -m downstream https://example.com/file.zip https://example.com/other.iso
```

`--minimized` starts it hidden in the notification area (or minimized to the taskbar if the tray
icon is turned off). That is what "Start Downstream when I sign in to Windows" uses. The same
options work with the .exe, for example `Downstream.exe https://example.com/file.zip`.

## The tray icon

Downstream puts an icon in the notification area, next to the clock. Closing the window with its
X hides Downstream there instead of quitting, so it keeps downloading. The first time, a note
tells you so.

- **Click** the icon to open the window.
- **Right-click** it for: Open Downstream, Add download, Pause all, Resume all, Start or stop the
  queue, and **Quit Downstream**.
- **Hover** over it to see what's downloading and how fast.
- **File > Quit** (Ctrl+Q) quits for real.

Windows 11 puts new tray icons behind the **^** arrow at first. To keep Downstream next to the
clock, drag its icon out onto the taskbar, or turn it on under Settings > Personalization >
Taskbar > Other system tray icons.

Settings > General has the switches: **Show Downstream in the notification area**, and **Closing
the window keeps Downstream running there**. With the tray icon off, closing the window quits, as
before.

The .exe and the source version share one download list and one set of settings, so you can
switch between them.

## Features

**Downloading**
- Up to 32 connections per file, with dynamic splitting: when a connection finishes its piece,
  the largest piece still in progress is split in two and the new half gets a fresh connection.
  Every connection stays busy until the end.
- Pause and resume, including after closing the app or a crash. Progress is saved every few
  seconds, and positions are never saved ahead of the data on disk.
- Before resuming, the server's size, ETag and Last-Modified are checked. If the file changed on
  the server, the download starts over instead of producing a corrupt file.
- Servers without range support, or with no stated size, fall back to a single connection.
- **FTP and FTPS** links (`ftp://…`, `ftps://…`) download the same way, with several connections and
  resuming when the server supports restarting at a byte. The login comes from the address
  (`ftp://user:password@host/…`), the download's own, or one saved for the site; otherwise it's
  anonymous. Plain FTP sends the login unencrypted, as FTP does; FTPS encrypts the login and the data,
  with the same certificate checks as https.
- Some servers limit connections per client (they answer 503, 429 or 403). Downstream notices this
  and carries on with fewer connections.
- Automatic retries with growing waits, honouring `Retry-After`. A connection that goes silent is
  dropped and reopened at the same byte: after 3 seconds while the others are still receiving, or
  10 seconds if they've all gone quiet (then it's more likely the network).
- Connections are kept open and reused. The next piece of a download, or the next file from the
  same server, skips setting up a new connection: two or three round trips each time, which adds up
  over a batch of small files or a distant server. The secure-connection setup is made once, not
  for every connection.
- Speed limits, both total and per download. They can be changed while downloading.
- **Speed by time of day** (Settings > Limits): for example 1 MB/s on weekdays from 9 AM to 5 PM,
  or no limit overnight. Rules can run through midnight; the first that covers the time wins over the
  usual limit, and the status bar shows "(by time of day)" while one applies.
- **Data cap** (Settings > Limits): stop after so many GB a day or a month. Once it's reached,
  running downloads go back to the queue and the queue waits for the next day or month; a download
  you resume yourself still goes. The status bar shows how much is used. It counts only what
  Downstream downloads, by Windows' clock.
- File names come from `Content-Disposition` (including UTF-8 names), redirects or the link.
  Names are made safe for Windows, and an existing file is never overwritten unless you choose
  that in Settings.
- Files always get an extension. When a link names no file (`.../d/aiij69viodlj`) or names a
  script (`download.php`), the extension comes from the type the server states. Failing that, it
  comes from the file's first bytes, which identify 7z, zip, rar, iso, exe, pdf, mp4, mkv, mp3
  and more.
- Every finished file is tagged as downloaded from the internet and scanned by your antivirus,
  as browsers do (see Security). If the antivirus removes it, the download is marked failed.
- **Check hashes:** select a finished download and press **Ctrl+H** (or right-click > Check
  MD5 / SHA-256, or the Check hashes button under the list). Downstream reads the file once and
  shows its MD5 and SHA-256, each with a Copy button. Paste the hash from the download page into
  the box below them and it says straight away whether the file matches. It works out which kind
  of hash you pasted from its length, takes it as the page wrote it (`SHA256: E3B0...`, the
  `sha256sum` format, or split into groups), and a hash already on the clipboard is filled in for
  you. SHA-1 and SHA-512 work too. A match is noted on the download ("Completed · checksum OK").
  **Tools > Check any file's MD5 / SHA-256** does the same for any file on the PC.
- A hash can also be given when adding a download (or later in Properties); the file is then
  checked as soon as it finishes. MD5 and SHA-1 catch damaged files but not deliberate tampering;
  use SHA-256 when a site offers it.
- Disk space is checked first, and again while downloading: a download stops with 256 MB still
  free, so it can't fill the disk. Partial files (`.dspart`) are sparse, so starting a large
  download doesn't stall the disk.
- Custom headers, cookies, referer, username and password, user agent, and proxy (Windows
  settings, none, or custom).
- **Saved logins:** tick **Remember this login for the site** when adding a download (under Show
  advanced options), or add one in **Settings > Logins**. A download from that site, or one of its
  subdomains, then uses it unless it has its own, and the Add download window fills it in. The
  password is encrypted for your Windows account, and is sent only to the download's own site.
- SOCKS5 proxies, such as Tor or an SSH tunnel: enter `socks5h://127.0.0.1:9050` as a custom proxy
  (with `user:password@` if it needs them). With `socks5h://` the proxy looks up each site's name,
  so nothing about the sites leaves through your own DNS; with `socks5://` Downstream looks names up
  itself. An address that isn't a SOCKS5 proxy, or a refused password, stops the download at once
  with a message saying so, rather than retrying.
- You can turn off TLS certificate checks to get past a site with a broken or expired
  certificate. They turn back on every time Downstream starts, so they can't stay off by
  accident.
- **Refresh address:** if a link expires, paste a new one into Properties. Progress is kept when
  it points to the same file.
- **Mirrors:** a download can have other addresses for the same file (in its Properties, one per
  line). New connections take turns among the addresses, so the file comes from several servers at
  once. A mirror that fails, or has a different file there (not the same size), is left out for the
  rest of that run, with a note in the download's log. Passwords, custom headers and cookies go only
  to the download's own site, never to a mirror on another site.
- **Metalink files** (`.meta4` or `.metalink`; File > Open a Metalink file): each file it lists is
  added with its mirrors and the strongest checksum it gives, and is checked when it finishes.
  Addresses other than web and FTP ones (such as magnet links) are passed over.

**Organising**
- A queue with a limit on how many downloads run at once, reordering (Ctrl+Up/Down), "Download
  now" and "Add to queue".
- **Several queues** (Tools > Queues): besides the main queue, add queues such as "Overnight" or
  "Big files". Each has its own downloads, its own number running at once (within the overall limit
  in Settings > Connection) and its own schedule, and starts and stops on its own. Choose the queue
  when adding a download, or later with Move to queue (in the Downloads menu and on the right-click
  menu); the sidebar then lists the queues, with their counts. Removing a queue moves its downloads
  to the main queue.
- Category folders (Video, Music, Documents, Compressed, Programs, Images, Other), a filter
  sidebar, search, and sortable columns.
- Batch add with patterns: `https://site.com/photo[001-120].jpg`, `disc[a-d].iso`,
  `part[0-100:10]`. You can also import or export links as text files.
- **Grab links from a page** (File menu, or Ctrl+G): give it a web page's address and it lists every
  file the page links to, including images, video and audio, with tick boxes for each type and a
  "containing" filter. It can also follow links to other pages on the same site, up to 3 levels
  deep (at most 200 pages). Pick the files you want, and they go to the Batch window with their
  page as the Referer. A login saved for the site is used to read its pages. It sees what's in the
  page's HTML: links a page builds with JavaScript can't be found this way.

**Convenience**
- A scheduler that starts or stops the queue at set times on chosen days. When everything is
  done, it can quit Downstream, sleep or shut down, with a 60-second countdown you can cancel.
  - Times can be on a 12-hour clock (with AM/PM) or a 24-hour one. By default it follows
    Windows' region settings. You can type them either way: `2:30 PM`, `2pm` or `14:30`.
  - It runs by Windows' own clock and time zone, shown live in Settings > Scheduler. A change of
    time zone (made by hand, or automatically on a laptop that travels) counts at once, without
    restarting Downstream. A start or stop time inside the hour skipped when summer time begins
    still happens. A time missed while the computer slept isn't caught up later.
- **Statistics** (Tools menu): how much was downloaded today, in the last 7 days, this month and
  since Downstream started counting, with how many downloads; a chart of each of the last 30 days
  (hover over a day for its figures, or show them as a table); and a summary of the list:
  finished, failed and waiting downloads, the average speed, and the sites most was downloaded from.
- **Preview while downloading:** right-click a video or music download that's still going and choose
  **Preview** to play what's arrived so far. Tick **Download in order** (on the same menu, or under
  Show advanced options when adding it) and it downloads from the start onwards, in small pieces taken
  in order, so the rest follows the playback instead of arriving in scattered pieces. The player opens
  the file through a hidden link next to it, removed once the player closes it; if a player won't let
  go of the file when the download finishes, Downstream waits for it before saving the file under its
  name. Only video and music: other files aren't marked as from the internet until they're complete.
- **When done:** each download can do something once it's finished: open the file, show it in its
  folder, move it to a folder (never over another file; if it can't be moved, it stays put and a
  notification says why), open it with a program you choose, or extract it. Set it under Show
  advanced options when adding a download, or later in its Properties.
- **Extracting archives:** zip and tar files (`.tar`, `.tar.gz`, `.tgz`, `.tar.bz2`, `.tar.xz`) can be
  extracted when they finish: one download at a time (When done > Extract it), or every one
  (Settings > Downloads, optionally deleting the archive after). Each goes into a new folder beside it,
  named after it. Entries that would land outside that folder, and links pointing out of it, are left
  out; the space needed is checked first; and the extracted files carry the archive's
  downloaded-from-the-internet mark, as with Windows Explorer. 7z and rar files, and zips with a
  password, need 7-Zip, which isn't part of Downstream yet.
- Clipboard watching: copy a link to a `.zip`, `.iso`, `.mp4` and so on, and Downstream offers to
  download it. The file types are editable in Settings.
- Notifications with Open and Show in folder, and an optional sound.
- Keeps the PC awake while downloads run.
- A tray icon: closing the window keeps Downstream running in the notification area (see above).
- Desktop and Start menu shortcuts, from Settings > General or the File menu.
- **Updates:** Settings > Updates (or Help > Check for updates…) looks for a new release on GitHub.
  **Update and restart** downloads it, checks its signature, puts it in place of the running .exe and
  restarts; downloads that were running carry on. Downstream also looks once a day by itself and says
  when there's something new (once per version); untick "Check for updates once a day" to stop that.
  Run from the source code, it shows what's new and you update with `git pull`.
- **Other languages (groundwork):** the main window's text, its menus and the tray menu can come from a
  translation table, but no translation ships yet. Once a table is in `downstream/locales`, Settings >
  General offers it, or follows Windows' own language. For translators, `python -m tools.strings` lists
  every text and checks a table; `DOWNSTREAM_LANGUAGE=pseudo` shows the interface in a made-up language,
  to spot text that isn't translatable yet. What's left is in `ROADMAP.md`.
- Two looks, each in dark or light, chosen under **View > Theme** or in Settings > Appearance:
  - **Modern** (the default):
    - Light in a violet-blue-cyan gradient drifts slowly behind the toolbar, along a bright line
      that flows faster while something is downloading.
    - The sidebar's highlight glides to the filter you pick, and its gradient flows slowly.
    - The download list and the details pane stand on the window as raised cards:
      - Each has rounded corners and a soft shadow, and its edge is lit from above.
      - A glint of the gradient travels round each card's edge, like the header's line catching the
        light.
      - While something is downloading, the whole edge lights up in the gradient, with a soft glow
        outside it and in. Its colours keep going round, and the glint goes round faster.
      - With animations off, the glint rests along the top.
      - The list's headings sit on a slightly raised band with a hairline under it.
      - A selected download is marked by a small gradient bar at the left end of its row.
      - The scroll bar appears only when there's something to scroll.
      - An empty list or details pane shows the logo, faded, above its message; an empty list says what
        to do, with a button that does it.
    - It's laid out to Windows' own design guidelines and the accessibility ones (WCAG 2.2 AA): text of at
      least 12 pixels that holds 4.5:1 against what it stands on, control outlines that hold 3:1, one
      colour for the main button of each window, and buttons in Windows' order. Settings lists its pages
      down the side, and every window fits a 1366 x 768 screen.
    - Menus fade and slide in, and fade out when they close.
      - Their highlight glides from item to item.
      - Items reveal the gradient near the pointer, and ripple when pressed.
      - A submenu's › steps out while the submenu is open.
      - In the menu bar, the open menu's title is underlined in the gradient, and the underline
        slides across as you move from menu to menu.
    - Buttons and the menu bar fade into and out of their hover look.
    - Buttons reveal the gradient as the pointer approaches. Near a toolbar button, the search
      box, a sidebar item or a button in the details pane, its edge lights up, brightest where
      the pointer is closest. On a button itself, a soft glow follows the pointer. The gradient repeats across
      the window, so each button shows a different part of it. Buttons in dialogs do this too.
    - Pressing gives feedback straight away:
      - The button sinks: it tightens a little, darkens, and its label drops a pixel.
      - Its whole edge flashes, and a ring of light spreads from exactly where you clicked.
      - On release it springs back.
      - The action runs a moment later, once the press has shown, so even a slow action, like
        opening Settings, never leaves a click looking unanswered.
      - A menu item you choose blinks once while its menu holds still, then the menu fades.
    - Buttons and controls tell you what's happening:
      - Click a button that can't be used just now, such as Pause with nothing selected, and it
        shakes its head and a tip says why.
      - Shortcuts show on the toolbar: Ctrl+N, Ctrl+B, Ctrl+R, Ctrl+P, Delete and Ctrl+, press the
        matching toolbar button as if you'd clicked it, or it shakes and says why if it can't be used.
        Ctrl+F makes the search box flash.
      - Labels that change, such as Start queue and Stop queue or Pause and Download again, fade
        from one to the other. A button that needs a different width grows or shrinks smoothly.
      - Actions that show nothing else, such as copying an address, say so in the status bar for a
        moment ("âœ“ Copied the address"). Notifications are kept for news.
      - In dialogs, the line under the chosen tab glides to the tab you pick, and a tick draws
        itself into a check box.
    - Everything moves to one set of timings, so the whole app moves alike.
    - Animations run at 60 frames a second. While something moves, Downstream asks Windows for
      finer timer ticks; it gives them back when the motion stops.
    - The progress bar eases to each new value, with a light sweeping along it while the
      download runs.
    - Buttons, fields and menus have rounded corners, and the title bar takes the window's colour
      on Windows 11.
    - A short startup animation plays when Downstream opens; click it or press a key to skip it.
      It doesn't play when Downstream starts hidden at sign-in.
    - The moving effects and the startup animation can each be turned off. The look stays; it just
      holds still.
  - **Legacy:** the original flat look. Switching between looks is instant and keeps your
    selection, filter and search.
- Notifications look the same in either look.
- The version is at the right end of the status bar. Click it, or use **Help > About**, for
  **Settings > About**: the version, the look in use, the Python and Windows versions, and where
  your settings and log file are kept. **Copy these details** puts all of that on the clipboard
  for a bug report.
- Dark title bars and sharp text on high-DPI screens. The menus are drawn in the theme's colours
  too, and work like Windows menus: submenus on hover, arrow keys, Enter, Esc and first letters.

## Downloads from your browser

The browser extension, which handed every download started in a browser over to Downstream, is work
in progress. It's out of the app for now, because installing it meant turning on Developer mode in
each browser. It comes back once it can be installed from the browsers' stores; the plan is in
`ROADMAP.md`. Its source stays in `browser_extension\`.

Until then, to get a link from the browser into Downstream:
- **Copy it.** With clipboard watching on (Settings > Downloads), copying a link to a `.zip`, `.iso`,
  `.mp4` and so on makes Downstream offer to download it. Right-click a link and choose **Copy link
  address**.
- **Paste it:** Ctrl+V in the list, or **Add URL** (Ctrl+N).
- **Several at once:** **Batch** (Ctrl+B) takes a list of links, or a pattern.
- **Everything on a page:** **File > Grab links from a page** (Ctrl+G) lists the files a page links
  to (see Organising).
- For a download that needs you to be signed in, click **Show advanced options** in the Add
  download window, and paste the site's cookies into **Cookies** and the page you came from into
  **Referer**.

If you loaded the extension into a browser before, remove it from the browser's extensions page.
Downstream no longer answers it, so that browser keeps its downloads. You can then delete
`%APPDATA%\Downstream\browser_extension`.

## Keyboard

| Keys | Action |
|---|---|
| Ctrl+N / Ctrl+B | Add a download / add several |
| Ctrl+G | Grab links from a page |
| Ctrl+V (in the list) | Add the copied link |
| Ctrl+R / Ctrl+P | Resume / pause the selection |
| Delete / Shift+Delete | Remove from the list / remove and delete the files |
| Enter / Alt+Enter | Open the file / Properties |
| Ctrl+H | Check the file's MD5 and SHA-256 |
| Ctrl+Up / Ctrl+Down | Move in the queue |
| Ctrl+F, Ctrl+A, Ctrl+C | Search, select all, copy the address |
| Ctrl+, / Ctrl+Q | Settings / quit |

## Where things are kept

`%APPDATA%\Downstream` holds:
- `settings.json`
- `downloads.json`, the list and resume positions. Addresses, cookies, passwords, errors and each
  download's log are encrypted for your Windows account.
- `usage.json`, how much was downloaded each day and how many downloads finished (about the last 13
  months), for the data cap and the statistics. No addresses or names.
- `pairing.key`, the key that guards the local API (keep it private)
- `downstream.log`

If you move the list to another PC or Windows account, the encrypted parts can't be read there.
Those downloads show "The saved address couldn't be read here"; use Refresh address to give them
their link again.

Set the `DOWNSTREAM_HOME` environment variable to keep them somewhere else, for example on a USB
stick.

If `settings.json` can't be read, it is kept as `settings.corrupt.json` and Downstream starts
with defaults, rather than overwriting your settings. A byte-order mark added by Notepad or
PowerShell is fine.

Unfinished downloads sit next to their final name as `name.ext.dspart`.

## Security and privacy

**Downloaded files**
- Every finished file goes through Windows' Attachment Manager, as in Chrome and Edge. It gets the
  "Mark of the Web" (`ZoneId=3`, the address it came from, any user name and password removed),
  and your antivirus is asked to scan it. With the mark, SmartScreen checks a downloaded program
  before it runs, and Office opens downloaded documents in Protected View. If the antivirus or
  security policy blocks the file, it's removed and the download is marked failed. Windows
  doesn't mark files from local addresses such as `localhost`, the same as in a browser.
- Invisible right-to-left characters are removed from file names. Otherwise a program named
  `photo` + (right-to-left mark) + `gpj.exe` would show in Explorer as `photoexe.jpg`. Folder
  separators and reserved names (`CON`, `NUL`, …) are removed too.

**What each server sees**
- Cookies keep the scope the browser gave them (domain, path, https-only). Each request,
  including the extra connections and every redirect, carries only the cookies the browser
  itself would send to that address. Cookies you type in apply to the download's own site only.
- Passwords and custom headers are sent only to the site you added. They are dropped if a
  redirect leads elsewhere, and come back only if it leads back.
- A redirect from `https` down to plain `http` is refused, so nothing (and no file) travels
  where it could be read or tampered with.
- The Referer header follows the browser's default rule: the full page address to the same site,
  only the site's name elsewhere, nothing from `https` to `http`.

**The local API (for second launches)**
- A second launch of Downstream hands its links to the one already running through a small API on
  the local port (Settings > Advanced).
- It listens only on `127.0.0.1`. Every request must carry a custom header, which a web page
  can't send without a CORS preflight, and Downstream refuses every preflight. It refuses any
  `Host` header other than its own (this blocks DNS rebinding), and, while the browser extension is
  out of the app, every request from a browser extension. This was checked in a real browser: a
  web page could not add a download.
- **The key:** Downstream makes a random key, `pairing.key`. Adding downloads and the other actions
  require it, so other programs and other Windows accounts on the same PC can't use the API.
- Before it hands over a link, a second launch asks the running Downstream to prove it holds the
  key (an HMAC of a random challenge, which doesn't reveal the key), so something else listening
  on the port gets no links and no key.

**Updates**
- An update is installed only if it's signed with Downstream's release key (Ed25519). The app carries
  the key's public half; the secret half stays on the releaser's PC, never on GitHub. Someone who got
  into the GitHub account, or between you and GitHub, could put up a file but not sign it.
- The signature covers the version, the size and the SHA-256 of `Downstream.exe`. The download must
  match all three, and its file version must be the one signed. So an older release can't be passed off
  as a newer one.
- The check asks `api.github.com` for the latest release, with `Downstream/<version>` as the only
  thing it says about itself. It goes through the proxy set for downloads, and always checks
  certificates, even when they're turned off for downloads.

**Saved data**
- Download addresses (which often contain one-time access codes), cookies, passwords, custom
  headers, errors and each download's log are encrypted with Windows DPAPI for your account. So
  is a proxy password in `settings.json`.
- DPAPI protects against other accounts and against someone reading the disk. It doesn't protect
  against malware running as you, which could read anything you can, including `pairing.key`.

**What can't be fixed here**
- `Downstream.exe` isn't code-signed. That needs a code-signing certificate, which is bought in a
  publisher's name. So Windows warns the first time, and nobody can check the file is the one you
  built.
- Security fixes in the Python runtime inside the .exe arrive with the next release built on a newer
  Python.

## Tests

```powershell
python -m unittest discover -s tests -t .
```

There are 299 tests. Most run against a local test server that imitates difficult servers: no
range support, no length, dropped connections, a cap on connections, throttling, connections that
go silent, redirects, `Content-Disposition`, files with no name, and files that change between
pause and resume. The security tests check:
- what reaches a second site after a redirect;
- cookie scope;
- refused https-to-http redirects;
- the Mark of the Web;
- pairing;
- encryption of saved data;
- the full-disk stop.

The menu tests open real menus on screen for a moment, to check the keyboard, submenus, clicks
and where menus open near the screen edge. They run twice: once on the legacy look's menus and once
on the modern look's. The look tests open the main window for a moment.
They switch it between the modern and legacy looks and check that nothing is lost and that the
legacy look's styles come back exactly. They also play the startup animation, and check the
feedback: disabled buttons saying why, shortcuts pressing their toolbar button, labels fading, tabs
gliding and ticks drawing in, all in the modern look only. And they check that the cards' light goes
round, lights the whole edge while a download runs, and goes back to the glint when it stops.

To try the app against that server by hand, run:

```powershell
python -m tests.fake_server
```

Then add `http://127.0.0.1:8765/file/50000000/big.bin?rate=2000000`.

## Building the .exe

```powershell
.\build_exe.bat
```

The result is `dist\Downstream.exe`, about 12 MB.

The first run creates a private `.build-venv` folder and installs PyInstaller into it, so your
main Python isn't touched. Later builds reuse it. The recipe is `downstream.spec`.

The build tools are pinned in `build-requirements.txt`: exact versions, each checked against its
SHA-256 (`pip --require-hashes`). A changed or tampered package can't slip into the .exe, and a
new PyInstaller release can't change the build without you knowing. To move to newer versions,
download them with `pip download pyinstaller` and replace the hashes in that file.

The icon in `assets\` and the extension's icons are drawn by `tools\make_icons.py`. The .exe
carries the extension only while it's part of the app (`BROWSER_EXTENSION` in
`downstream\integration\__init__.py`). Run it again
if you change the design.

## Making a release

Releases are what the update check finds. Once, make the release key:

```powershell
python -m tools.release keygen
```

It's kept in `%LOCALAPPDATA%\Downstream release\update-signing.key`, encrypted for your Windows account,
and it prints the public half, which goes in `PUBLIC_KEY` in `downstream\updates.py`. Keep a backup
(`python -m tools.release backup <file>` writes it out unencrypted, for a password manager or a USB
stick). Without it no update can be signed, and the copies already out there would have to be updated
by hand once, to a version with a new key.

Then, for each release: raise `VERSION` in `downstream\__init__.py`, build, sign and publish:

```powershell
.\build_exe.bat
```

```powershell
python -m tools.release sign
```

```powershell
python -m tools.release publish --notes-file notes.md
```

`sign` writes `dist\Downstream-update.json` (the version, size, SHA-256 and signature); `publish`
creates the GitHub release `v<VERSION>` with it and the .exe, using the GitHub CLI (`gh`).

## Limits

- HTTP, HTTPS, FTP and FTPS only: no SFTP, BitTorrent, or saving videos from streaming sites. FTP
  doesn't go through a custom proxy (a download that would is stopped, with a message, rather than
  sent around it).
- No browser extension for now (see [Downloads from your browser](#downloads-from-your-browser)).
  Links come in by copying, pasting or adding them, so a download that only exists after clicking a
  button, or that needs you signed in, takes a little more work.
- It is designed for Windows. It runs on macOS and Linux with Tk, but the Windows extras (tray
  icon, shortcuts, keep awake, shutdown, DPAPI, start at sign-in) do nothing there.
