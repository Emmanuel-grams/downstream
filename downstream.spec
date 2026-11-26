# PyInstaller recipe for Downstream.exe: one file, no console window.
# Build with build_exe.bat (or: python -m PyInstaller --noconfirm --clean downstream.spec).
import os
import re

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
os.makedirs(os.path.dirname(version_file), exist_ok=True)
with open(version_file, "w", encoding="utf-8") as f:
    f.write(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums}, prodvers={nums}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1,
                    subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('FileDescription', 'Downstream download manager'),
      StringStruct('FileVersion', '{VERSION}'),
      StringStruct('InternalName', 'Downstream'),
      StringStruct('OriginalFilename', 'Downstream.exe'),
      StringStruct('ProductName', 'Downstream'),
      StringStruct('ProductVersion', '{VERSION}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""")

a = Analysis(  # noqa: F821
    [os.path.join(ROOT, "Downstream.pyw")],
    pathex=[ROOT],
    datas=[(os.path.join(ROOT, "assets", "downstream.ico"), "assets")]  # the tray icon
    + ([(os.path.join(ROOT, "browser_extension"), "browser_extension")] if BROWSER_EXTENSION else [])
    + LANGUAGES,
    excludes=["tests", "pydoc", "doctest", "lib2to3", "xmlrpc", "pdb"],
)
pyz = PYZ(a.pure)  # noqa: F821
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
