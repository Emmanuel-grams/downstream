# Downstream

A download manager for Windows 10/11. It splits each file across several parallel connections,
pauses and resumes (even after restarting the PC), and runs a queue with a scheduler. It can take over
your browser's downloads (see [Downloads from your browser](#downloads-from-your-browser)).

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/film-still.webp">
    <img src="docs/film.webp" width="880" alt="A half-minute film of Downstream: pasting a link, which is checked before it starts; the downloads page, with a picture of each download, as a file arrives over eight connections and the next one starts; choosing a stream's quality; hiding your address; and its modern and legacy looks, dark and light.">
  </picture>
  <br>
  <sub>Downstream's own windows, with sample downloads.</sub>
</p>

It comes as a single portable program file, `Downstream.exe`, or with an installer, `Downstream-Setup.exe`. Neither needs
Python. Get the newest from the [releases page](https://github.com/Emmanuel-grams/downstream/releases/latest), or build
them into `dist\` yourself. Or you can run it from source with Python, which uses only the standard library.

## Start it

**The .exe:** double-click `dist\Downstream.exe`. You can copy it anywhere, for example to
`C:\Program Files\Downstream`. It needs nothing else. To get a desktop shortcut, choose
**File > Add a shortcut to the desktop**, or tick the shortcut boxes in Settings > General (there is one
for the Start menu too). If you move the .exe later, tick them again so they point to the new place.

The first time, Windows may show "Windows protected your PC", because the file isn't signed by a
publisher. Click **More info**, then **Run anyway**. Some antivirus programs also distrust new
unsigned programs packed this way. If yours does, rebuild it from source (see below) or run it
with Python.

### Installing

Two files are on the releases page. **`Downstream.exe`** is portable: it runs from anywhere and needs no installing.
**`Downstream-Setup.exe`** (a little bigger) installs it for your Windows account, without admin rights or anything to
download, into `%LOCALAPPDATA%\Programs\Downstream` or a folder you choose. Both use the same settings, list and
downloads, so you can go from one to the other.
- It starts faster: the portable file unpacks itself at every start.
- It starts when you sign in to Windows, waiting in the notification area for your browser and the queue's schedules.
  Untick that in Setup, or later in Settings > General. (The portable copy only does so once it's ticked there.)
- It's in Settings > Apps, to uninstall, and in the Start menu. Uninstalling keeps your settings and list unless you
  tick the box to delete them, and never touches what you've downloaded.
- Right-clicking a file offers **Check MD5 / SHA-256**, and a `.url`, `.txt` or Metalink file **Download with
  Downstream** (on Windows 11 under "Show more options").
- `downstream://add?url=…` links open the Add window. A web page can offer one, so it always asks: nothing starts by
  itself, and only web and FTP addresses are taken.
- Right-clicking its taskbar icon offers Add download, Pause all and Resume all.
- An update is a newer Setup, signed and checked like the portable one, which takes the old version's place once that has
  quit. If the new one doesn't start, the old one stays.

**Help > Installed copy** changes these, uninstalls it, or moves it to another folder: Downstream closes, and opens again
from there. (Running Setup and choosing another folder does the same.) A folder on another drive is set so that only your
account and administrators can change what's in it. Program Files isn't offered, as it needs admin rights.
`Downstream-Setup.exe --install --quiet [--at FOLDER]` and `Downstream.exe --uninstall --quiet` ask nothing.

**From source:** you need Python 3.11.4 or newer from python.org, with "tcl/tk" ticked (it is by
default). It's built and tested on Python 3.13.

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
- **Automatic connections** (the default): Downstream works out how many each download should have.
  - It starts with a number that suits the file, whether the server can send parts of it, how fast your
    internet connection has been lately, and what suited the same server earlier. The Add window says
    what it recommends.
  - While downloading, it tries a few more and keeps them if everything gets faster. If not, it goes back,
    and sees whether fewer do as well. It tries again now and then, and at once when your speed changes.
  - Several downloads at once take turns, and only what makes all of them together faster counts, so they
    don't outbid each other.
  - When a site refuses a connection, it settles for what the site allows and remembers that for a while.
    If a site turns the whole download away, the next tries use fewer connections, then one.
  - Or choose the number yourself, from 1 to 32: for every download in Settings > Connection, or for one in
    the Add window or its Properties, even while it downloads.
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
- While a download waits to try again, the list and the details pane say why ("Retrying in 8s · The site
  is busy or limits downloads (503)"), with what may help. Some failures offer **Open in browser**.
- A web page sent instead of the file (a sign-in page, or "this link has expired") is recognised: the
  download stops and says so, rather than saving the page, and what's already downloaded is kept.
- A site that can't resume and hangs up midway is asked again for the whole file without a byte range, as a
  browser asks: some servers answer a range with its first byte and stop there.
- Before pausing such a download, stopping its queue, quitting or updating would lose what it has, Downstream
  asks, and can pause just the others. (A schedule, a data cap or Windows shutting down stops it all the same.)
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
- **Checksums by themselves:** many sites put a file's SHA-256 beside it (`file.iso.sha256`, or a `SHA256SUMS` in its folder).
  For files of 1 MB and more over https, Downstream looks for it, and checks the file with it (Settings > Downloads). It comes
  from the same site as the file, so it catches damage, not a site that's been taken over.
- A hash can also be given when adding a download (or later in Properties); the file is then
  checked as soon as it finishes. MD5 and SHA-1 catch damaged files but not deliberate tampering;
  use SHA-256 when a site offers it.
- Disk space is checked first, and again while downloading: a download stops with 256 MB still
  free, so it can't fill the disk. Partial files (`.dspart`) are sparse and nothing is written to
  reserve their space, so a large download starts at once and is written to the drive once.
- Custom headers, cookies, referer, username and password, user agent, and proxy (Windows
  settings, none, or custom).
- **Saved logins:** tick **Remember this login for the site** when adding a download (under Show
  advanced options), or add one in **Settings > Logins**. A download from that site, or one of its
  subdomains, then uses it unless it has its own, and the Add download window fills it in. It's
  encrypted for your Windows account, and sent only to the download's own site, and only encrypted (https,
  ftps) unless you allow that login to be sent otherwise.
- **Signing in:** besides the usual kind, sites that use Digest, and work sites that use Windows sign-in (NTLM or Negotiate:
  type the user as `DOMAIN\user`). Cookies can also come from a `cookies.txt` file (**Cookies from a file…**, under Show advanced
  options): only the ones for the download's own site are taken.
- **Priority** (a download's right-click menu): high ones start before the others and leave those only what they don't use, low
  ones come last.
- **Trying failed ones again** by themselves (Settings > Automatic): after 15 minutes to 12 hours, where the site was busy or
  out of reach. Off unless you choose it.
- **Slowing down meanwhile** (Settings > Limits): no faster than a speed you choose while something is full screen, or while other
  programs on this PC download.
- SOCKS5 proxies, such as Tor or an SSH tunnel: enter `socks5h://127.0.0.1:9050` as a custom proxy
  (with `user:password@` if it needs them). With `socks5h://` the proxy looks up each site's name,
  so nothing about the sites leaves through your own DNS; with `socks5://` Downstream looks names up
  itself. An address that isn't a SOCKS5 proxy, or a refused password, stops the download at once
  with a message saying so, rather than retrying.
- Servers' certificates are checked against the ones Windows trusts. Expired ones left in Windows' stores are
  ignored, so they can't fail a site whose own certificate is fine.
- A site whose certificate really is broken can be trusted for one download (in its Properties), until
  Downstream closes. Saved logins aren't sent then. It can't be turned off for everything.
- Links that start with `http://` are tried over https first (Settings > Advanced). If the site has no https,
  the details pane says "not encrypted".
- **SFTP** (`sftp://user@host/path`), through Windows' own OpenSSH Client, so it's kept up to date with Windows and adds
  nothing to the download: several connections, pausing and resuming, a password or a key file (a saved login's, or
  in the download's Properties), and your usual SSH keys and agent. `/~/` at the start of the path is your own
  folder there.
  - The server's identity is checked. The first time, and if it ever changes, the download stops before signing in,
    and **Check identity…** shows its fingerprint to compare and agree to.
  - It goes through Tor, a SOCKS5 proxy or your VPN's connection like other downloads. Your own SSH settings
    (`~/.ssh/config`) aren't used.
- **Streams** (`.m3u8` and `.mpd`, the playlists many sites' players use): paste the playlist's address. The Add window shows how long it
  is and lets you choose the quality, with about how large each is; otherwise the best is taken. The pieces are downloaded
  several at once and joined as they come, so it pauses, resumes and previews like any video.
  - The result is an ordinary file: `.mp4` for newer streams (with the sound put in, where that's a separate playlist),
    `.ts` for older ones, or `.m4a`, `.aac` or `.mp3` for sound alone. Nothing is converted, so no quality is lost, and no other
    program is needed.
  - Protected streams are refused before anything is downloaded, whatever the protection, and so are live ones that haven't
    ended. Downstream doesn't decrypt anything. Sites that don't allow downloading their videos (YouTube, Twitch, Netflix
    and the like) are refused too.
  - Where a stream has several **sounds** (languages, say) or **subtitles**, the Add window lets you choose. Subtitles are saved
    beside it as `.srt` files, which every player reads.
  - **Only the playlist itself** in the Quality list saves the `.m3u8` or `.mpd`.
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
- **The downloads page** (the usual view since 1.31): what's downloading now is at the top, with a graph of the last minutes' speed,
  the speed now and at its best, and what's come in today. Below it the downloads are in sections, as game stores' download pages
  have them: Downloading, Up next, Scheduled, Paused, Failed and Completed. Each row has a picture, its name and size, what it's
  doing, and a button for what comes next: pause, start now, resume, try again, or open. The picture is the finished file's own
  (Windows' thumbnail of a picture, video, song or document, or a program's icon), or else the one the page it came from shows when it's
  shared, or a podcast's artwork; without one, it's a tile in its category's colour. Drag a row in Up next
  by its handle to put it elsewhere in the queue; right-click a row for everything else, or use the keys as in the list.
  The banner and each section stand on the page as panels, with room between them rather than lines; a row you click is
  highlighted, and the keyboard's outline shows round it once you move with the keys. **View > Show downloads as** switches to the list with columns and the details pane, as before.
- **Undo a removal** (Ctrl+Z, or Downloads > Undo): what's removed from the list can be put back for 10 minutes, and goes on
  from where it was. Its unfinished part is kept that long, then deleted. Deleted files go to the Recycle Bin (Settings >
  Downloads).
- **Retry all failed** (Ctrl+Shift+R): every failed download is tried again as soon as there's room, whether or not its queue
  is running.
- **Start at a set time:** a download can start by itself at a time up to a week away (Later… when adding it, or its
  right-click menu), whether or not its queue is running. If the time passes while Downstream is closed or the PC asleep, it
  stays paused and says so.
- **Rules for sites** (Settings > Sites and logins): a site's own folder, number of connections, speed limit, queue, and how
  many of its downloads run at the same time. They cover its subdomains too; the closest rule counts. The Add window fills
  them in, to see and change.
- **Drag and drop:** links, `.url` shortcuts, text files of links and Metalink files dropped on the window are added. Rows
  can be dragged to another place in the queue (while the list is in queue order).
- **Waiting meanwhile** (Settings > Limits): the queues can wait while the internet connection is metered, or while this PC
  runs on a battery that's down to a level you choose. They go on by themselves afterwards. A download you resume yourself
  goes all the same, and one that would have to start over isn't stopped.
- **Backups** (File > Back up): the settings and the download list in one file. One kind is for this Windows account only:
  everything, logins too, encrypted so that nobody else can read it. The other is for another PC: plain text, without logins,
  cookies, folders or the proxy. Restoring adds what isn't in the list, the unfinished ones paused.
- **Feeds** (Tools > Feeds): podcasts and other RSS and Atom feeds. What comes out from then on goes to a queue you choose, or you're
  only told of it. Each has its own folder, how often it's looked at, and words its titles must have (or not). What's in it already
  can be picked from the list. Feeds' addresses are saved encrypted: they often carry a key of yours.
- **A folder for links** (Settings > Automatic): the links in `.url`, text and Metalink files put in a folder you choose go to the
  queue, and the files to its `Added` folder. Off unless you turn it on.
- **Tags and notes:** words of your own on a download (right-click > Tags, or Properties > Notes), which the sidebar lists, and a note.
  The search finds both, and both can be columns of the list.
- **Changing several at once:** select some and press Alt+Enter: queue, priority, connections, speed limit, folder, what happens when
  they're done, tags. What you don't choose stays as it is in each.
- **History** (Tools > History, Ctrl+Shift+H): what finished, also once it's left the list. Search it, download something again, or
  export it for a spreadsheet. It's kept on this PC, encrypted for your Windows account, and can be cleared or turned off in its window;
  nothing is kept while requests are private.
- A queue with a limit on how many downloads run at once, reordering (Ctrl+Up/Down), "Download
  now" and "Add to queue".
- The queue is stopped when Downstream opens: downloads that were running wait in it, with a note saying so, until you
  start it (or the scheduler does). Settings > Scheduler can have it start by itself instead.
- **Several queues** (Tools > Queues): besides the main queue, add queues such as "Overnight" or
  "Big files". Each has its own downloads, its own number running at once (within the overall limit
  in Settings > Connection) and its own schedule, and starts and stops on its own. Choose the queue
  when adding a download, or later with Move to queue (in the Downloads menu and on the right-click
  menu); the sidebar then lists the queues, with their counts. Removing a queue moves its downloads
  to the main queue.
- Category folders (Video, Music, Documents, Compressed, Programs, Images, Other), a filter
  sidebar, search, and sortable columns. **Categories** (Settings > Downloads) changes their file types and folders, and adds
  your own. Inside those, downloads can be sorted by site or month too.
- Batch add with patterns: `https://site.com/photo[001-120].jpg`, `disc[a-d].iso`,
  `part[0-100:10]`. You can also import or export links as text files.
- **Grab links from a page** (File menu, or Ctrl+G): give it a web page's address and it lists every
  file the page links to, including images, video and audio, with tick boxes for each type and a
  "containing" filter. It can also follow links to other pages on the same site, up to 3 levels
  deep (at most 200 pages). Pick the files you want, and they go to the Batch window with their
  page as the Referer. A login saved for the site is used to read its pages. It sees what's in the
  page's HTML: links a page builds with JavaScript can't be found this way.

**Making it your own** (in either look)
- **Colours** (Settings > Appearance): seven sets, Windows' accent colour, or any colour. Text stays readable with every one.
  Notifications keep theirs. The app's icon takes the colours too (unless you turn that off): in the window and on the taskbar,
  in the notification area, on its shortcuts and taskbar pin, in Settings > Apps, and inside Downstream. The program files
  themselves keep the usual icon.
- **The window** (Settings > Window, and the View menu): how tall the rows are, which columns the list has (also by
  right-clicking its headings; Site, Category, Queue, Folder and Finished are there to add), which buttons the toolbar has and
  whether they have captions, the sidebar, its categories and numbers, the status bar and what's in it, progress in the
  window's title, what's shown first, and what double-clicking, minimizing and the tray icon do.
- **Keyboard shortcuts** (Help > Keyboard shortcuts): change any of them, or turn it off.
- **Notifications** (Settings > General): which corner they appear in, their sounds (Windows', a .wav file, or none, for
  finished and failed downloads each), and none while something is full screen.
- **Numbers** (Settings > Appearance): speeds in bytes or bits, sizes by 1024 or 1000.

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
- **Extracting archives:** zip, 7z, rar and tar files (`.tar`, `.tar.gz`, `.tgz`, `.tar.bz2`, `.tar.xz`) can be
  extracted when they finish: one download at a time (When done > Extract it), or every one
  (Settings > Downloads, optionally deleting the archive after). Each goes into a new folder beside it,
  named after it. Entries that would land outside that folder, and links pointing out of it, are left
  out; the space needed is checked first; and the extracted files carry the archive's
  downloaded-from-the-internet mark, as with Windows Explorer. 7z and rar are read with the library that's part of Windows 11
  (and later Windows 10), in a process of its own. Ones with a password, and rar files in several parts, stay as they are.
- **Testing archives** (Settings > Downloads): finished archives can be read through, and you're told of damaged ones. (Files that
  are in a rar without being compressed can't be checked this way.)
- Clipboard watching: copy a link to a `.zip`, `.iso`, `.mp4` and so on, and Downstream offers to
  download it. The file types are editable in Settings.
- Notifications with Open and Show in folder, and an optional sound.
- Keeps the PC awake while downloads run.
- **A drop window** (View > Drop window): small, above the others and wherever you drag it. Drop links on it, see how far the downloads
  are, click it to open Downstream. It hides while something is full screen.
- **Keys for any program** (Help > Keyboard shortcuts): add the link you copied from wherever you are. None unless you choose some.
- **A bookmark** that sends the page you're on to Downstream, in any browser (Settings > Browser; with the installed copy).
- **From the command line:** `Downstream.exe <links> --start queue --folder D:\Isos --queue Overnight --start-at 23:30 --priority high
  --limit 2MB --tag work` adds them without the Add window (`--help` lists everything), and `--start-queue` and `--stop-queue` do that.
  A web page's link can't give any of these.
- A tray icon: closing the window keeps Downstream running in the notification area (see above).
- Desktop and Start menu shortcuts, from Settings > General or the File menu.
- **Updates:** Settings > Updates (or Help > Check for updates…) looks for a new release on GitHub.
  **Update and restart** downloads it, checks its signature, puts it in place of the running copy and
  restarts. Downstream also looks once a day by itself and says
  when there's something new (once per version); untick "Check for updates once a day" to stop that.
  Run from the source code, it shows what's new and you update with `git pull`.
- **Other languages:** English and Spanish, as Windows is or as chosen in Settings > Appearance. The Spanish was made without a
  native speaker's check: corrections are welcome. A language is one file in `downstream/locales`; `python -m tools.strings` lists
  every text and checks a table, and `DOWNSTREAM_LANGUAGE=pseudo` shows the windows in a made-up language. (The log stays English.)
- Two looks, each in dark or light (or as Windows is), chosen under **View > Theme** or in Settings > Appearance:
  - **Modern** (the default):
    - Light in a violet-blue-cyan gradient drifts slowly behind the toolbar, along a bright line
      that flows faster while something is downloading.
    - On the downloads page the banner and the sections are raised panels. Light in the gradient drifts across
      the banner, soft, as if out of focus behind the words: slowly while nothing downloads, and faster the faster
      the downloads go (on a log scale, so going from 100 KB/s to 1 MB/s shows as plainly as 1 MB/s to 10 MB/s).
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
      down the side, with a search over them, and every window fits a 1366 x 768 screen.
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
        moment ("✓ Copied the address"). Notifications are kept for news.
      - In dialogs, the line under the chosen tab glides to the tab you pick, and a tick draws
        itself into a check box.
    - Everything moves to one set of timings, so the whole app moves alike.
    - Movements run at the screen's own pace, up to 120 frames a second, and the drifting light at 60 while
      something else moves and 30 at rest (less while another window is in use, and not at all unseen). While
      something moves, Downstream asks Windows for finer timer ticks; it gives them back when the motion stops.
    - The progress bar eases to each new value, with a light sweeping along it while the
      download runs.
    - Buttons, fields and menus have rounded corners, and the title bar takes the window's colour
      on Windows 11.
    - A short startup animation plays when Downstream opens; click it or press a key to skip it.
      It doesn't play when Downstream starts hidden at sign-in.
    - The moving effects and the startup animation can each be turned off. The look stays; it just
      holds still.
  - **Legacy:** the original flat look: square, quiet and still, in its own colours and smaller type. Its windows are
    laid out as the modern look's are, so everything is in the same place in both.
  - Switching between looks is instant and keeps your selection, filter and search.
- Notifications look the same in either look.
- The version is at the right end of the status bar. Click it, or use **Help > About**, for
  **Settings > About**: the version, the look in use, the Python and Windows versions, and where
  your settings and log file are kept. **Copy these details** puts all of that on the clipboard
  for a bug report.
- Dark title bars and sharp text on high-DPI screens. The menus are drawn in the theme's colours
  too, and work like Windows menus: submenus on hover, arrow keys, Enter, Esc and first letters.

## Downloads from your browser

**With an extension.** Downstream understands extensions made for aria2, another download program, such as
[Aria2 Explorer](https://chromewebstore.google.com/detail/aria2-explorer/mpkodccbngfoacfalldjimigbofkhgjn)
for Chrome, Edge, Comet and other Chromium browsers. It isn't part of Downstream, and like any extension
that catches downloads it can see the sites you visit and their cookies. Settings > Browser has the steps:
1. Tick **Accept downloads from the extension**, and add the extension to the browser.
2. In the extension's options, put Downstream's **RPC URL** and **Secret Key** in the first entry of its
   Download Engine List.
3. Set the download size it catches to 0 MB (it starts at 100), and press Save there.
4. **Try it** opens a small test file in your browser, and Settings says whether the extension handed it
   over, and what to check if it didn't.

If Downstream isn't running, the extension lets the browser download the file itself. It passes on the
address, so a download made by submitting a form, or a link that works only once, can fail; files a page
makes by itself stay in the browser.

Downstream's own extension is work in progress: it's out of the app until it can be installed from the
browsers' stores, as installing it meant turning on Developer mode in each browser. The plan is in
`ROADMAP.md`, and its source in `browser_extension\`.

**Without an extension:**
- **A bookmark** (Settings > Browser > Or use a bookmark…): one click sends the page you're on, or the file it shows.
- **Copy it.** With clipboard watching on (Settings > Automatic), copying a link to a `.zip`, `.iso`,
  `.mp4` and so on makes Downstream offer to download it. Right-click a link and choose **Copy link
  address**.
- **Paste it:** Ctrl+V in the list, or **Add URL** (Ctrl+N).
- **Several at once:** **Batch** (Ctrl+B) takes a list of links, or a pattern.
- **Everything on a page:** **File > Grab links from a page** (Ctrl+G) lists the files a page links
  to (see Organising).
- For a download that needs you to be signed in, click **Show advanced options** in the Add
  download window, and paste the site's cookies into **Cookies** and the page you came from into
  **Referer**.

If you loaded Downstream's own extension into a browser before, remove it from the browser's extensions page.
Downstream no longer answers it, so that browser keeps its downloads. You can then delete
`%APPDATA%\Downstream\browser_extension`.

## Accessibility

Settings > Accessibility (or View > Accessibility) has these, for both looks and both themes. They apply at
once.

- **Size of text and buttons:** 100%, 110%, 125% or 150%, as far as your screen has room for every window.
- **Contrast:** higher (7:1 for text, and edges around everything), standard, or the same as Windows: higher
  while one of its contrast themes is on.
- **Blue and orange instead of green and red**, which common kinds of colour blindness confuse.
- **Underline links.**
- **Reduce movement:** no fades, moving colours or startup animation. The same as Windows' "Animation
  effects" unless you choose.
- **A thick outline around what the keyboard is on,** check boxes and links included.
- **Notifications** can stay for 10 or 20 seconds or until you close them (Esc in the main window), and be
  **read aloud** with Windows' own voice.

- **Screen readers:** while Narrator, NVDA or JAWS runs, Downstream tells Windows what each control is, what it's called and what state
  it's in, and where the keyboard is: lists row by row, menus item by item, notifications. The sidebar's filters are in View > Only,
  and everything can be reached with the keyboard.
- **Read aloud what the keyboard is on,** with Windows' own voice, without a screen reader.

What's told to Windows is checked through its accessibility interface, which screen readers use; it hasn't been tried by someone who
relies on one. Reading a text field letter by letter isn't supported.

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
| Ctrl+Shift+H | History |
| Ctrl+Up / Ctrl+Down | Move in the queue |
| Ctrl+F, Ctrl+A, Ctrl+C | Search, select all, copy the address |
| Esc | Close the notifications |
| Ctrl+, / Ctrl+Q | Settings / quit |

## Where things are kept

`%APPDATA%\Downstream` holds:
- `settings.json`
- `known_hosts`, the SFTP servers whose identity you've agreed to.
- `downloads.json`, the list and resume positions. Addresses, cookies, passwords, errors and each
  download's log are encrypted for your Windows account. It also holds the fastest your internet connection
  has been lately, for automatic connections. (What suits each server is only remembered until you quit.)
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

**Hiding your IP address** (Settings > Privacy)
- A site sees the address a connection comes from, so it takes a computer in between to hide yours. Downstream has
  none of its own. It can send every download, and its own update check, through:
  - **Tor:** Tor Browser or the Tor service on this PC, with at most 4 connections per download (Tor's relays are
    run by volunteers). Sites' names are looked up by Tor.
  - **A proxy** (Settings > Connection). With a SOCKS5 one, names are looked up at its end.
  - **One network connection only,** such as your VPN's. Each download is tied to it. (Windows looks the names up,
    so use a VPN that covers that too, as most do.)
- While that way out isn't there, downloads wait. They never go out another way. FTP can't go through Tor or a
  proxy, so those downloads don't start.
- **Check what sites see** looks up your address (IPv4 and IPv6), and the place and provider that go with it, and
  compares it with what they saw before: check, connect your VPN, and check again. It says if only one of the
  two addresses changed. Addresses are dots until you press **Reveal**, and are forgotten when Downstream closes.
  It asks ipinfo.io (and for Tor, the Tor Project's check.torproject.org), only when you press it.
- **Private requests** send no cookies from your browser, saved logins, referring page, or headers that tell one
  browser from another, and give the browser name that every Tor Browser gives. What you type for a download is
  still sent.
- **Pictures of downloads:** for a download's picture, Downstream reads the start of the page it came from (up to its
  `<body>`, at most 1.5 MB) and fetches the picture that page names for sharing (at most 6 MB), or a feed's artwork. It
  goes the same way as the download (Tor, proxy or the one connection), sends no cookies, and never asks local addresses
  for a site on the internet. It isn't done while requests are private, or at all if you turn it off (Settings >
  Appearance). A finished file's own picture comes from Windows, with nothing sent. Pictures are read by a second
  Downstream process, so one that's broken can't take the window with it, and kept encrypted for your Windows account
  until the download is removed.
- What this can't hide: that you're signed in, if you type a login; that it's a download manager (the way a secure
  connection is set up differs from a browser's); and anything from whoever runs the VPN or proxy, who sees your
  address and which sites you use.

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
- Names Windows acts on when their folder is merely opened (`desktop.ini`, shortcuts, `.library-ms`, …) are
  changed, as browsers do: a shortcut becomes `name.lnk.download`.
- The mark doesn't hold what follows a `?` in the address, where codes meant for you go. It can leave out
  the address altogether (Settings > Privacy).
- Links inside archives aren't extracted: a file written through one could land anywhere.

**What each server sees**
- Cookies keep the scope the browser gave them (domain, path, https-only). Each request,
  including the extra connections and every redirect, carries only the cookies the browser
  itself would send to that address. Cookies you type in apply to the download's own site only.
- Passwords and custom headers are sent only to the site you added. They are dropped if a
  redirect leads elsewhere, and come back only if it leads back.
- A redirect from `https` down to plain `http` is refused, so nothing (and no file) travels
  where it could be read or tampered with.
- A site on the internet can't lead a download to a device on your own network (a router, say), by a redirect, a
  link, or a name that comes to mean a local address.
- Windows' proxy script ("Use setup script") is followed. FTP, which can't use a proxy, doesn't go round one.
- The Referer header follows the browser's default rule: the full page address to the same site,
  only the site's name elsewhere, nothing from `https` to `http`.

**The local API (for second launches)**
- A second launch of Downstream hands its links to the one already running through a small API on
  the local port (Settings > Advanced).
- It listens only on `127.0.0.1`. Every request must carry a custom header, which a web page
  can't send without a CORS preflight, and Downstream refuses every preflight. It refuses any
  `Host` header other than its own (this blocks DNS rebinding), and, while Downstream's own extension is
  out of the app, every request from a browser extension but the ones below. This was checked in a real
  browser: a web page could not add a download.
- **The key:** Downstream makes a random key, `pairing.key`. Adding downloads and the other actions
  require it, so other programs and other Windows accounts on the same PC can't use the API.
- Before it hands over a link, a second launch asks the running Downstream to prove it holds the
  key (an HMAC of a random challenge, which doesn't reveal the key), so something else listening
  on the port gets no links and no key.

**Extensions made for aria2**
- Off until you tick the box in Settings > Browser. Then `POST /jsonrpc` on the local port answers requests that
  come from a browser extension (by their `Origin`, which a web page can't fake) and carry the secret shown
  there. It's a secret of its own: it opens nothing else, and **Generate new secret** ends the old one.
- An extension can add a download, with its address, file name, referring page, cookies and request headers.
  It can't choose the folder, see your list, or pause, change or remove anything. It can ask how many
  downloads are running and how fast, and how the ones it added are doing.
- The cookies and headers it sends go only to the download's own site.
- The secret isn't stored: it's worked out from `pairing.key` and a random value in `settings.json`.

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
- Download addresses (which often contain one-time access codes), file names, folders, cookies, passwords,
  custom headers, errors and each download's log are encrypted with Windows DPAPI for your account. So are saved
  logins and a proxy password in `settings.json`. (File names and folders aren't with `DOWNSTREAM_HOME` set, so
  a USB stick works on other PCs, or with that turned off in Settings > Privacy.)
- Links you copy are only watched if you turn that on, and not when a password manager marks what it copies as
  private. Notifications needn't name the file.
- DPAPI protects against other accounts and against someone reading the disk. It doesn't protect
  against malware running as you, which could read anything you can, including `pairing.key`.

**What can't be fixed here**
- `Downstream.exe` isn't code-signed. That needs a code-signing certificate, which is bought in a
  publisher's name. So Windows warns the first time, and nobody can check the file is the one you
  built.
- Security fixes in the Python and OpenSSL inside the .exe arrive with the next release built on a newer
  Python (3.13.17 with OpenSSL 3.5 as of 1.25).
- Any account on the PC can replace a program in a folder it may write to. Folders made at the top of a drive
  other than C: usually allow that. Installing puts it in your own user folder, which other accounts can't change.
- Windows looks beside a program for some of its libraries before Downstream's own code runs (from then on it
  loads them from Windows' folder). Installed, it has a folder of its own; keep a portable one out of Downloads.
- Anything Aria2 Explorer or another extension sees: it's made by others, and handles your links and cookies.

## Tests

```powershell
python -m tools.testing
```

It runs them all, and the ones that fail once more on their own (a few time animations, which a busy PC can't keep up with). GitHub
runs the same for every push (`.github/workflows/tests.yml`).

There are 844 tests. Most run against a local test server that imitates difficult servers: no
range support (or a wrong idea of it), no length, dropped connections, a cap on connections, throttling,
connections that go silent, redirects, `Content-Disposition`, files with no name, and files that change
between pause and resume. The security tests check:
- what reaches a second site after a redirect;
- cookie scope;
- refused https-to-http redirects;
- the Mark of the Web;
- pairing;
- encryption of saved data;
- the full-disk stop.

Hiding your address is tried with a stand-in for Tor, and on one network connection: nothing may reach the test
server while the way out is missing.

Installing, updating and uninstalling are tried in throwaway folders and a throwaway part of the registry.

Automatic connections are tried on simulated links of many kinds (fast, slow, noisy, shared, changing, and
servers that refuse), and the accessibility colours are measured, colour blindness included.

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

The results are `dist\Downstream.exe` (portable, about 14 MB) and `dist\Downstream-Setup.exe` (about 17 MB).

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
python -m tools.packages
```

```powershell
python -m tools.release publish --notes-file notes.md
```

`packages` writes `packaging\`: winget's manifests and Scoop's, for these files. Nothing is sent anywhere; proposing them to
winget is a pull request to `microsoft/winget-pkgs`, and Scoop can install straight from the file here.

`sign` writes `dist\Downstream-update.json` and `dist\Downstream-Setup-update.json` (each file's version, size,
SHA-256 and signature); `publish` creates the GitHub release `v<VERSION>` with them, the portable .exe and Setup, using
the GitHub CLI (`gh`).

## Licence

Downstream is free software: you can share it and change it under the terms of the
[GNU General Public License, version 3](LICENSE). It comes with no warranty. Copyright © 2026 Emmanuel-grams.

`Downstream.exe` and `Downstream-Setup.exe` also carry Python and the libraries it brings (OpenSSL, Tcl/Tk and others), each under
its own licence: Settings > About > Licence shows them. The name "Downstream" and the key that signs its updates aren't part of the
licence: a changed copy goes under a name of its own.

## Limits

- HTTP, HTTPS, FTP, FTPS and SFTP only: no BitTorrent. Streams need the address of their `.m3u8` or `.mpd` (Downstream
  doesn't look for it in web pages). A stream that changes its format midway can't be joined. FTP
  doesn't go through a custom proxy (a download that would is stopped, with a message, rather than
  sent around it).
- No browser extension of its own for now; extensions made for aria2 can be used instead (see
  [Downloads from your browser](#downloads-from-your-browser)). Downloads made by submitting a form stay out of
  reach of either.
- It is designed for Windows. It runs on macOS and Linux with Tk, but the Windows extras (tray
  icon, shortcuts, keep awake, shutdown, DPAPI, start at sign-in) do nothing there.
