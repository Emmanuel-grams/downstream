"""How other programs talk to Downstream: the local API (server.py), the key that guards it (pairing.py), and the part
of aria2's JSON-RPC that browser extensions made for aria2 use (aria2.py).

The browser extension (browser_extension/ in the source) is work in progress: it's taken out of the app
until people can install it without Developer mode (see ROADMAP.md). While BROWSER_EXTENSION is off,
Downstream doesn't copy the extension into its data folder or put it in the .exe, refuses its requests, and shows
nothing about it. The code stays, so turning this on brings it back. (Extensions made for aria2 are separate, and
have a setting of their own.)
The local API itself stays on either way: a second launch of Downstream hands its links to the running one
through it.
"""

BROWSER_EXTENSION = False
