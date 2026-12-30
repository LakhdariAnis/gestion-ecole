"""Make dist/gestion-ecole-<version>.zip and the same file as dist/gestion-ecole.zip, which runs on Windows without installing anything:
uv run python tools/build_windows.py

Needs the internet, the command cabextract (for the DLL of Microsoft) and Chromium (for the guide).
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import tomllib
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FOLDER = "gestion-ecole"  # always the same name, so that a new version goes over the old one
START = "افتح البرنامج.bat"
GUIDE = "دليل الاستعمال.pdf"

# The checksum is the one that python.org gives for this file.
PYTHON = ("https://www.python.org/ftp/python/3.13.16/python-3.13.16-embed-amd64.zip",
          "97dae5274cc54867065e8d5a3226e48c35017ed332a0fdb0e27d5b5821961297")
# ortools needs msvcp140.dll, not older than its own compiler (14.44), and does not bring it. Microsoft allows a program
# to carry this file in its own folder. The checksum is in the address that Microsoft gives.
RUNTIME = ("https://download.visualstudio.microsoft.com/download/pr/ced55bd0-7b56-4221-832d-ba87f2f40e8c/"
           "CC0FF0EB1DC3F5188AE6300FAEF32BF5BEEBA4BDD6E8E445A9184072096B713B/VC_redist.x64.exe",
           "cc0ff0eb1dc3f5188ae6300faef32bf5beeba4bdd6e8e445a9184072096b713b")
NOT_NEEDED = shutil.ignore_patterns("tests", "__pycache__", "*.pyi", "*.lib", "bin", ".lock")

# When only the start file was taken out of the zip. A page, because a black window cannot show Arabic well.
MISSING = ("لم نجد ملفات البرنامج. الحل: أخرج المجلد gestion-ecole كاملا من الملف المضغوط إلى سطح المكتب، "
           "ثم افتح البرنامج من هناك.")
BAT = r"""@echo off
if not exist "%~dp0python\pythonw.exe" goto missing
if not exist "%~dp0ecole\__main__.py" goto missing
start "" "%~dp0python\pythonw.exe" -m ecole
if not errorlevel 1 exit /b
:missing
>"%TEMP%\gestion-ecole.html" echo ^<body dir=rtl style="font:24px Arial;margin:60px"^>MISSING
start "" "%TEMP%\gestion-ecole.html"
"""
README = """التوقيت الأسبوعي - النسخة {version}
1. اسحب المجلد gestion-ecole من الملف المضغوط إلى سطح المكتب.
2. افتح المجلد، ثم انقر مرتين على: افتح البرنامج.
3. لمعرفة كيف تستعمله، افتح: دليل الاستعمال.
4. معلومات المدرسة محفوظة في المجلد data داخل هذا المجلد. لا تحذفه.
5. عند وصول نسخة جديدة: أغلق البرنامج وانتظر 5 دقائق، ثم اسحب المجلد الجديد إلى نفس المكان ووافق على استبدال الملفات.
"""


def download(source, folder):
    url, checksum = source
    file = folder / url.rsplit("/", 1)[1]
    with urllib.request.urlopen(url) as answer, open(file, "wb") as out:
        shutil.copyfileobj(answer, out)
    with open(file, "rb") as done:
        found = hashlib.file_digest(done, "sha256").hexdigest()
    if found != checksum:
        raise SystemExit(f"{url}: the checksum is {found}, not {checksum}")
    return file


def add_python(temp, python):
    with zipfile.ZipFile(download(PYTHON, temp)) as file:
        file.extractall(python)
    # Python reads this file and nothing else to find its modules, so nothing installed on the PC can disturb it.
    (python / "python313._pth").write_text("python313.zip\n.\nLib/site-packages\n..\n", encoding="utf-8")


def add_packages(temp, python):
    wanted, packages = temp / "requirements.txt", temp / "packages"
    subprocess.run(["uv", "export", "--quiet", "--frozen", "--no-dev", "--no-emit-project", "--output-file", wanted],
                   cwd=ROOT, check=True)
    subprocess.run(["uv", "pip", "install", "--quiet", "--target", packages, "--python-version", "3.13",
                    "--python-platform", "x86_64-pc-windows-msvc", "--only-binary", ":all:", "--no-deps",
                    "--require-hashes", "--requirement", wanted], check=True)
    shutil.copytree(packages, python / "Lib" / "site-packages", ignore=NOT_NEEDED)


def add_runtime(temp, python):
    parts = temp / "runtime"
    subprocess.run(["cabextract", "-q", "-d", parts, download(RUNTIME, temp)], check=True, capture_output=True)
    for part in sorted(parts.glob("a*")):
        if part.read_bytes()[:4] == b"MSCF":
            subprocess.run(["cabextract", "-q", "-d", parts, "-F", "msvcp140.dll_amd64", part],
                           check=True, capture_output=True)
    shutil.copyfile(parts / "msvcp140.dll_amd64", python / "msvcp140.dll")


def add_program(folder, version):
    shutil.copytree(ROOT / "ecole", folder / "ecole", ignore=NOT_NEEDED)
    # For the program itself: pyproject.toml is not in the zip.
    (folder / "ecole" / "version.txt").write_text(version, encoding="utf-8")


def add_guide(temp, file):
    """The page guide.html of the program, as one sheet to print."""
    from ecole import pdf
    from ecole.server import HOST, Server
    os.environ["ECOLE_DATA"] = str(temp / "data")
    server = Server(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    made = pdf._make(f"http://{HOST}:{server.server_port}/guide.html")
    server.shutdown()
    if not made:
        raise SystemExit("no PDF of the guide: is Chromium installed?")
    file.write_bytes(made)


def pack(folder, file):
    file.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as out:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                # A new date for every file: Python must not use what it compiled from the version before.
                os.utime(path)
                out.write(path, path.relative_to(folder.parent))


def main():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    with tempfile.TemporaryDirectory(prefix="gestion-ecole-") as name:
        temp = Path(name)
        folder = temp / FOLDER
        python = folder / "python"
        add_python(temp, python)
        add_packages(temp, python)
        add_runtime(temp, python)
        add_program(folder, version)
        add_guide(temp, folder / GUIDE)
        missing = "".join(f"^&#{ord(letter)};" for letter in MISSING)
        (folder / START).write_text(BAT.replace("MISSING", missing), encoding="ascii", newline="\r\n")
        (folder / "اقرأني.txt").write_text(README.format(version=version), encoding="utf-8-sig", newline="\r\n")
        file = ROOT / "dist" / f"{FOLDER}-{version}.zip"
        pack(folder, file)
        shutil.copyfile(file, file.with_name(f"{FOLDER}.zip"))  # the button of README.md downloads this name
        unpacked = sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())
    print(f"{file}: {file.stat().st_size / 1e6:.0f} MB, unpacked {unpacked / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
