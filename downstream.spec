# PyInstaller recipe for two files, each a program on its own with no console window:
#   Downstream.exe        the portable one
#   Downstream-Setup.exe  the installer: the same, and the program of a folder build (app/Downstream.exe) inside it.
#                         What it unpacks when it starts is the rest of that build (see downstream/install.py).
# Build with build_exe.bat (or: python -m PyInstaller --noconfirm --clean downstream.spec).
import os
import re
import sys

ROOT = os.path.abspath(SPECPATH)  # noqa: F821 - provided by PyInstaller

with open(os.path.join(ROOT, "downstream", "__init__.py"), encoding="utf-8") as f:
    VERSION = re.search(r'VERSION\s*=\s*"([^"]+)"', f.read()).group(1)
# The browser extension is carried only while it's part of the app (see downstream/integration/__init__.py).
with open(os.path.join(ROOT, "downstream", "integration", "__init__.py"), encoding="utf-8") as f:
    BROWSER_EXTENSION = re.search(r"^BROWSER_EXTENSION\s*=\s*(True|False)", f.read(), re.M).group(1) == "True"
nums = tuple(int(n) for n in (VERSION.split(".") + ["0", "0", "0"])[:4])
# The interface's languages (see downstream/i18n.py); the _template.json for translators stays out.
LOCALES = os.path.join(ROOT, "downstream", "locales")
LANGUAGES = [(os.path.join(LOCALES, name), "downstream/locales") for name in sorted(os.listdir(LOCALES))
             if name.endswith(".json") and not name.startswith("_")] if os.path.isdir(LOCALES) else []

# Version details shown in the file's Properties and in Task Manager.
version_file = os.path.join(ROOT, "build", "version_info.txt")
setup_version_file = os.path.join(ROOT, "build", "version_info_setup.txt")
os.makedirs(os.path.dirname(version_file), exist_ok=True)



def version_info(description, name):
    """Version details shown in the file's Properties and in Task Manager."""
    return f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums}, prodvers={nums}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1,
                    subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('FileDescription', '{description}'),
      StringStruct('FileVersion', '{VERSION}'),
      StringStruct('InternalName', '{name}'),
      StringStruct('OriginalFilename', '{name}.exe'),
      StringStruct('ProductName', 'Downstream'),
      StringStruct('ProductVersion', '{VERSION}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


with open(version_file, "w", encoding="utf-8") as f:
    f.write(version_info("Downstream download manager", "Downstream"))
with open(setup_version_file, "w", encoding="utf-8") as f:
    f.write(version_info("Downstream setup", "Downstream-Setup"))

a = Analysis(  # noqa: F821
    [os.path.join(ROOT, "Downstream.pyw")],
    pathex=[ROOT],
    datas=[(os.path.join(ROOT, "assets", "downstream.ico"), "assets")]  # the tray icon
    + ([(os.path.join(ROOT, "browser_extension"), "browser_extension")] if BROWSER_EXTENSION else [])
    + LANGUAGES
    # Modernized's type, EG Tessel, with its licence, the SIL Open Font License 1.1 (see downstream/ui/theme.py)
    + [(os.path.join(ROOT, "downstream", "fonts", name), "downstream/fonts")
       for name in ("EGTessel-Regular.ttf", "EGTessel-SemiBold.ttf", "EGTessel-Bold.ttf", "OFL.txt")]
    # Downstream's licence, and Python's with those of the libraries it brings (OpenSSL, Tcl/Tk and others): shown on the About page
    + [(os.path.join(ROOT, "LICENSE"), "."), (os.path.join(sys.base_prefix, "LICENSE.txt"), "licenses/python")],
    excludes=["tests", "pydoc", "doctest", "lib2to3", "xmlrpc", "pdb"],
)
pyz = PYZ(a.pure)  # noqa: F821
installed = EXE(  # noqa: F821 - the folder build's program: it expects the rest beside it, in _internal
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    contents_directory="_internal",
    name="Downstream",
    icon=os.path.join(ROOT, "assets", "downstream.ico"),
    version=version_file,
    console=False,
    upx=False,
)
setup = EXE(  # noqa: F821
    pyz,
    a.scripts,
    a.binaries,
    a.datas + [("app/Downstream.exe", installed.name, "DATA")],
    [],
    name="Downstream-Setup",
    icon=os.path.join(ROOT, "assets", "downstream.ico"),
    version=setup_version_file,
    console=False,
    upx=False,
)
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Downstream",
    icon=os.path.join(ROOT, "assets", "downstream.ico"),
    version=version_file,
    console=False,
    upx=False,
)
