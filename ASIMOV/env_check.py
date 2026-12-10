"""env_check.py — Diagnostic de l'environnement PC pour HAL 9000 ASIMOV.

Lancé par install_asimov.bat après l'installation de Python. Vérifie tout
ce qui doit marcher (RAM, disque, CPU, ffmpeg, internet, clés API, micro)
et écrit le verdict dans data/debug/install_report.txt. S'il y a des
problèmes, génère aussi data/debug/prompt_repare.txt avec un prompt prêt
à coller pour réparer.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import platform
import shutil
import socket
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEBUG_DIR = HERE / "data" / "debug"
REPORT = DEBUG_DIR / "install_report.txt"

results: list[tuple[str, str, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, "OK" if ok else "PROBLEME", detail))


def ram_gb() -> float:
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.wintypes.DWORD),
                    ("dwMemoryLoad", ctypes.wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    st = MEMORYSTATUSEX()
    st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    try:
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
        return st.ullTotalPhys / (1024 ** 3)
    except Exception:
        return 0.0


def main() -> int:
    DEBUG_DIR.mkdir(parents=True, exist_ok=True)
    print()
    print("  +--------------------------------------------------+")
    print("  |   DIAGNOSTIC DE TON PC POUR HAL 9000 ASIMOV      |")
    print("  +--------------------------------------------------+")
    print()

    import os
    check("Windows", platform.system() == "Windows", platform.platform())
    py = sys.version.split()[0]
    check("Python 3.10+", tuple(int(x) for x in py.split(".")[:2])
          >= (3, 10), f"version {py}")
    cores = os.cpu_count() or 1
    check("Processeur (2 coeurs+)", cores >= 2, f"{cores} coeurs")
    ram = ram_gb()
    check("RAM (4 Go+)", ram >= 3.5, f"{ram:.1f} Go"
          if ram else "inconnu (non-Windows ?)")
    try:
        free = shutil.disk_usage(HERE).free / (1024 ** 3)
        check("Disque libre (5 Go+)", free >= 4.5, f"{free:.1f} Go libres")
    except Exception:
        check("Disque libre", False, "illisible")
    try:
        socket.create_connection(("github.com", 443), timeout=8).close()
        check("Internet (GitHub)", True, "connexion OK")
    except Exception as exc:
        check("Internet (GitHub)", False, str(exc)[:80])
    ffmpeg = shutil.which("ffmpeg")
    check("ffmpeg (assemblage radio)", ffmpeg is not None,
          ffmpeg or "absent — fallback concat binaire (marche quand meme)")
    piper = HERE / "piper" / "fr_FR-siwis-medium.onnx"
    check("Voix locale Piper (instantanee, hors ligne)", piper.exists(),
          "prete" if piper.exists() else "absente — edge-tts / SAPI utiliseront")
    keys = HERE / "api_keys.txt"
    n_keys = 0
    if keys.exists():
        n_keys = sum(1 for l in keys.read_text(encoding="utf-8",
                                               errors="replace").splitlines()
                     if l.strip() and not l.strip().startswith("#"))
    check("Cles API Agnes (10 conseillees)", n_keys > 0,
          f"{n_keys} cle(s) detectee(s)")
    whisper = Path.home() / ".cache" / "huggingface"
    check("Modele Whisper (voix, ~500 Mo)", whisper.exists(),
          "telecharge" if whisper.exists() else "sera telecharge au 1er usage")
    venv = HERE / "venv" / "Scripts" / "python.exe"
    check("Environnement virtuel", venv.exists(), str(venv))
    try:
        n_audio = ctypes.windll.winmm.waveOutGetNumDevs()
        check("Peripherique audio present", n_audio > 0,
              f"{n_audio} sortie(s) audio — micro via navigateur, localhost:8000")
    except Exception:
        check("Peripherique audio present", False, "verification impossible")

    problems = [r for r in results if r[1] != "OK"]
    lines = [f"Rapport d'installation — {time.strftime('%d/%m/%Y %H:%M')}",
             "=" * 60]
    print("  RESULTAT DE L'ANALYSE :")
    for name, state, detail in results:
        mark = "[OK]      " if state == "OK" else "[PROBLEME]"
        print(f"    {mark} {name}" + (f"  ({detail})" if detail else ""))
        lines.append(f"{state:9} {name}  --  {detail}")
    print()
    if problems:
        print(f"  >>> {len(problems)} probleme(s) detecte(s).")
        print("  >>> Un fichier PROMPT-REPARE.txt est pret :")
        print("      data\\debug\\prompt_repare.txt")
        print("  >>> Ouvre le chat de HAL (ou n'importe quelle IA) et colle")
        print("      ce prompt : elle t'explique et te repare pas a pas.")
    else:
        print("  >>> Tout est vert : ton PC est pret pour HAL. 2001 vous")
        print("      souhaite une bonne naissance. (HAL s'allume...)")
    print()

    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")

    if problems:
        try:
            sys.path.insert(0, str(HERE))
            import debuglog
            report_txt = "\n".join(lines)
            debuglog.write_prompt_repare(
                "; ".join(f"{n} ({d})" for n, _, d in problems), report_txt)
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
