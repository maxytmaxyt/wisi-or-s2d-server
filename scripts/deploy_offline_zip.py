#!/usr/bin/env python3
"""
Baut das Offline-Update-ZIP, kopiert es per SCP auf den Server (ohne Internet),
entpackt es, überschreibt die Server-Dateien sauber (Timer, Aufnahmen, .venv &
Zertifikate bleiben erhalten) und startet wisi-server.service neu.

Standard-Aufruf:
    python scripts/deploy_offline_zip.py

Schnell-Modus (baut volles USB-ZIP lokal, überträgt per SCP aber nur Code):
    python scripts/deploy_offline_zip.py --fast

Nur Offline-ZIP bauen (ohne SCP/SSH):
    python scripts/deploy_offline_zip.py --build-only
"""
from __future__ import annotations

import argparse
from collections.abc import Sequence
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ZIP_PATH = REPO_ROOT / "dist" / "wisi-or-s2d-offline-usb.zip"

_CODE_DIRS = ("src", "setup", "scripts", "tests", "research", "ios", ".github")
_ROOT_FILES = (
    ".gitignore",
    "README.md",
    "ROADMAP.md",
    "epg.json",
    "pyproject.toml",
    "setup.sh",
    "start_ui.py",
    "update.sh",
)
_EXCLUDED_PARTS = frozenset({"__pycache__", ".venv", "venv", "build", "dist", ".git", ".mypy_cache", ".ruff_cache"})
_EXCLUDED_SUFFIXES = (".pyc", ".pyo", ".pyd", ".ts", ".mp4", ".jpg", ".nfo", ".tmp")
_EXCLUDED_DIR_SUFFIXES = (".xcodeproj", ".xcarchive", ".egg-info", ".pcap.extracted")


def _should_skip_repo_file(rel_path: Path) -> bool:
    for part in rel_path.parts:
        if part in _EXCLUDED_PARTS or part.endswith(_EXCLUDED_DIR_SUFFIXES):
            return True
    if rel_path.name.endswith(_EXCLUDED_SUFFIXES):
        return True
    return False


def collect_repo_files(repo_root: Path) -> list[tuple[str, Path]]:
    """Sammelt alle sauberen Projektdateien für repo/ im Offline-ZIP."""
    items: list[tuple[str, Path]] = []
    for fname in _ROOT_FILES:
        src = repo_root / fname
        if src.is_file():
            items.append((f"repo/{fname}", src))

    rec_timers = repo_root / "recordings" / "timers.json"
    if rec_timers.is_file():
        items.append(("repo/recordings/timers.json", rec_timers))
    rec_readme = repo_root / "recordings" / "README.md"
    if rec_readme.is_file():
        items.append(("repo/recordings/README.md", rec_readme))

    for dname in _CODE_DIRS:
        base = repo_root / dname
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(repo_root)
            if _should_skip_repo_file(rel):
                continue
            items.append((f"repo/{rel.as_posix()}", p))
    return items


def _read_git_build_info(repo_root: Path) -> dict[str, str]:
    if not (repo_root / ".git").exists() or not shutil.which("git"):
        return {}
    try:
        full_sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=repo_root, text=True, stderr=subprocess.DEVNULL, timeout=5
        ).strip()
        short_sha = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=repo_root, text=True, stderr=subprocess.DEVNULL, timeout=5
        ).strip()
        if full_sha:
            return {"sha": full_sha, "short": short_sha or full_sha[:7], "branch": "main"}
    except Exception:
        pass
    return {}


def build_offline_zip(
    repo_root: Path,
    zip_path: Path,
    *,
    include_deps: bool = True,
    deps_source_zip: Path | None = None,
) -> dict[str, int]:
    """Erstellt ein vollständiges, geprüftes Offline-ZIP unter zip_path."""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    source_for_deps = deps_source_zip or (zip_path if zip_path.is_file() else None)
    offline_sh = repo_root / "scripts" / "offline_install.sh"
    if not offline_sh.is_file():
        raise FileNotFoundError(f"scripts/offline_install.sh nicht gefunden in {repo_root}")

    repo_files = collect_repo_files(repo_root)
    tmp_zip = zip_path.with_suffix(".zip.tmp")
    deps_count = 0

    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            # 1) debs/, wheels/ und README_USB_INSTALL.txt aus vorhandenem Bundle übernehmen
            if include_deps and source_for_deps and source_for_deps.is_file():
                with zipfile.ZipFile(source_for_deps, "r") as zin:
                    for info in zin.infolist():
                        if info.is_dir():
                            continue
                        if info.filename.startswith(("debs/", "wheels/")) or info.filename == "README_USB_INSTALL.txt":
                            raw = zin.read(info.filename)
                            # Archive-Metadaten sauber übernehmen
                            zinfo = zipfile.ZipInfo(filename=info.filename, date_time=info.date_time)
                            zinfo.compress_type = info.compress_type
                            zout.writestr(zinfo, raw)
                            deps_count += 1

            # 2) Aktuelles offline_install.sh mit sauberem LF-Zeilenende an die ZIP-Wurzel
            sh_bytes = offline_sh.read_bytes().replace(b"\r\n", b"\n")
            sh_info = zipfile.ZipInfo("offline_install.sh")
            sh_info.external_attr = 0o755 << 16
            sh_info.compress_type = zipfile.ZIP_DEFLATED
            zout.writestr(sh_info, sh_bytes)

            # 3) Alle aktuellen Projektdateien unter repo/
            for arc_name, src_path in repo_files:
                if arc_name.endswith(".sh"):
                    data = src_path.read_bytes().replace(b"\r\n", b"\n")
                    zinfo = zipfile.ZipInfo(arc_name)
                    zinfo.external_attr = 0o755 << 16
                    zinfo.compress_type = zipfile.ZIP_DEFLATED
                    zout.writestr(zinfo, data)
                else:
                    zout.write(src_path, arcname=arc_name, compress_type=zipfile.ZIP_DEFLATED)

            build_info = _read_git_build_info(repo_root)
            if build_info:
                zout.writestr("repo/.wisi_build_info.json", json.dumps(build_info, indent=2) + "\n")

        with zipfile.ZipFile(tmp_zip, "r") as zchk:
            bad = zchk.testzip()
            if bad is not None:
                raise zipfile.BadZipFile(f"Integritätsprüfung fehlgeschlagen bei: {bad}")
            total_entries = len(zchk.namelist())

        tmp_zip.replace(zip_path)
    finally:
        if tmp_zip.exists():
            tmp_zip.unlink(missing_ok=True)

    return {
        "repo_files": len(repo_files),
        "deps_files": deps_count,
        "total_entries": total_entries,
        "size_mb": int(round(zip_path.stat().st_size / 1_048_576)),
    }


def deploy_via_scp_and_ssh(
    zip_path: Path,
    *,
    host: str,
    user: str,
    target_dir: str,
    skip_tests: bool = False,
) -> int:
    """Kopiert zip_path per SCP auf user@host, entpackt, überschreibt und startet wisi-server neu."""
    scp_bin = shutil.which("scp")
    ssh_bin = shutil.which("ssh")
    if not scp_bin or not ssh_bin:
        print("[FEHLER] OpenSSH 'scp' und 'ssh' müssen im PATH verfügbar sein.", file=sys.stderr)
        return 1

    remote = f"{user}@{host}"
    remote_zip = "/tmp/wisi-or-s2d-offline-usb.zip"
    remote_dir = "/tmp/wisi-usb"

    print(f"\n[2/3] Kopiere {zip_path.name} ({zip_path.stat().st_size / 1_048_576:.1f} MB) per SCP -> {remote}:{remote_zip} ...")
    res_scp = subprocess.run([scp_bin, str(zip_path), f"{remote}:{remote_zip}"], check=False)
    if res_scp.returncode != 0:
        print("[FEHLER] SCP-Transfer fehlgeschlagen.", file=sys.stderr)
        return res_scp.returncode

    skip_env = "SKIP_TESTS=1 " if skip_tests else ""
    q_target = shlex.quote(target_dir)
    inner_cmd = (
        f"rm -rf {remote_dir} && "
        f"python3 -m zipfile -e {remote_zip} {remote_dir} && "
        f"chmod +x {remote_dir}/offline_install.sh && "
        f"cd {remote_dir} && {skip_env}bash offline_install.sh {q_target} && "
        f"rm -rf {remote_dir} {remote_zip}"
    )
    remote_script = f"sudo bash -c {shlex.quote(inner_cmd)}"

    print(f"\n[3/3] Entpacke auf {remote}, überschreibe {target_dir} & starte wisi-server neu ...")
    res_ssh = subprocess.run([ssh_bin, "-t", remote, remote_script], check=False)
    return res_ssh.returncode


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="192.168.179.2", help="IP/Hostname des Servers (Standard: 192.168.179.2)")
    parser.add_argument("--user", default="max", help="SSH-Benutzername (Standard: max)")
    parser.add_argument("--target", default="/root/wisi-or-s2d-server", help="Zielordner auf dem Server")
    parser.add_argument("--zip-path", type=Path, default=DEFAULT_ZIP_PATH, help="Pfad zur Offline-ZIP")
    parser.add_argument("--build-only", action="store_true", help="Nur Offline-ZIP neu bauen ohne SCP/SSH")
    parser.add_argument("--fast", action="store_true", help="Volles USB-ZIP bauen, aber nur Code-ZIP ohne debs/wheels übertragen")
    parser.add_argument("--skip-tests", action="store_true", help="Unit-Tests auf dem Server beim Installieren überspringen")
    args = parser.parse_args(argv)

    print(f"[1/3] Baue Offline-ZIP: {args.zip_path} ...")
    stats = build_offline_zip(REPO_ROOT, args.zip_path, include_deps=True)
    print(
        f"      Fertig: {stats['repo_files']} Code-Dateien + {stats['deps_files']} Paket-Dateien "
        f"({stats['size_mb']} MB, testzip OK)."
    )
    if stats["deps_files"] == 0:
        print("      Hinweis: Bisherige debs/wheels nicht gefunden – reines Code-Bundle erstellt.")

    if args.build_only:
        return 0

    if args.fast:
        with tempfile.TemporaryDirectory(prefix="wisi_fast_zip_") as tmp:
            fast_zip = Path(tmp) / "wisi-code-update.zip"
            fast_stats = build_offline_zip(REPO_ROOT, fast_zip, include_deps=False)
            print(f"      Fast-Transfer-ZIP erstellt: {fast_stats['repo_files']} Dateien ({fast_zip.stat().st_size / 1_048_576:.1f} MB).")
            return deploy_via_scp_and_ssh(
                fast_zip,
                host=args.host,
                user=args.user,
                target_dir=args.target,
                skip_tests=args.skip_tests,
            )

    return deploy_via_scp_and_ssh(
        args.zip_path,
        host=args.host,
        user=args.user,
        target_dir=args.target,
        skip_tests=args.skip_tests,
    )


if __name__ == "__main__":
    raise SystemExit(main())
