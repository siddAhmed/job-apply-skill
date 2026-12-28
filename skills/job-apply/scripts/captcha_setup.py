#!/usr/bin/env python3
"""Optional self-hosted CAPTCHA solver setup for job-apply (CaptchaKraken).

This script is opt-in: nothing is downloaded or installed unless the user says yes.

It detects the machine's capabilities (OS, Python, Node/npx, NVIDIA GPU/VRAM/compute
capability, Vulkan, free disk), recommends the best CaptchaKraken model that fits, and
installs a local pointer server:

- Linux + NVIDIA (compute capability >= 7.5): uses CaptchaKraken's official
  `npx captchakraken fetch` (vLLM) path.
- Windows / other Vulkan GPUs: builds llama.cpp's `pointer_states` helper natively and
  serving the GGUF build through llama.cpp's Vulkan backend (with an optional CPU fallback).
- macOS: not supported for automatic self-hosting yet (use the hosted API manually).

Machine config is written to the standard CaptchaKraken location
`~/.captchakraken/selfhost.json` (read by both the Python and npm clients automatically).
Workspace opt-in is recorded in `<workspace>/profile/captcha-config.json`.

Usage:
    python captcha_setup.py --detect [--json]
    python captcha_setup.py --interactive
    python captcha_setup.py --install --yes --model auto --startup on-demand
    python captcha_setup.py --status [--json]
    python captcha_setup.py --start | --stop | --disable
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import platform
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
STATE_DIR = Path(os.environ.get("CAPTCHA_KRAKEN_STATE_DIR") or (Path.home() / ".captchakraken"))
NATIVE_DIR = STATE_DIR / "native"
SELFHOST_PATH = STATE_DIR / "selfhost.json"
WORKSPACE_CONFIG_REL = Path("profile") / "captcha-config.json"
DEFAULT_PORT = 8000

CLIENT_VERSION = "5.4.0"
LLAMA_CPP_TAG = "b12819"
W64DEVKIT_VERSION = "2.12.1"
W64DEVKIT_URL = (
    "https://github.com/skeeto/w64devkit/releases/download/"
    f"v{W64DEVKIT_VERSION}/w64devkit-x64-{W64DEVKIT_VERSION}.7z.exe"
)
LLAMA_HEADERS = [
    "include/llama.h",
    "tools/mtmd/mtmd.h",
    "tools/mtmd/mtmd-helper.h",
    "ggml/include/ggml.h",
    "ggml/include/ggml-backend.h",
    "ggml/include/ggml-alloc.h",
    "ggml/include/ggml-cpp.h",
    "ggml/include/ggml-opt.h",
    "ggml/include/ggml-cpu.h",
    "ggml/include/ggml-aarch64.h",
    "ggml/include/gguf.h",
    "ggml/include/ggml-vulkan.h",
    "vendor/nlohmann/json.hpp",
]
POINTER_STATES_CPP_URL = (
    "https://raw.githubusercontent.com/CaptchaKraken/CaptchaKraken/main/native/pointer_states/pointer_states.cpp"
)

MODELS = {
    "midnight-4b-q4": {
        "key": "midnight-4b-q4",
        "title": "Midnight V2 4B Q4",
        "repo": "CaptchaKraken/MidnightV2-4B-GGUF",
        "processor_repo": "CaptchaKraken/MidnightV2-4B",
        "model_id": "CaptchaKraken/MidnightV2-4B-q4",
        "fetch_name": "MidnightV2-4B-q4",
        "files": ["Pointer-4B-Q4_K_M.gguf", "mmproj-Pointer-4B-F16.gguf", "pointer_heads.safetensors"],
        "processor_files": [
            "tokenizer.json", "tokenizer_config.json", "processor_config.json",
            "chat_template.jinja", "config.json",
        ],
        "gguf_dir": "MidnightV2-4B-GGUF",
        "processor_dir": "MidnightV2-4B",
        "min_vram_gb": 8,
        "native_download_gb": 3.4,
        "official_download_gb": 3.8,
        "score": "84% end-to-end / 75.1% real boards (4B, best free model)",
    },
    "twilight-2b-q4": {
        "key": "twilight-2b-q4",
        "title": "Twilight V2 2B Q4",
        "repo": "CaptchaKraken/TwilightV2-2B-GGUF",
        "processor_repo": "CaptchaKraken/TwilightV2-2B",
        "model_id": "CaptchaKraken/TwilightV2-2B",
        "fetch_name": "TwilightV2-2B",
        "files": [
            "TwilightV2-2B-Q4_K_M.gguf",
            "mmproj-TwilightV2-2B-F16.gguf",
            "pointer_heads.safetensors",
        ],
        "processor_files": [
            "tokenizer.json", "tokenizer_config.json", "processor_config.json",
            "chat_template.jinja", "config.json",
        ],
        "gguf_dir": "TwilightV2-2B-GGUF",
        "processor_dir": "TwilightV2-2B",
        "min_vram_gb": 8,
        "native_download_gb": 2.0,
        "official_download_gb": 4.5,
        "score": "79% end-to-end / 72.6% real boards (2B, smaller)",
    },
}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def now_local() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default != "" else ""
    try:
        raw = input(f"{prompt}{suffix}: ")
    except EOFError:
        return default
    raw = raw.strip()
    return default if raw == "" else raw


def ask_yes_no(prompt: str, default: bool = False) -> bool:
    d = "Y/n" if default else "y/N"
    raw = ask(f"{prompt} ({d})", "").strip().lower()
    if not raw:
        return default
    return raw in ("y", "yes", "true", "1")


def check_health_url(url: str, timeout: float = 2.0) -> bool:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=timeout) as r:
            return 200 <= getattr(r, "status", r.getcode()) < 300
    except Exception:
        return False


def health_url_for(server_url: str) -> str:
    base = (server_url or "").rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    return base + "/health"


def server_url_for_port(port: int) -> str:
    return f"http://127.0.0.1:{int(port)}/v1"


def find_free_port(start: int = DEFAULT_PORT) -> int:
    for port in range(start, start + 100):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return start


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default if default is not None else {}


def write_json(path: Path, data, secret: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
        if secret and os.name != "nt":
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def workspace_config_path(root: Path) -> Path:
    return root / WORKSPACE_CONFIG_REL


def read_workspace_config(root: Path) -> dict:
    data = read_json(workspace_config_path(root), {})
    return data if isinstance(data, dict) else {}


def write_workspace_config(root: Path, data: dict) -> Path:
    p = workspace_config_path(root)
    write_json(p, data)
    return p


# ---------------------------------------------------------------------------
# Capability detection
# ---------------------------------------------------------------------------
def _pci(bus_id: str) -> str:
    """nvidia-smi's 00000000:01:00.0 -> Vulkan's 0000:01:00.0."""
    domain, _, rest = (bus_id or "").strip().lower().partition(":")
    try:
        return f"{int(domain, 16):04x}:{rest}" if rest else ""
    except ValueError:
        return ""


def detect_nvidia() -> list[dict]:
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=index,name,memory.total,memory.free,compute_cap,pci.bus_id",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if r.returncode != 0:
        return []
    gpus = []
    for line in (r.stdout or "").splitlines():
        fields = [f.strip() for f in line.split(",")]
        if len(fields) != 6 or not fields[0].isdigit():
            continue
        try:
            total = int(float(fields[2]))
            free = int(float(fields[3]))
            compute = float(fields[4])
        except ValueError:
            continue
        gpus.append({
            "index": int(fields[0]),
            "name": fields[1],
            "total_mib": total,
            "free_mib": free,
            "total_gb": round(total / 1024.0, 1),
            "compute": compute,
            "pci": _pci(fields[5]),
        })
    return gpus


def detect_vulkan() -> dict:
    info = {"available": False, "devices": [], "detail": ""}
    if platform.system() == "Darwin":
        info["detail"] = "macOS uses Metal/MoltenVK; automatic self-hosting is not supported"
        return info
    if platform.system() == "Windows":
        dll = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "vulkan-1.dll"
        info["available"] = dll.is_file()
        info["detail"] = f"vulkan-1.dll {'found' if dll.is_file() else 'missing'}"
    else:
        try:
            import ctypes.util
            info["available"] = bool(ctypes.util.find_library("vulkan"))
        except Exception:
            info["available"] = bool(shutil.which("vulkaninfo"))
        info["detail"] = "libvulkan detected" if info["available"] else "libvulkan not detected"
    if not shutil.which("vulkaninfo"):
        return info
    try:
        r = subprocess.run(["vulkaninfo", "--summary"], capture_output=True, text=True, timeout=25,
                            encoding="utf-8", errors="replace")
        names = re.findall(r"^\s*deviceName\s*=\s*(.+)$", r.stdout or "", re.M)
        info["devices"] = [n.strip() for n in names if n.strip()]
        if info["devices"]:
            info["available"] = True
        info["detail"] += f"; vulkaninfo devices: {', '.join(info['devices']) or 'none'}"
    except Exception as e:
        info["detail"] += f"; vulkaninfo failed: {type(e).__name__}"
    return info


def detect_node() -> dict:
    out = {"node": None, "npx": shutil.which("npx"), "node_version": None}
    node = shutil.which("node")
    if node:
        out["node"] = node
        try:
            r = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10,
                                encoding="utf-8", errors="replace")
            out["node_version"] = (r.stdout or r.stderr or "").strip()
        except Exception:
            pass
    return out


def detect_specs() -> dict:
    system = platform.system()
    node = detect_node()
    nvidia = detect_nvidia()
    vulkan = detect_vulkan()
    disk = shutil.disk_usage(str(Path.home()))
    return {
        "os": system,
        "platform": sys.platform,
        "machine": platform.machine(),
        "python": platform.python_version(),
        "python_executable": sys.executable,
        "python_ok_311": sys.version_info >= (3, 11),
        "node": node,
        "nvidia": nvidia,
        "vulkan": vulkan,
        "disk_free_gb": round(disk.free / (1024 ** 3), 1),
        "home": str(Path.home()),
    }


def _max_vram_gb(specs: dict) -> float:
    return max([g.get("total_gb", 0) for g in specs.get("nvidia") or []] or [0.0])


def recommend_plan(specs: dict) -> dict:
    """Pick the best CaptchaKraken path + model for these specs (no side effects)."""
    system = specs["os"]
    nvidia = specs.get("nvidia") or []
    vulkan = specs.get("vulkan") or {}
    python_ok = bool(specs.get("python_ok_311"))
    npx_ok = bool((specs.get("node") or {}).get("npx"))
    vram = _max_vram_gb(specs)
    vllm_gpus = [g for g in nvidia if g.get("compute", 0) >= 7.5]

    if not python_ok:
        return {
            "backend": "unsupported",
            "model": None,
            "supported": False,
            "reason": f"Python 3.11+ is required for CaptchaKraken (found {specs.get('python')}). "
                      "Install Python 3.11/3.12 (or `uv python install 3.12`) and re-run.",
        }

    if system == "Darwin":
        return {
            "backend": "unsupported",
            "model": None,
            "supported": False,
            "reason": "Automatic self-hosting is not supported on macOS "
                      "(CaptchaKraken's one-command setup is Linux + NVIDIA; llama.cpp builds are Windows/Linux). "
                      "You can still use the CaptchaKraken hosted API manually.",
        }

    if system == "Linux" and vllm_gpus and npx_ok:
        gpu = max(vllm_gpus, key=lambda g: g.get("free_mib", 0))
        if vram >= 8:
            model = "midnight-4b-q4"
            reason = (f"NVIDIA {gpu['name']} with {gpu['total_gb']} GB VRAM and compute capability "
                      f"{gpu['compute']}: official vLLM path via `npx captchakraken fetch`.")
        else:
            model = "twilight-2b-q4"
            reason = (f"NVIDIA {gpu['name']} with {gpu['total_gb']} GB VRAM (below the 8 GB recommendation): "
                      "vLLM may be tight; consider the hosted API or a llama.cpp CPU build.")
        return {
            "backend": "vllm-official",
            "model": model,
            "supported": True,
            "gpu": gpu,
            "reason": reason,
            "estimated_disk_gb": 13.0,
        }

    if system in ("Windows", "Linux"):
        vulkan_ok = bool(vulkan.get("available"))
        if nvidia and vulkan_ok and vram >= 8:
            model = "midnight-4b-q4"
            reason = (f"{nvidia[0]['name']} with {nvidia[0]['total_gb']} GB VRAM and Vulkan: "
                      "llama.cpp Vulkan path via a locally built pointer_states helper.")
        elif vulkan_ok and nvidia and vram < 8:
            model = "twilight-2b-q4"
            reason = f"Vulkan GPU with {vram:.1f} GB VRAM (< 8 GB): smaller Twilight V2 2B Q4; CPU fallback is also available."
        elif vulkan_ok and not nvidia:
            model = "twilight-2b-q4"
            reason = "Vulkan GPU detected (non-NVIDIA): llama.cpp Vulkan path with the smaller Twilight V2 2B Q4."
        else:
            model = "twilight-2b-q4"
            reason = "No Vulkan GPU detected: llama.cpp CPU fallback (slow, but no GPU is required)."
        gpu_pci = (nvidia[0].get("pci") if nvidia else "") or ""
        return {
            "backend": "llamacpp-native",
            "model": model,
            "supported": True,
            "gpu_index": nvidia[0]["index"] if nvidia else 0,
            "gpu_pci": gpu_pci,
            "gpu_name": nvidia[0]["name"] if nvidia else None,
            "gpu_total_gb": nvidia[0]["total_gb"] if nvidia else None,
            "use_gpu": bool(vulkan_ok),
            "reason": reason,
            "estimated_disk_gb": 6.0 if model == "midnight-4b-q4" else 4.5,
        }

    return {"backend": "unsupported", "model": None, "supported": False,
            "reason": f"Unsupported platform for automatic self-hosting: {system}"}


# ---------------------------------------------------------------------------
# Status & config
# ---------------------------------------------------------------------------
def check_status(root: Path) -> dict:
    wscfg = read_workspace_config(root)
    selfhost = read_json(SELFHOST_PATH, {})
    selfhost = selfhost if isinstance(selfhost, dict) else {}
    enabled = bool(wscfg.get("enabled"))
    port = selfhost.get("port") or (wscfg.get("port") if wscfg else None) or DEFAULT_PORT
    server_url = wscfg.get("server_url") or server_url_for_port(int(port))
    health_url = health_url_for(server_url)
    healthy = check_health_url(health_url)
    client_python = wscfg.get("client_python") or ""
    if not client_python or not Path(client_python).exists():
        client_python = discover_client_python() or ""
    system = platform.system()
    platform_ok = system in ("Windows", "Linux")
    data = {
        "enabled": enabled,
        "configured": workspace_config_path(root).is_file(),
        "workspace_config": str(workspace_config_path(root)),
        "machine_config": str(SELFHOST_PATH),
        "machine_config_exists": SELFHOST_PATH.is_file(),
        "installed": SELFHOST_PATH.is_file(),
        "healthy": healthy,
        "running": healthy,
        "mode": wscfg.get("mode") or ("self_hosted" if selfhost else None),
        "server_url": server_url,
        "health_url": health_url,
        "port": int(port),
        "engine": wscfg.get("engine") or selfhost.get("engine"),
        "model": wscfg.get("model") or selfhost.get("title") or selfhost.get("model"),
        "startup": wscfg.get("startup") or selfhost.get("startup"),
        "auto_start": bool(wscfg.get("auto_start", True)),
        "client_python": client_python or None,
        "launcher": wscfg.get("launcher") or (str(NATIVE_DIR / "captchakraken_server.py")
                                                if (NATIVE_DIR / "captchakraken_server.py").is_file() else None),
        "native_dir": str(NATIVE_DIR),
        "platform_supported": platform_ok,
    }
    if enabled and healthy:
        data["message"] = f"CAPTCHA solver enabled and healthy at {health_url}"
    elif enabled and not healthy:
        data["message"] = f"CAPTCHA solver enabled but the local server is not responding at {health_url}"
    elif healthy:
        data["message"] = f"Local CaptchaKraken server is running at {health_url} but not enabled for this workspace"
    else:
        data["message"] = "Optional CAPTCHA solver not enabled (default off)"
    return data


def discover_client_python() -> str | None:
    """Find a Python interpreter that can import the captchakraken client."""
    candidates = []
    override = (os.environ.get("CAPTCHA_KRAKEN_PYTHON") or "").strip()
    if override:
        candidates.append(override)
    if os.name == "nt":
        candidates += [
            str(NATIVE_DIR / ".venv" / "Scripts" / "python.exe"),
            str(STATE_DIR / "runtime" / "bin" / "python.exe"),
        ]
    else:
        candidates += [
            str(NATIVE_DIR / ".venv" / "bin" / "python"),
            str(STATE_DIR / "runtime" / "bin" / "python"),
        ]
    candidates.append(sys.executable)
    for py in candidates:
        if not py or not Path(py).exists():
            continue
        try:
            r = subprocess.run([py, "-c", "import captchakraken"], capture_output=True, timeout=20)
            if r.returncode == 0:
                return py
        except Exception:
            continue
    return None


# ---------------------------------------------------------------------------
# Downloads / extraction
# ---------------------------------------------------------------------------
def http_download(url: str, dest: Path, label: str = "", min_bytes: int = 1024) -> Path:
    dest = Path(dest)
    if dest.is_file() and dest.stat().st_size >= min_bytes:
        print(f"  [cached] {dest.name} ({dest.stat().st_size / 1e6:.1f} MB)", flush=True)
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    headers = {"User-Agent": "job-apply-skill-captcha-setup/1.0"}
    hf_token = (os.environ.get("HF_TOKEN") or "").strip()
    if hf_token and "huggingface.co" in url:
        headers["Authorization"] = f"Bearer {hf_token}"
    print(f"  downloading {label or dest.name} -> {dest}", flush=True)
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            got = 0
            last_pct = -10
            while True:
                chunk = r.read(1024 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                if total:
                    pct = int(got * 100 / total)
                    if pct >= last_pct + 10:
                        print(f"    {pct}% ({got / 1e6:.0f}/{total / 1e6:.0f} MB)", flush=True)
                        last_pct = pct
        if tmp.stat().st_size < min_bytes:
            raise RuntimeError(f"downloaded file is too small ({tmp.stat().st_size} bytes): {url}")
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return dest


def extract_archive(archive: Path, dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    name = archive.name.lower()
    if name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            z.extractall(dest)
    elif name.endswith((".tar.gz", ".tgz", ".tar")):
        with tarfile.open(archive) as t:
            t.extractall(dest)
    else:
        raise RuntimeError(f"Unsupported archive: {archive}")
    return dest


def _find_file(root: Path, pattern: str) -> Path | None:
    matches = sorted(root.rglob(pattern))
    return matches[0] if matches else None


def _gpp_version(gpp: str) -> int:
    try:
        r = subprocess.run([gpp, "--version"], capture_output=True, text=True, timeout=15,
                            encoding="utf-8", errors="replace")
        m = re.search(r"(\d+)\.(\d+)", r.stdout or "")
        return int(m.group(1)) if m else 0
    except Exception:
        return 0


def find_compiler() -> str:
    override = (os.environ.get("CAPTCHA_CXX") or "").strip()
    candidates = []
    if override:
        candidates.append(override)
    candidates += [shutil.which("g++"), shutil.which("c++")]
    if os.name == "nt":
        candidates += [
            r"C:\msys64\mingw64\bin\g++.exe",
            str(NATIVE_DIR / "w64devkit" / "w64devkit" / "bin" / "g++.exe"),
            str(NATIVE_DIR / "w64devkit" / "bin" / "g++.exe"),
        ]
    for c in candidates:
        if not c or not Path(c).exists():
            continue
        major = _gpp_version(c)
        # MSYS2 GCC 10.3 produced crashing binaries for pointer_states; require GCC 13+ on Windows.
        if os.name == "nt" and major < 13:
            continue
        if major >= 10:
            return c
    if os.name != "nt":
        raise RuntimeError("No C++ compiler found. Install g++ (e.g. `sudo apt install build-essential`).")
    # Download portable w64devkit (GCC 16.2) into the native dir.
    print("No suitable C++ compiler (GCC 13+) found; downloading portable w64devkit ...", flush=True)
    sfx = NATIVE_DIR / f"w64devkit-x64-{W64DEVKIT_VERSION}.7z.exe"
    http_download(W64DEVKIT_URL, sfx, label="w64devkit", min_bytes=10_000_000)
    out_dir = NATIVE_DIR / "w64devkit"
    out_dir.mkdir(parents=True, exist_ok=True)
    seven = (shutil.which("7z") or shutil.which("7za")
             or (r"C:\Program Files\7-Zip\7z.exe" if Path(r"C:\Program Files\7-Zip\7z.exe").exists() else None))
    if not seven:
        # 7zr.exe is the tiny standalone 7-Zip console extractor published by 7-zip.org.
        seven_path = NATIVE_DIR / "7zr.exe"
        if not seven_path.is_file():
            http_download("https://www.7-zip.org/a/7zr.exe", seven_path, label="7zr.exe", min_bytes=200_000)
        seven = str(seven_path)
    subprocess.run([seven, "x", "-y", f"-o{out_dir}", str(sfx)], check=True)
    found = _find_file(out_dir, "g++.exe")
    if not found:
        raise RuntimeError(f"w64devkit extracted but g++.exe was not found under {out_dir}")
    return str(found)


# ---------------------------------------------------------------------------
# Native llama.cpp path
# ---------------------------------------------------------------------------
def ensure_llama_runtime(specs: dict) -> dict:
    is_win = specs["os"] == "Windows"
    NATIVE_DIR.mkdir(parents=True, exist_ok=True)
    include_dir = NATIVE_DIR / "include"
    vendor_dir = include_dir / "vendor" / "nlohmann"
    vendor_dir.mkdir(parents=True, exist_ok=True)

    tag = LLAMA_CPP_TAG
    if is_win:
        asset = f"llama-{tag}-bin-win-vulkan-x64.zip"
    else:
        asset = f"llama-{tag}-bin-ubuntu-vulkan-x64.tar.gz"
    url = f"https://github.com/ggml-org/llama.cpp/releases/download/{tag}/{asset}"
    archive = NATIVE_DIR / asset
    http_download(url, archive, label=f"llama.cpp {tag} ({asset})", min_bytes=5_000_000)
    llama_dir = NATIVE_DIR / f"llama-{tag}"
    need_extract = not _find_file(llama_dir, "llama.dll" if is_win else "libllama.so")
    if need_extract:
        print(f"  extracting {archive.name} ...", flush=True)
        extract_archive(archive, llama_dir)

    # Headers from the matching llama.cpp tag.
    for rel in LLAMA_HEADERS:
        dest = include_dir / Path(rel).relative_to("include") if rel.startswith("include/") else None
        if rel.startswith("ggml/include/"):
            dest = include_dir / rel.split("ggml/include/", 1)[1]
        elif rel == "vendor/nlohmann/json.hpp":
            dest = vendor_dir / "json.hpp"
        elif rel.startswith("tools/mtmd/"):
            dest = include_dir / rel.split("tools/mtmd/", 1)[1]
        if dest is None:
            dest = include_dir / Path(rel).name
        raw = f"https://raw.githubusercontent.com/ggml-org/llama.cpp/{tag}/{rel}"
        if not (dest.is_file() and dest.stat().st_size > 100):
            try:
                http_download(raw, dest, label=rel, min_bytes=20)
            except Exception as e:
                if rel == "ggml/include/ggml-aarch64.h":
                    dest.write_text("", encoding="utf-8")  # optional on some tags
                else:
                    raise RuntimeError(f"Failed to download llama.cpp header {rel}: {e}")

    # pointer_states.cpp from CaptchaKraken.
    src = NATIVE_DIR / "pointer_states.cpp"
    http_download(POINTER_STATES_CPP_URL, src, label="pointer_states.cpp", min_bytes=1000)

    gpp = find_compiler()
    print(f"  compiling pointer_states with {gpp} ...", flush=True)
    exe = NATIVE_DIR / ("pointer_states.exe" if is_win else "pointer_states")
    if is_win:
        # Put every llama.cpp DLL next to the exe so ggml can load its Vulkan/CPU backends.
        dlls = sorted(llama_dir.rglob("*.dll"))
        for d in dlls:
            shutil.copy2(str(d), str(NATIVE_DIR / d.name))
        native_dll_dir = NATIVE_DIR
        cmd = [
            gpp, "-std=c++17", "-O2", str(src),
            "-I", str(include_dir), "-I", str(include_dir / "vendor"),
            "-L", str(native_dll_dir),
            "-l:llama.dll", "-l:mtmd.dll", "-l:ggml.dll", "-l:ggml-base.dll",
            "-static-libstdc++", "-static-libgcc",
            "-o", str(exe),
        ]
    else:
        libs = sorted(llama_dir.rglob("*.so*"))
        for lib in libs:
            if lib.is_file():
                shutil.copy2(str(lib), str(NATIVE_DIR / lib.name))
        cmd = [
            gpp, "-std=c++17", "-O2", str(src),
            "-I", str(include_dir), "-I", str(include_dir / "vendor"),
            "-L", str(NATIVE_DIR),
            "-l:libllama.so", "-l:libmtmd.so", "-l:libggml.so", "-l:libggml-base.so",
            "-Wl,-rpath,$ORIGIN", "-o", str(exe),
        ]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0 or not exe.exists():
        raise RuntimeError(f"Compiling pointer_states failed ({r.returncode}):\n{r.stderr[-2000:]}")
    print(f"  built {exe}", flush=True)
    return {"exe": str(exe), "llama_dir": str(llama_dir)}


def model_paths(model_key: str) -> tuple[Path, Path]:
    m = MODELS[model_key]
    return NATIVE_DIR / "models" / m["gguf_dir"], NATIVE_DIR / "models" / m["processor_dir"]


def ensure_model(model_key: str) -> tuple[Path, Path]:
    m = MODELS[model_key]
    gguf_dir = NATIVE_DIR / "models" / m["gguf_dir"]
    proc_dir = NATIVE_DIR / "models" / m["processor_dir"]
    gguf_dir.mkdir(parents=True, exist_ok=True)
    proc_dir.mkdir(parents=True, exist_ok=True)
    for name in m["files"]:
        url = f"https://huggingface.co/{m['repo']}/resolve/main/{name}"
        http_download(url, gguf_dir / name, label=f"{m['repo']}/{name}", min_bytes=1_000_000)
    for name in m["processor_files"]:
        url = f"https://huggingface.co/{m['processor_repo']}/resolve/main/{name}"
        try:
            http_download(url, proc_dir / name, label=f"{m['processor_repo']}/{name}", min_bytes=10)
        except Exception as e:
            print(f"  warning: could not download processor file {name}: {e}", flush=True)
    return gguf_dir, proc_dir


def venv_python_path(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def ensure_venv() -> Path:
    venv_dir = NATIVE_DIR / ".venv"
    py = venv_python_path(venv_dir)
    if not py.exists():
        print(f"  creating Python venv at {venv_dir} ...", flush=True)
        venv_dir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], check=True)
    marker = venv_dir / f".captchakraken-deps-{CLIENT_VERSION}"
    if marker.is_file():
        print(f"  [cached] captchakraken dependencies in {venv_dir}", flush=True)
        return py
    print("  installing CPU torch + captchakraken[serve-llamacpp,attach] "
          "(this downloads ~1 GB and can take a few minutes) ...", flush=True)
    subprocess.run([str(py), "-m", "pip", "install", "--quiet", "--upgrade", "pip"], check=True)
    subprocess.run([str(py), "-m", "pip", "install", "torch==2.13.0", "torchvision==0.28.0",
                    "--index-url", "https://download.pytorch.org/whl/cpu"], check=True)
    subprocess.run([str(py), "-m", "pip", "install",
                    f"captchakraken[serve-llamacpp,attach]=={CLIENT_VERSION}"], check=True)
    marker.write_text(now_local() + "\n", encoding="utf-8")
    return py


def copy_launcher(venv_py: Path) -> Path:
    src = SCRIPTS_DIR / "captchakraken_server.py"
    dst = NATIVE_DIR / "captchakraken_server.py"
    NATIVE_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(str(src), str(dst))
    if os.name == "nt":
        cmd = NATIVE_DIR / "captchakraken_server.cmd"
        cmd.write_text(
            "@echo off\r\n"
            f"\"{venv_py}\" \"{dst}\" %*\r\n",
            encoding="utf-8",
        )
    return dst


def build_selfhost(model_key: str, gguf_dir: Path, proc_dir: Path, pointer_exe: Path,
                    gpu: dict | None, port: int, existing: dict) -> dict:
    m = MODELS[model_key]
    key = existing.get("key") if isinstance(existing.get("key"), str) and len(existing.get("key")) >= 32 \
        else secrets.token_hex(32)
    cfg = {
        "model": m["model_id"],
        "title": m["title"],
        "model_path": str(gguf_dir),
        "processor_path": str(proc_dir),
        "pointer_states": str(pointer_exe),
        "quant": "Q4_K_M",
        "gpu": int(gpu["index"]) if gpu else 0,
        "gpu_name": (gpu or {}).get("name") or "CPU",
        "gpu_pci": (gpu or {}).get("pci") or "",
        "engine": "llamacpp",
        "startup": "first-solve",
        "port": int(port),
        "key": key,
        "gpu_memory_utilization": 0.72,
        "max_cudagraph_capture_size": 16,
    }
    write_json(SELFHOST_PATH, cfg, secret=True)
    return cfg


# ---------------------------------------------------------------------------
# Install
# ---------------------------------------------------------------------------
def _write_enabled_workspace_config(root: Path, *, model_key: str, backend: str, engine: str,
                                     server_url: str, startup: str, client_python: str | None,
                                     extra: dict | None = None) -> dict:
    m = MODELS.get(model_key, {})
    data = {
        "enabled": True,
        "mode": "self_hosted",
        "engine": engine,
        "model": m.get("title") or model_key,
        "model_key": model_key,
        "server_url": server_url,
        "startup": startup,
        "auto_start": True,
        "client_python": client_python,
        "installed_at": now_local(),
        "setup_version": 1,
    }
    if extra:
        data.update(extra)
    write_workspace_config(root, data)
    return data


def install(root: Path, model_key: str, startup: str, *, yes: bool = False, wait_s: int = 180) -> bool:
    specs = detect_specs()
    plan = recommend_plan(specs)
    if not plan.get("supported"):
        print(f"ERROR: {plan.get('reason')}", file=sys.stderr)
        return False
    if model_key == "auto":
        model_key = plan["model"]
    model = MODELS[model_key]
    existing_selfhost = read_json(SELFHOST_PATH, {})
    existing_selfhost = existing_selfhost if isinstance(existing_selfhost, dict) else {}
    existing_health = health_url_for(server_url_for_port(int(existing_selfhost.get("port") or DEFAULT_PORT)))

    if existing_selfhost and check_health_url(existing_health):
        print(f"\nFound an existing healthy CaptchaKraken server at {existing_health}; reusing it.", flush=True)
        client_py = discover_client_python()
        _write_enabled_workspace_config(
            root, model_key=model_key, backend=plan["backend"], engine=existing_selfhost.get("engine") or "llamacpp",
            server_url=server_url_for_port(int(existing_selfhost.get("port") or DEFAULT_PORT)),
            startup=startup, client_python=client_py,
            extra={"launcher": str(NATIVE_DIR / "captchakraken_server.py")
                   if (NATIVE_DIR / "captchakraken_server.py").is_file() else None},
        )
        print(f"Enabled optional CAPTCHA solving for this workspace "
              f"({workspace_config_path(root)}).", flush=True)
        return True

    print(f"\nInstalling CaptchaKraken ({model['title']}) for this machine ...", flush=True)

    if plan["backend"] == "vllm-official":
        npx = (specs.get("node") or {}).get("npx") or shutil.which("npx")
        gpu = plan.get("gpu") or {}
        fetch_startup = "always" if startup == "login" else "first-solve"
        cmd = [npx, "-y", f"captchakraken@{CLIENT_VERSION}", "fetch", "--yes",
               "--model", model["fetch_name"], "--gpu", str(gpu.get("index", 0)),
               "--startup", fetch_startup]
        print("Running:", " ".join(cmd), flush=True)
        r = subprocess.run(cmd)
        if r.returncode != 0:
            print(f"ERROR: `captchakraken fetch` failed with exit code {r.returncode}", file=sys.stderr)
            return False
        selfhost = read_json(SELFHOST_PATH, {})
        port = int(selfhost.get("port") or DEFAULT_PORT)
        _write_enabled_workspace_config(
            root, model_key=model_key, backend=plan["backend"], engine="vllm",
            server_url=server_url_for_port(port), startup=startup,
            client_python=discover_client_python(),
        )
        print(f"Enabled optional CAPTCHA solving for this workspace "
              f"({workspace_config_path(root)}).", flush=True)
        return True

    # ---- Native llama.cpp path (Windows / Vulkan Linux) ----
    print("[1/5] llama.cpp Vulkan runtime + pointer_states ...", flush=True)
    rt = ensure_llama_runtime(specs)
    print("[2/5] model weights ...", flush=True)
    gguf_dir, proc_dir = ensure_model(model_key)
    print("[3/5] Python serving environment ...", flush=True)
    venv_py = ensure_venv()
    print("[4/5] configuration ...", flush=True)
    launcher = copy_launcher(venv_py)
    existing_port = int(existing_selfhost.get("port") or 0)
    port = existing_port if existing_port and find_free_port(existing_port) == existing_port else find_free_port(DEFAULT_PORT)
    gpu = None
    if plan.get("gpu_pci") and plan.get("gpu_name"):
        gpu = {"index": int(plan.get("gpu_index", 0)), "name": plan["gpu_name"],
               "pci": plan.get("gpu_pci")}
    cfg = build_selfhost(model_key, gguf_dir, proc_dir, Path(rt["exe"]), gpu, port, existing_selfhost)

    print("[5/5] starting the local server ...", flush=True)
    r = subprocess.run([str(venv_py), str(launcher), "start", "--wait", str(wait_s)])
    if r.returncode != 0:
        print("ERROR: the local CaptchaKraken server did not become healthy.", file=sys.stderr)
        return False

    _write_enabled_workspace_config(
        root, model_key=model_key, backend=plan["backend"], engine="llamacpp",
        server_url=server_url_for_port(port), startup=startup,
        client_python=str(venv_py), extra={"launcher": str(launcher)},
    )
    print(f"Enabled optional CAPTCHA solving for this workspace "
          f"({workspace_config_path(root)}).", flush=True)
    return True


# ---------------------------------------------------------------------------
# Human-readable output
# ---------------------------------------------------------------------------
def print_specs(specs: dict, plan: dict) -> None:
    print("System detected:")
    print(f"  OS:      {specs.get('os')} ({specs.get('machine')})")
    print(f"  Python:  {specs.get('python')} ({'OK, 3.11+' if specs.get('python_ok_311') else 'needs 3.11+'})")
    node = specs.get("node") or {}
    print(f"  Node:    {node.get('node_version') or 'not found'}; npx: {'yes' if node.get('npx') else 'no'}")
    nvidia = specs.get("nvidia") or []
    if nvidia:
        for g in nvidia:
            print(f"  NVIDIA:  GPU {g['index']} {g['name']} — {g['total_gb']} GB VRAM, "
                  f"compute capability {g['compute']}, PCI {g['pci']}")
    else:
        print("  NVIDIA:  none detected")
    vulkan = specs.get("vulkan") or {}
    print(f"  Vulkan:  {'yes' if vulkan.get('available') else 'no'} ({vulkan.get('detail', '')})")
    print(f"  Disk:    {specs.get('disk_free_gb')} GB free in home directory")
    print("\nRecommended:")
    if plan.get("supported"):
        m = MODELS[plan["model"]]
        print(f"  Backend: {plan['backend']}")
        print(f"  Model:   {m['title']} — {m['score']}")
        print(f"  Disk:    ~{plan.get('estimated_disk_gb', m['native_download_gb'])} GB needed")
        print(f"  Why:     {plan.get('reason')}")
    else:
        print(f"  Not available automatically: {plan.get('reason')}")


def print_status(status: dict) -> None:
    print("CAPTCHA solver status:")
    print(f"  Enabled:    {'yes' if status.get('enabled') else 'no'}")
    print(f"  Running:    {'yes' if status.get('healthy') else 'no'}")
    print(f"  Endpoint:   {status.get('server_url')}")
    print(f"  Health:     {status.get('health_url')}")
    print(f"  Model:      {status.get('model') or '-'}")
    print(f"  Engine:     {status.get('engine') or '-'}")
    print(f"  Workspace:  {status.get('workspace_config')}")
    print(f"  Machine:    {status.get('machine_config')}")
    print(f"  Message:    {status.get('message')}")


# ---------------------------------------------------------------------------
# Interactive wizard
# ---------------------------------------------------------------------------
def run_interactive(root: Path, *, model_arg: str = "auto", startup_arg: str | None = None,
                     yes: bool = False, show_header: bool = True) -> int:
    specs = detect_specs()
    plan = recommend_plan(specs)
    status = check_status(root)
    if show_header:
        print("\n=== Optional: self-hosted CAPTCHA solving (CaptchaKraken) ===")
        print("This can solve CAPTCHA widgets (reCAPTCHA, hCaptcha, Turnstile, GeeTest, ...) on job")
        print("application pages using a local vision model. Board images stay on this PC in local mode.")
        print("It downloads a model and uses your GPU/VRAM (or CPU). It is OFF by default.\n")
    print_specs(specs, plan)
    if not plan.get("supported"):
        print("\nSkipping: this machine is not supported for automatic self-hosting.")
        return 0
    print()
    if not yes:
        if status.get("enabled") and status.get("healthy"):
            print("Optional CAPTCHA solving is already enabled and healthy.")
            if not ask_yes_no("Reconfigure the CAPTCHA solver?", default=False):
                print("Keeping the current CAPTCHA solver configuration.")
                return 0
        if not ask_yes_no("Enable optional self-hosted CAPTCHA solving?", default=False):
            print("Skipped. The skill will keep the solver disabled (best-effort manual/vision only).")
            return 0

    model_key = plan["model"]
    if model_arg != "auto":
        model_key = model_arg
    elif not yes:
        print()
        print("Models that fit (Q4 builds):")
        for i, (k, m) in enumerate(MODELS.items(), 1):
            mark = " (recommended)" if k == plan["model"] else ""
            print(f"  {i}. {m['title']} — {m['score']}{mark}")
        choice = ask(f"Choose a model [1-{len(MODELS)} or name]", str(list(MODELS).index(plan["model"]) + 1))
        keys = list(MODELS)
        if choice.isdigit() and 1 <= int(choice) <= len(keys):
            model_key = keys[int(choice) - 1]
        elif choice in MODELS:
            model_key = choice

    startup = startup_arg or ("on-demand" if not ask_yes_no(
        "\nStart the solver automatically at login? (No = start on first solve when needed)", default=False) else "login")

    m = MODELS[model_key]
    print(f"\nChosen: {m['title']} ({m['score']})")
    print(f"Approx download: {m['native_download_gb']} GB model + ~1 GB Python env")
    if not ask_yes_no("Proceed with download and setup?", default=True):
        print("Cancelled. Nothing was changed.")
        return 0
    ok = install(root, model_key, startup, yes=True)
    if ok:
        st = check_status(root)
        print_status(st)
        print("\nTest it (optional): open a captcha demo page and run `scripts/solve_captcha.py --cdp http://127.0.0.1:9222 --url-contains captcha --json`.")
    return 0 if ok else 1


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Optional self-hosted CAPTCHA solver setup (CaptchaKraken).")
    ap.add_argument("--root", default=os.environ.get("JOB_AUTOMATION_ROOT") or str(Path.cwd()),
                     help="Workspace root (default: cwd or JOB_AUTOMATION_ROOT)")
    ap.add_argument("--detect", action="store_true", help="Detect system specs and recommend a model")
    ap.add_argument("--interactive", action="store_true", help="Interactive opt-in setup wizard")
    ap.add_argument("--install", action="store_true", help="Install using flags (non-interactive)")
    ap.add_argument("--status", action="store_true", help="Show CAPTCHA solver status")
    ap.add_argument("--start", action="store_true", help="Start the local solver server")
    ap.add_argument("--stop", action="store_true", help="Stop the local solver server")
    ap.add_argument("--disable", action="store_true", help="Disable CAPTCHA solving for this workspace")
    ap.add_argument("--model", default="auto", choices=["auto", *MODELS.keys()],
                     help="Model for --interactive/--install (default: auto)")
    ap.add_argument("--startup", choices=["on-demand", "login"], default=None,
                     help="Start on first solve (on-demand) or at login")
    ap.add_argument("--yes", action="store_true", help="Skip confirmation prompts")
    ap.add_argument("--wait", type=int, default=int(os.environ.get("CAPTCHA_KRAKEN_STARTUP_TIMEOUT", "180")),
                     help="Seconds to wait for the local server to become healthy")
    ap.add_argument("--json", action="store_true", help="Machine-readable JSON output")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()

    if args.detect:
        specs = detect_specs()
        plan = recommend_plan(specs)
        if args.json:
            print(json.dumps({"specs": specs, "recommendation": plan}, indent=2, ensure_ascii=False))
        else:
            print_specs(specs, plan)
        return 0

    if args.interactive:
        return run_interactive(root, model_arg=args.model, startup_arg=args.startup, yes=args.yes)

    if args.install:
        show = detect_specs()
        plan = recommend_plan(show)
        if not plan.get("supported"):
            print(f"ERROR: {plan.get('reason')}", file=sys.stderr)
            return 1
        if not args.yes:
            print_specs(show, plan)
            if not ask_yes_no("Install this CaptchaKraken solver?", default=False):
                print("Cancelled.")
                return 0
        return 0 if install(root, args.model, args.startup or "on-demand", yes=args.yes, wait_s=args.wait) else 1

    if args.disable:
        cfg = read_workspace_config(root)
        cfg["enabled"] = False
        cfg["disabled_at"] = now_local()
        write_workspace_config(root, cfg)
        print(f"Disabled CAPTCHA solving for this workspace ({workspace_config_path(root)}).")
        return 0

    if args.stop:
        launcher = NATIVE_DIR / "captchakraken_server.py"
        py = venv_python_path(NATIVE_DIR / ".venv")
        if py.exists() and launcher.exists():
            return subprocess.run([str(py), str(launcher), "stop"]).returncode
        # Official Linux install: best-effort via captchakraken CLI
        if shutil.which("captchakraken"):
            return subprocess.run(["captchakraken", "stop"]).returncode
        print("No local CaptchaKraken launcher found; nothing to stop.")
        return 0

    if args.start:
        launcher = NATIVE_DIR / "captchakraken_server.py"
        py = venv_python_path(NATIVE_DIR / ".venv")
        if py.exists() and launcher.exists():
            rc = subprocess.run([str(py), str(launcher), "start", "--wait", str(args.wait)]).returncode
            if rc == 0:
                print_status(check_status(root))
            return rc
        if shutil.which("captchakraken"):
            rc = subprocess.run(["captchakraken", "start"]).returncode
            if rc == 0:
                print_status(check_status(root))
            return rc
        print("No local CaptchaKraken launcher found; run `captcha_setup.py --interactive` first.",
              file=sys.stderr)
        return 1

    status = check_status(root)
    if args.json:
        print(json.dumps(status, indent=2, ensure_ascii=False))
    else:
        print_status(status)
    return 0


if __name__ == "__main__":
    sys.exit(main())
