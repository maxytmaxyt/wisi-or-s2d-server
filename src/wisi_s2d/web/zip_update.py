"""
zip_update.py – Sicheres Offline-ZIP-Update über die Web-Oberfläche
====================================================================
Akzeptiert sowohl das vollständige Offline-USB-Bundle (mit repo/ + wheels/ +
optional debs/) als auch ein direktes Repo-/Code-ZIP, überschreibt gezielt
Code-Verzeichnisse (ohne .venv/, recordings/, timers.json, certs/ anzutasten),
korrigiert Zeilenenden/Rechte und startet wisi-server.service sauber neu.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path, PurePosixPath
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import zipfile
from typing import Any

log = logging.getLogger("wisi.ui.zip_update")

_CODE_DIRS = ("src", "setup", "scripts", "tests", "research", "ios")
_ROOT_FILES = ("update.sh", "setup.sh", "pyproject.toml", "README.md", "ROADMAP.md", "start_ui.py", ".wisi_build_info.json")


def _sync_git_head_if_present(target_dir: Path) -> None:
    info_file = target_dir / ".wisi_build_info.json"
    if not (target_dir / ".git").exists() or not info_file.is_file() or not shutil.which("git"):
        return
    try:
        sha = str(json.loads(info_file.read_text(encoding="utf-8")).get("sha") or "").strip()
        if not sha:
            return
        subprocess.run(["git", "-C", str(target_dir), "fetch", "--quiet", "origin", "main"], capture_output=True, timeout=6.0, check=False)
        chk = subprocess.run(["git", "-C", str(target_dir), "cat-file", "-e", f"{sha}^{{commit}}"], capture_output=True, timeout=4.0, check=False)
        if chk.returncode == 0:
            subprocess.run(["git", "-C", str(target_dir), "reset", "--mixed", sha], capture_output=True, timeout=6.0, check=False)
    except Exception:
        pass


def _is_safe_member(name: str) -> bool:
    if not name:
        return False
    norm = name.replace("\\", "/")
    if norm.startswith("/") or (len(norm) >= 2 and norm[1] == ":"):
        return False
    parts = PurePosixPath(norm).parts
    return ".." not in parts and "/" not in parts[:1]


def _should_skip_extract(norm_name: str) -> bool:
    parts = PurePosixPath(norm_name).parts
    if not parts:
        return True
    if parts[0] == "debs" or (len(parts) >= 2 and parts[1] == "debs"):
        return True
    if "__pycache__" in parts or norm_name.endswith((".pyc", ".pyo")):
        return True
    return False


def _resolve_zip_source_dir(stage_dir: Path) -> Path:
    repo_sub = stage_dir / "repo"
    if (repo_sub / "src" / "wisi_s2d").is_dir():
        return repo_sub
    if (stage_dir / "src" / "wisi_s2d").is_dir():
        return stage_dir
    for child in stage_dir.iterdir():
        if child.is_dir() and (child / "src" / "wisi_s2d").is_dir():
            return child
    raise ValueError("Ungültiges Offline-ZIP: Ordner src/wisi_s2d fehlt.")


def _extract_safe_zip(zip_path: Path, stage_dir: Path) -> list[str]:
    if not zipfile.is_zipfile(zip_path):
        raise ValueError("Hochgeladene Datei ist kein gültiges ZIP-Archiv.")
    extracted: list[str] = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            norm = info.filename.replace("\\", "/")
            if not _is_safe_member(norm):
                raise ValueError(f"Unsicherer ZIP-Pfad abgelehnt: {info.filename}")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"Symlink im ZIP abgelehnt: {info.filename}")
        bad = zf.testzip()
        if bad is not None:
            raise ValueError(f"Beschädigter ZIP-Eintrag: {bad}")
        for info in zf.infolist():
            if info.is_dir():
                continue
            norm = info.filename.replace("\\", "/")
            if _should_skip_extract(norm):
                continue
            rel = PurePosixPath(norm)
            dest = stage_dir.joinpath(*rel.parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src_f, open(dest, "wb") as dst_f:
                shutil.copyfileobj(src_f, dst_f, length=65536)
            extracted.append(norm)
    return extracted


def _normalize_shell_scripts(target_dir: Path) -> int:
    fixed = 0
    candidates = [target_dir / name for name in ("update.sh", "setup.sh")]
    for folder in ("setup", "scripts"):
        sub = target_dir / folder
        if sub.is_dir():
            candidates.extend(sub.rglob("*.sh"))
    for sh in candidates:
        if not sh.is_file():
            continue
        raw = sh.read_bytes()
        norm = raw.replace(b"\r\n", b"\n")
        if norm != raw:
            sh.write_bytes(norm)
        try:
            os.chmod(sh, 0o755)
        except OSError:
            pass
        fixed += 1
    return fixed


def apply_offline_zip(zip_path: Path, target_dir: Path) -> dict[str, Any]:
    """Entpackt, validiert und installiert ein Offline-/Code-ZIP sauber in target_dir."""
    target_dir.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(target_dir).free < 50 * 1024 * 1024:
        raise ValueError("Zu wenig freier Speicher auf dem Server (< 50 MB).")

    with tempfile.TemporaryDirectory(prefix="wisi_zip_stage_") as tmp_str:
        stage_dir = Path(tmp_str)
        _extract_safe_zip(zip_path, stage_dir)
        src_root = _resolve_zip_source_dir(stage_dir)

        comp = subprocess.run(
            [sys.executable, "-m", "compileall", "-q", str(src_root / "src")],
            capture_output=True,
            text=True,
            timeout=30.0,
            check=False,
        )
        if comp.returncode != 0:
            err = (comp.stderr or comp.stdout or "Syntaxprüfung fehlgeschlagen").strip()
            raise ValueError(f"Code-Prüfung im ZIP fehlgeschlagen: {err}")

        replaced_dirs: list[str] = []
        for dname in _CODE_DIRS:
            src_sub = src_root / dname
            if not src_sub.is_dir():
                continue
            dst_sub = target_dir / dname
            if dst_sub.exists():
                shutil.rmtree(dst_sub)
            shutil.copytree(src_sub, dst_sub)
            replaced_dirs.append(dname)

        updated_files = 0
        for fname in _ROOT_FILES:
            src_file = src_root / fname
            if src_file.is_file():
                shutil.copy2(src_file, target_dir / fname)
                updated_files += 1

        _normalize_shell_scripts(target_dir)
        _sync_git_head_if_present(target_dir)

        wheels_installed = False
        wheels_dir = stage_dir / "wheels"
        if wheels_dir.is_dir() and any(wheels_dir.glob("*.whl")):
            res = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pip",
                    "install",
                    "--no-index",
                    "--find-links",
                    str(wheels_dir),
                    "--no-build-isolation",
                    "--no-deps",
                    "-e",
                    str(target_dir),
                ],
                capture_output=True,
                text=True,
                timeout=90.0,
                check=False,
            )
            wheels_installed = res.returncode == 0
            if not wheels_installed:
                log.warning("Offline-Wheel-Update Warnung: %s", (res.stderr or res.stdout).strip())

        return {
            "replaced_dirs": replaced_dirs,
            "updated_files": updated_files,
            "wheels_installed": wheels_installed,
        }


def schedule_service_restart(delay_sec: float = 1.2) -> str:
    """Startet den WISI-Dienst nach Versand der HTTP-Antwort sauber neu."""
    mode = "systemctl" if (os.name != "nt" and shutil.which("systemctl")) else "sigterm"

    def _restart() -> None:
        try:
            sys_ctl = shutil.which("systemctl")
            geteuid = getattr(os, "geteuid", None)
            is_root = callable(geteuid) and geteuid() == 0
            if os.name != "nt" and sys_ctl and is_root:
                res = subprocess.run(
                    [sys_ctl, "restart", "wisi-server"],
                    capture_output=True,
                    timeout=10.0,
                    check=False,
                )
                if res.returncode == 0:
                    return
            if os.name != "nt" and os.environ.get("INVOCATION_ID"):
                os.kill(os.getpid(), signal.SIGTERM)
                return
            if sys_ctl and os.name != "nt" and shutil.which("sudo"):
                subprocess.Popen(
                    ["sudo", "-n", sys_ctl, "restart", "wisi-server"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return
            os.kill(os.getpid(), signal.SIGTERM)
        except Exception as exc:
            log.warning("Neustart nach ZIP-Update fehlgeschlagen: %s", exc)

    t = threading.Timer(delay_sec, _restart)
    t.daemon = True
    t.start()
    return mode
