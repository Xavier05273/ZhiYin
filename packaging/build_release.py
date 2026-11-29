"""
build_release.py -- Build cross-platform distribution archives following the
'single core directory + lightweight install script' architecture:
  - dist/ZhiYin-v<ver>-win64-portable.zip
  - dist/ZhiYin-v<ver>-linux-x86_64.tar.gz
  - dist/ZhiYin-v<ver>-macos-arm64.tar.gz
"""

import argparse
import os
import tarfile
import zipfile
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent

EXCLUDE_DIRS = {".git", ".venv", "venv", "__pycache__", "dist", "setup_src"}
EXCLUDE_EXTS = {".pyc", ".pyo", ".pyd", ".so", ".log", ".pid"}
EXCLUDE_FILES = {"daemon_config.json", ".DS_Store", "Thumbs.db"}


def should_include(path: Path, include_large_models: bool) -> bool:
    for part in path.parts:
        if part in EXCLUDE_DIRS:
            return False
    name = path.name
    if name in EXCLUDE_FILES or name.startswith("user_memory.db"):
        return False
    if path.suffix in EXCLUDE_EXTS:
        return False
    if not include_large_models and path.parent.name == "models" and path.suffix in {".bin", ".onnx"}:
        return False
    return True


def collect_common_files(include_large_models: bool):
    files = []
    for top in ["README.md", "LICENSE", "requirements.txt"]:
        p = PKG_ROOT / top
        if p.is_file():
            files.append((p, top))
    for sub in ["ime_engine", "models", "scripts"]:
        sub_dir = PKG_ROOT / sub
        if not sub_dir.is_dir():
            continue
        for p in sorted(sub_dir.rglob("*")):
            if p.is_file() and should_include(p.relative_to(PKG_ROOT), include_large_models):
                files.append((p, p.relative_to(PKG_ROOT).as_posix()))
    return files


def build_windows_zip(dist_dir: Path, version: str, include_large_models: bool) -> Path:
    out_path = dist_dir / f"ZhiYin-v{version}-win64-portable.zip"
    root_name = f"ZhiYin-v{version}-win64-portable"
    files = collect_common_files(include_large_models)

    for sub in ["pime_plugin", "installers/windows_installer"]:
        sub_dir = PKG_ROOT / sub
        if sub_dir.is_dir():
            for p in sorted(sub_dir.rglob("*")):
                if p.is_file() and should_include(p.relative_to(PKG_ROOT), include_large_models):
                    files.append((p, p.relative_to(PKG_ROOT).as_posix()))

    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for src, rel in files:
            zf.write(src, f"{root_name}/{rel}")
    return out_path


def _add_tar_file(tf: tarfile.TarFile, src: Path, arcname: str, executable: bool = False):
    ti = tf.gettarinfo(str(src), arcname=arcname)
    if executable or src.suffix in {".sh", ".command"}:
        ti.mode = 0o755
    else:
        ti.mode = 0o644
    with open(src, "rb") as f:
        tf.addfile(ti, f)


def build_linux_tar(dist_dir: Path, version: str, include_large_models: bool) -> Path:
    out_path = dist_dir / f"ZhiYin-v{version}-linux-x86_64.tar.gz"
    root_name = f"ZhiYin-v{version}-linux-x86_64"
    files = collect_common_files(include_large_models)

    with tarfile.open(out_path, "w:gz") as tf:
        for src, rel in files:
            _add_tar_file(tf, src, f"{root_name}/{rel}")
        install_sh = PKG_ROOT / "installers" / "install_linux.sh"
        if install_sh.is_file():
            _add_tar_file(tf, install_sh, f"{root_name}/install.sh", executable=True)
        makefile = PKG_ROOT / "packaging" / "linux" / "Makefile"
        if makefile.is_file():
            _add_tar_file(tf, makefile, f"{root_name}/Makefile")
    return out_path


def build_macos_tar(dist_dir: Path, version: str, include_large_models: bool) -> Path:
    out_path = dist_dir / f"ZhiYin-v{version}-macos-arm64.tar.gz"
    root_name = f"ZhiYin-v{version}-macos-arm64"
    files = collect_common_files(include_large_models)

    with tarfile.open(out_path, "w:gz") as tf:
        for src, rel in files:
            _add_tar_file(tf, src, f"{root_name}/{rel}")
        install_cmd = PKG_ROOT / "installers" / "install_macos.command"
        if install_cmd.is_file():
            _add_tar_file(tf, install_cmd, f"{root_name}/install.sh", executable=True)
            _add_tar_file(tf, install_cmd, f"{root_name}/install_macos.command", executable=True)
    return out_path


def main():
    parser = argparse.ArgumentParser(description="Build ZhiYin release packages.")
    parser.add_argument("--version", default="1.0.0", help="Release version (default: 1.0.0)")
    parser.add_argument(
        "--include-models",
        action="store_true",
        help="Include large .bin/.onnx model files in archives (default: download on install).",
    )
    args = parser.parse_args()

    dist_dir = PKG_ROOT / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)

    win_zip = build_windows_zip(dist_dir, args.version, args.include_models)
    lin_tar = build_linux_tar(dist_dir, args.version, args.include_models)
    mac_tar = build_macos_tar(dist_dir, args.version, args.include_models)

    for p in (win_zip, lin_tar, mac_tar):
        size_mb = p.stat().st_size / (1024 * 1024)
        print(f"[OK] {p.relative_to(PKG_ROOT)} ({size_mb:.2f} MB)")


if __name__ == "__main__":
    main()
