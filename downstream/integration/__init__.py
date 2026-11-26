"""How other programs talk to Downstream: the local API (server.py) and the key that guards it (pairing.py).

The browser extension (browser_extension/ in the source) is work in progress: it's taken out of the app
until people can install it without Developer mode (see ROADMAP.md). While BROWSER_EXTENSION is off,
Downstream doesn't copy the extension into its data folder or put it in the .exe, refuses requests from
browser extensions, and shows nothing about browsers. The code stays, so turning this on brings it back.
The local API itself stays on either way: a second launch of Downstream hands its links to the running one
through it.
"""

BROWSER_EXTENSION = False
