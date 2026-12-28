# Optional CAPTCHA Solving (CaptchaKraken)

The job-apply skill can solve CAPTCHA widgets on job application pages with a **local,
self-hosted** [CaptchaKraken](https://github.com/CaptchaKraken/CaptchaKraken) pointer model.
It is **off by default** and nothing is downloaded until the user opts in.

Use it on sites you are entitled to automate and within their terms.

## 1. Enable it (interactive)

```bash
if [ -x .venv/Scripts/python.exe ]; then PY=.venv/Scripts/python.exe; elif [ -x .venv/bin/python ]; then PY=.venv/bin/python; else PY=python; fi
"$PY" "$SKILL_DIR/scripts/captcha_setup.py" --interactive
```

The wizard:
1. Detects your OS, Python (3.11+ needed), Node/npx, NVIDIA GPU / VRAM / compute
   capability, Vulkan support and free disk space.
2. Recommends the best model that fits your machine:
   | Machine | Backend | Recommended model |
   |---|---|---|
   | Linux + NVIDIA, compute capability 7.5+, 8 GB+ VRAM | Official `captchakraken fetch` (vLLM) | Midnight V2 4B Q4 (3.8 GB download) |
   | Linux + NVIDIA, 16 GB+ VRAM | Official `captchakraken fetch` (vLLM) | Midnight V2 4B Q4 by default; `npx captchakraken fetch --model MidnightV2-4B` for full precision |
   | Windows / Linux with a Vulkan GPU, 8 GB+ VRAM | llama.cpp Vulkan (`pointer_states` built locally) | Midnight V2 4B Q4 (2.7 GB + 0.67 GB + 37 MB) |
   | Vulkan GPU with less than 8 GB VRAM | llama.cpp Vulkan | Twilight V2 2B Q4 (1.27 GB + 0.67 GB + 29 MB) |
   | No Vulkan GPU | llama.cpp CPU fallback (slow) | Twilight V2 2B Q4 |
   | macOS | Not supported automatically | Use CaptchaKraken's hosted API manually |
3. Asks for confirmation, downloads the model and serving environment, writes the config,
   and starts the local server.
4. Writes:
   - `~/.captchakraken/selfhost.json` — standard CaptchaKraken machine config (port, key,
     model paths, GPU PCI address). Both the Python and npm CaptchaKraken clients read it.
   - `<workspace>/profile/captcha-config.json` — the workspace opt-in (`enabled: true`),
     endpoint and chosen model.

Approximate disk use:
- Native llama.cpp (Windows): ~5–6 GB total (model ~3.4 GB + Python env ~1–2 GB).
- Official Linux vLLM: ~12–13 GB (serving stack ~8 GB + model ~3.8 GB).

## 2. Check, start, stop, disable

```bash
"$PY" "$SKILL_DIR/scripts/captcha_setup.py" --status
"$PY" "$SKILL_DIR/scripts/captcha_setup.py" --detect
"$PY" "$SKILL_DIR/scripts/captcha_setup.py" --start
"$PY" "$SKILL_DIR/scripts/captcha_setup.py" --stop
"$PY" "$SKILL_DIR/scripts/captcha_setup.py" --disable
```

`--detect --json` and `--status --json` are machine-readable.

On the native path the launcher is `~/.captchakraken/native/captchakraken_server.py`
(with `captchakraken_server.cmd` on Windows):

```bash
~/.captchakraken/native/.venv/Scripts/python.exe ~/.captchakraken/native/captchakraken_server.py status
~/.captchakraken/native/.venv/Scripts/python.exe ~/.captchakraken/native/captchakraken_server.py start --wait 180
```

On the official Linux vLLM path, use the standard commands:

```bash
captchakraken status
captchakraken start
captchakraken stop
```

## 3. Solve a CAPTCHA in the running browser

```bash
"$PY" "$SKILL_DIR/scripts/solve_captcha.py" --cdp http://127.0.0.1:9222 --url-contains "/apply" --json
```

- Exit `0`: solved (`{"solved": true, ...}`).
- Exit `1`: solver ran but failed (see `error`).
- Exit `3`: solver is disabled for this workspace (run `--interactive` to enable).
- Exit `4`: local server is not reachable / could not be started.

The wrapper uses a Python environment with `captchakraken` when it finds one, and falls back
to the npm CLI (`npx -y -p captchakraken@5.4.0 -p playwright-core@1.66.0 captchakraken attach`).
Both automatically use `~/.captchakraken/selfhost.json`.

During `apply.py`, the harness detects CAPTCHA widgets before and after clicking Submit,
calls the solver when enabled, and saves `captcha-<stage>.json` next to the job files.

## 4. Privacy / data flow

- **Self-hosted local mode:** the browser sends the CAPTCHA board screenshot to
  `http://127.0.0.1:<port>` only. The model, vision encoder and pointer heads run on this
  machine. No CAPTCHA data is sent to `api.captchakraken.com`.
- **Hosted API mode** (manual configuration with a `captchakraken.com` API key): board images
  are sent to `https://api.captchakraken.com/v1`.

## 5. Troubleshooting

- **"captchakraken fetch" refuses on Windows**: expected. The official one-command fetch is
  Linux + NVIDIA only; the installer builds llama.cpp's `pointer_states` helper natively
  instead (`llama.cpp` `b12819` Windows Vulkan DLLs + headers).
- **Windows compiler crashes during inference**: GCC 13+ is required for `pointer_states.cpp`
  (w64devkit GCC 16.2 is downloaded automatically when no suitable compiler is present).
  Older MSYS2 GCC 10.3 produced binaries that crashed with `0xC0000005` / `0xC0000374`.
- **Out of VRAM**: stop other GPU jobs, or choose Twilight V2 2B Q4 / CPU fallback.
- **Vulkan missing on Linux**: `sudo apt install libvulkan1`. On Windows the NVIDIA driver
  provides `vulkan-1.dll`.
- **"pointer_states --list-devices" shows no GPU**: check `vulkaninfo --summary`; on Ubuntu
  the NVIDIA Vulkan part is in `libnvidia-gl-<driver>`.
- **Login/security walls**: the solver only solves CAPTCHA widgets on an already-open job
  application form. It does not create accounts or bypass login/SSO/email verification.

## 6. Uninstall

```bash
"$PY" "$SKILL_DIR/scripts/captcha_setup.py" --disable
"$PY" "$SKILL_DIR/scripts/captcha_setup.py" --stop
rm -rf ~/.captchakraken
rm -f <workspace>/profile/captcha-config.json
```

The skill works without this feature; the setup check reports it as optional and never
blocks `ready`.
