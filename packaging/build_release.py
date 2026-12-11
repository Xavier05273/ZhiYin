"""
build_release.py -- Build cross-platform distribution archives following the
'single core directory + lightweight install script' architecture:
  - dist/ZhiYin-v<ver>-win-x64-portable.zip
  - dist/ZhiYin-v<ver>-win-arm64-portable.zip
  - dist/ZhiYin-v<ver>-linux-x86_64.tar.gz
  - dist/ZhiYin-v<ver>-linux-arm64.tar.gz
  - dist/ZhiYin-v<ver>-macos-x86_64.tar.gz
  - dist/ZhiYin-v<ver>-macos-arm64.tar.gz
"""

import argparse
import tarfile
import zipfile
from pathlib import Path
from typing import Optional

PKG_ROOT = Path(__file__).resolve().parent.parent

EXCLUDE_DIRS = {".git", ".venv", "venv", "__pycache__", "dist", "setup_src", "build"}
EXCLUDE_EXTS = {".pyc", ".pyo", ".pyd", ".so", ".log", ".pid"}
EXCLUDE_FILES = {"daemon_config.json", ".DS_Store", "Thumbs.db"}

PLATFORM_SCRIPTS = {
    "windows": {"setup_windows.ps1", "start_daemon.ps1", "stop_daemon.ps1", "download_models.py", "cli_test.py"},
    "linux": {"setup_linux.sh", "start_daemon.sh", "stop_daemon.sh", "build_fast_decoder.sh", "download_models.py", "cli_test.py"},
    "macos": {"setup_macos.sh", "start_daemon.sh", "stop_daemon.sh", "build_fast_decoder.sh", "download_models.py", "cli_test.py"},
}

ARCH_ALIASES = {
    "x64": ("x64", "x86_64"),
    "x86_64": ("x64", "x86_64"),
    "amd64": ("x64", "x86_64"),
    "arm64": ("arm64", "arm64"),
    "aarch64": ("arm64", "arm64"),
}


def should_include(path: Path, include_large_models: bool, platform: str = "") -> bool:
    for part in path.parts:
        if part in EXCLUDE_DIRS:
            return False
    name = path.name
    if name in EXCLUDE_FILES or name.startswith("user_memory.db"):
        return False
    if path.suffix in EXCLUDE_EXTS:
        return False
    if path.parent.name == "models" and path.suffix == ".py":
        return False
    if not include_large_models and path.parent.name == "models" and path.suffix in {".bin", ".onnx"}:
        return False
    if platform == "windows" and path.as_posix() == "ime_engine/fast_decoder.cpp":
        return False
    return True


def collect_common_files(include_large_models: bool, platform: str):
    files = []
    for top in ["README.md", "LICENSE", "requirements.txt"]:
        p = PKG_ROOT / top
        if p.is_file():
            files.append((p, top))
    for sub in ["ime_engine", "models"]:
        sub_dir = PKG_ROOT / sub
        if not sub_dir.is_dir():
            continue
        for p in sorted(sub_dir.rglob("*")):
            if p.is_file() and should_include(p.relative_to(PKG_ROOT), include_large_models, platform=platform):
                files.append((p, p.relative_to(PKG_ROOT).as_posix()))

    allowed_scripts = PLATFORM_SCRIPTS.get(platform, set())
    scripts_dir = PKG_ROOT / "scripts"
    if scripts_dir.is_dir():
        for p in sorted(scripts_dir.iterdir()):
            if p.is_file() and p.name in allowed_scripts:
                files.append((p, p.relative_to(PKG_ROOT).as_posix()))
    return files


def build_windows_zip(dist_dir: Path, version: str, arch: str, include_large_models: bool) -> Path:
    win_arch = ARCH_ALIASES[arch][0]
    out_path = dist_dir / f"ZhiYin-v{version}-win-{win_arch}-portable.zip"
    root_name = f"ZhiYin-v{version}-win-{win_arch}-portable"
    files = collect_common_files(include_large_models, platform="windows")

    for sub in ["pime_plugin", "installers/windows_installer"]:
        sub_dir = PKG_ROOT / sub
        if sub_dir.is_dir():
            for p in sorted(sub_dir.rglob("*")):
                if p.is_file() and should_include(p.relative_to(PKG_ROOT), include_large_models, platform="windows"):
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


def build_linux_tar(
    dist_dir: Path,
    version: str,
    arch: str,
    include_large_models: bool,
    fcitx5_dir: Optional[Path] = None,
) -> Path:
    unix_arch = ARCH_ALIASES[arch][1]
    out_path = dist_dir / f"ZhiYin-v{version}-linux-{unix_arch}.tar.gz"
    root_name = f"ZhiYin-v{version}-linux-{unix_arch}"
    files = collect_common_files(include_large_models, platform="linux")

    fcitx_src_dir = PKG_ROOT / "fcitx5_plugin"
    if fcitx_src_dir.is_dir():
        for p in sorted(fcitx_src_dir.rglob("*")):
            if p.is_file() and should_include(p.relative_to(PKG_ROOT), include_large_models, platform="linux"):
                files.append((p, p.relative_to(PKG_ROOT).as_posix()))

    with tarfile.open(out_path, "w:gz") as tf:
        for src, rel in files:
            _add_tar_file(tf, src, f"{root_name}/{rel}")

        if fcitx5_dir is None:
            candidate = dist_dir / f"fcitx5-{unix_arch}"
            if candidate.is_dir():
                fcitx5_dir = candidate
        if fcitx5_dir is not None and fcitx5_dir.is_dir():
            for p in sorted(fcitx5_dir.rglob("*")):
                if p.is_file():
                    rel = p.relative_to(fcitx5_dir).as_posix()
                    _add_tar_file(tf, p, f"{root_name}/fcitx5/{rel}", executable=(p.suffix == ".so"))

        # Prebuilt wheels (kenlm and any other bundled deps) for offline install.
        wheelhouse = PKG_ROOT / "wheelhouse"
        if wheelhouse.is_dir():
            for p in sorted(wheelhouse.glob("*.whl")):
                _add_tar_file(tf, p, f"{root_name}/wheelhouse/{p.name}")

        install_sh = PKG_ROOT / "installers" / "install_linux.sh"
        if install_sh.is_file():
            _add_tar_file(tf, install_sh, f"{root_name}/install.sh", executable=True)
        makefile = PKG_ROOT / "packaging" / "linux" / "Makefile"
        if makefile.is_file():
            _add_tar_file(tf, makefile, f"{root_name}/Makefile")
    return out_path


def build_macos_tar(dist_dir: Path, version: str, arch: str, include_large_models: bool) -> Path:
    unix_arch = ARCH_ALIASES[arch][1]
    out_path = dist_dir / f"ZhiYin-v{version}-macos-{unix_arch}.tar.gz"
    root_name = f"ZhiYin-v{version}-macos-{unix_arch}"
    files = collect_common_files(include_large_models, platform="macos")

    with tarfile.open(out_path, "w:gz") as tf:
        for src, rel in files:
            _add_tar_file(tf, src, f"{root_name}/{rel}")
        # macOS frontend is the fcitx5-macos host + this same Fcitx5 addon
        # (built on the user's Mac by packaging/macos/build_fcitx5_plugin.sh).
        fcitx_src_dir = PKG_ROOT / "fcitx5_plugin"
        if fcitx_src_dir.is_dir():
            for p in sorted(fcitx_src_dir.rglob("*")):
                if p.is_file() and should_include(p.relative_to(PKG_ROOT), include_large_models, platform="macos"):
                    _add_tar_file(tf, p, f"{root_name}/{p.relative_to(PKG_ROOT).as_posix()}")
        build_script = PKG_ROOT / "packaging" / "macos" / "build_fcitx5_plugin.sh"
        if build_script.is_file():
            _add_tar_file(tf, build_script, f"{root_name}/packaging/macos/build_fcitx5_plugin.sh", executable=True)
        install_cmd = PKG_ROOT / "installers" / "install_macos.command"
        if install_cmd.is_file():
            _add_tar_file(tf, install_cmd, f"{root_name}/install.sh", executable=True)
            _add_tar_file(tf, install_cmd, f"{root_name}/install_macos.command", executable=True)
    return out_path


def main():
    parser = argparse.ArgumentParser(description="Build ZhiYin release packages.")
    parser.add_argument("--version", default="1.0.0-beta", help="Release version (default: 1.0.0-beta)")
    parser.add_argument(
        "--platform",
        choices=["all", "windows", "linux", "macos"],
        default="all",
        help="Target platform (default: all)",
    )
    parser.add_argument(
        "--arch",
        choices=["all", "x64", "x86_64", "arm64"],
        default="all",
        help="Target architecture (default: all; macOS defaults to arm64 / Apple Silicon)",
    )
    parser.add_argument(
        "--fcitx5-dir",
        type=Path,
        default=None,
        help="Optional prebuilt Fcitx5 plugin directory to bundle into Linux tarballs",
    )
    parser.add_argument(
        "--include-models",
        action="store_true",
        help="Include large .bin/.onnx model files in archives (default: download on install).",
    )
    args = parser.parse_args()

    dist_dir = PKG_ROOT / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)

    platforms = ["windows", "linux", "macos"] if args.platform == "all" else [args.platform]

    def arches_for(plat: str):
        if args.arch != "all":
            return [args.arch]
        # macOS defaults to Apple Silicon (ARM); pass --arch x86_64 explicitly
        # only for a legacy Intel build.
        if plat == "macos":
            return ["arm64"]
        return ["x64", "arm64"]

    outputs = []
    for plat in platforms:
        for arch in arches_for(plat):
            if plat == "windows":
                outputs.append(build_windows_zip(dist_dir, args.version, arch, args.include_models))
            elif plat == "linux":
                outputs.append(
                    build_linux_tar(dist_dir, args.version, arch, args.include_models, fcitx5_dir=args.fcitx5_dir)
                )
            elif plat == "macos":
                outputs.append(build_macos_tar(dist_dir, args.version, arch, args.include_models))

    for p in outputs:
        size_mb = p.stat().st_size / (1024 * 1024)
        print(f"[OK] {p.relative_to(PKG_ROOT)} ({size_mb:.2f} MB)")


if __name__ == "__main__":
    main()
