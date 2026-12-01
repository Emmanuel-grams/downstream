"""The files other installers need: winget's manifests and Scoop's, for the release files in dist.

    python -m tools.packages            write packaging/ for this version
    python -m tools.packages --check    say whether packaging/ is what it should be

Nothing is sent anywhere. Scoop can install straight from the file in this repository. For winget, packaging/winget/<version> is
proposed to microsoft/winget-pkgs (a pull request there, which Microsoft checks), once the release is on GitHub: `winget validate
--manifest packaging/winget/<version>` first, then `wingetcreate submit` or a pull request by hand.

LICENSE_NAME is what both call Downstream's licence. There's no LICENSE file yet, so nobody may copy or change it without asking:
change the name here when there is one.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from downstream import VERSION  # noqa: E402

REPO = "Emmanuel-grams/downstream"
PACKAGE = "Emmanuel-grams.Downstream"
PAGE = f"https://github.com/{REPO}"
LICENSE_NAME = "Proprietary (freeware)"
ABOUT = "A download manager with parallel connections, pause and resume, queues with schedules, and signed updates"
LONG = ("Downstream splits each file across several connections, pauses and resumes (also after a restart), and runs queues on schedules. It "
        "downloads http, https, ftp and sftp files, finished unprotected streams, podcasts and other feeds, checks files with their checksums, "
        "and extracts archives. It can take downloads over from Chromium browsers.")
TAGS = ("download", "download-manager", "downloader", "ftp", "sftp", "podcast", "queue")
OUT = ROOT / "packaging"
SCHEMA = "1.6.0"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while piece := f.read(1024 * 1024):
            h.update(piece)
    return h.hexdigest().upper()


def winget(version: str, setup: str, portable: str, day: str) -> dict[str, str]:
    """The three manifests. setup, portable: the files' SHA-256."""
    files = f"{PAGE}/releases/download/v{version}"

    def head(kind: str) -> str:
        return (f"# yaml-language-server: $schema=https://aka.ms/winget-manifest.{kind.lower() if kind != 'defaultLocale' else kind}."
                f"{SCHEMA}.schema.json\n\nPackageIdentifier: {PACKAGE}\nPackageVersion: {version}\n")

    installer = head("installer") + f"""InstallerLocale: en-US
MinimumOSVersion: 10.0.0.0
Scope: user
UpgradeBehavior: install
Protocols:
- downstream
- sftp
ReleaseDate: {day}
Installers:
- Architecture: x64
  InstallerType: exe
  InstallerUrl: {files}/Downstream-Setup.exe
  InstallerSha256: {setup}
  InstallModes:
  - interactive
  - silent
  InstallerSwitches:
    Silent: --install --quiet
    SilentWithProgress: --install --quiet
    InstallLocation: --at "<INSTALLPATH>"
  ExpectedReturnCodes:
  - InstallerReturnCode: 3
    ReturnResponse: downgrade
  - InstallerReturnCode: 4
    ReturnResponse: packageInUseByApplication
  AppsAndFeaturesEntries:
  - DisplayName: Downstream
    ProductCode: Downstream
ManifestType: installer
ManifestVersion: {SCHEMA}
"""
    locale = head("defaultLocale") + f"""PackageLocale: en-US
Publisher: Emmanuel-grams
PublisherUrl: https://github.com/Emmanuel-grams
PublisherSupportUrl: {PAGE}/issues
PackageName: Downstream
PackageUrl: {PAGE}
License: {LICENSE_NAME}
ShortDescription: {ABOUT}
Description: {LONG}
Tags:
{chr(10).join('- ' + t for t in TAGS)}
ReleaseNotesUrl: {PAGE}/releases/tag/v{version}
ManifestType: defaultLocale
ManifestVersion: {SCHEMA}
"""
    main = head("version") + f"""DefaultLocale: en-US
ManifestType: version
ManifestVersion: {SCHEMA}
"""
    return {f"{PACKAGE}.installer.yaml": installer, f"{PACKAGE}.locale.en-US.yaml": locale, f"{PACKAGE}.yaml": main}


def scoop(version: str, portable: str) -> dict:
    """Scoop's manifest, of the portable file (Scoop puts programs in its own folder)."""
    return {
        "version": version, "description": ABOUT, "homepage": PAGE,
        "license": {"identifier": "Freeware" if "freeware" in LICENSE_NAME.lower() else LICENSE_NAME},
        "architecture": {"64bit": {"url": f"{PAGE}/releases/download/v{version}/Downstream.exe", "hash": portable.lower()}},
        "bin": "Downstream.exe", "shortcuts": [["Downstream.exe", "Downstream"]],
        "notes": "Downstream's own update check works in this copy too; `scoop update downstream` does the same.",
        "checkver": "github",
        "autoupdate": {"architecture": {"64bit": {"url": f"{PAGE}/releases/download/v$version/Downstream.exe"}}},
    }


def everything(dist: Path = ROOT / "dist", version: str = VERSION, day: str = "") -> dict[str, str]:
    setup, portable = sha256(dist / "Downstream-Setup.exe"), sha256(dist / "Downstream.exe")
    out = {f"winget/{version}/{name}": text for name, text in winget(version, setup, portable, day or time.strftime("%Y-%m-%d")).items()}
    out["scoop/downstream.json"] = json.dumps(scoop(version, portable), indent=4) + "\n"
    return out


def main(argv: list[str]) -> int:
    try:
        files = everything()
    except OSError as e:
        print(f"Build Downstream first: {e}")
        return 1
    if "--check" in argv:
        wrong = [n for n, text in files.items() if not (OUT / n).exists() or
                 [x for x in (OUT / n).read_text(encoding="utf-8").splitlines() if not x.startswith("ReleaseDate")] !=
                 [x for x in text.splitlines() if not x.startswith("ReleaseDate")]]
        print("\n".join(f"not as it should be: {n}" for n in wrong) or f"packaging is for {VERSION}, as built")
        return 1 if wrong else 0
    for old in (OUT / "winget").glob("*"):  # (only this version's are kept here: winget-pkgs has the others)
        if old.is_dir() and old.name != VERSION:
            for f in old.iterdir():
                f.unlink()
            old.rmdir()
    for name, text in files.items():
        path = OUT / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        print(path.relative_to(ROOT).as_posix())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
