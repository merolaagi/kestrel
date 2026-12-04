#!/bin/bash
# Set up a Mac as a Merolaagi workstation: developer tools, Homebrew, Python with the science and ML stack,
# Node, the usual command-line tools, the Kestrel repo, and Kestrel Desktop. Safe to run again: it skips what is
# already there and carries on past anything that fails, then prints a summary.
#
#   curl -fsSLO https://raw.githubusercontent.com/merolaagi/kestrel/main/scripts/setup-workstation.sh
#   bash setup-workstation.sh
#
# Options: --no-ml (skip PyTorch, MLX and Transformers), --no-apps (skip the desktop apps), --no-kestrel
set -uo pipefail

ML=1; APPS=1; KESTREL=1
for a in "$@"; do case "$a" in --no-ml) ML=0;; --no-apps) APPS=0;; --no-kestrel) KESTREL=0;; esac; done
LOG="$HOME/workstation-setup.log"
SITES="$HOME/Sites"
VENV="$HOME/.venvs/work"
PYV=3.13
OK=(); FAILED=()
exec > >(tee -a "$LOG") 2>&1
echo "==== $(date) workstation setup on $(scutil --get ComputerName 2>/dev/null || hostname) ($(sw_vers -productVersion), $(uname -m))"

step() { echo; echo "== $1"; }
did() { OK+=("$1"); }
fail() { echo "  ! $1"; FAILED+=("$1"); }
have() { command -v "$1" >/dev/null 2>&1; }

[ "$(uname -s)" = "Darwin" ] || { echo "This script is for macOS."; exit 1; }
[ "$(uname -m)" = "arm64" ] || echo "Note: this is not an Apple silicon Mac; some packages may differ."

# Ask for the password once and keep sudo alive while the script runs (Homebrew and some apps need it).
step "Administrator password (asked once)"
sudo -v && { while true; do sudo -n true; sleep 50; kill -0 "$$" 2>/dev/null || exit; done 2>/dev/null & }

step "Xcode command-line tools (compilers, git)"
if xcode-select -p >/dev/null 2>&1; then echo "  already installed"; did "Command-line tools"
else
  xcode-select --install 2>/dev/null || true
  echo "  A window asks to install the command-line tools: click Install. Waiting for it to finish…"
  until xcode-select -p >/dev/null 2>&1; do sleep 10; done
  did "Command-line tools"
fi

step "Homebrew"
if ! have brew && [ ! -x /opt/homebrew/bin/brew ]; then
  NONINTERACTIVE=1 /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" || fail "Homebrew install"
fi
if [ -x /opt/homebrew/bin/brew ]; then
  eval "$(/opt/homebrew/bin/brew shellenv)"
  grep -q 'brew shellenv' "$HOME/.zprofile" 2>/dev/null || echo 'eval "$(/opt/homebrew/bin/brew shellenv)"' >> "$HOME/.zprofile"
  brew update --quiet || true
  did "Homebrew $(brew --version | head -1 | awk '{print $2}')"
else
  fail "Homebrew is not available; the rest needs it"; printf '%s\n' ${FAILED[@]+"${FAILED[@]}"}; exit 1
fi

step "Command-line tools from Homebrew"
FORMULAE=(git git-lfs gh "python@$PYV" uv node pnpm jq yq wget curl tree htop ripgrep fd fzf bat sqlite ffmpeg imagemagick
          pkg-config cmake openssl@3 readline xz cloudflared watchman cocoapods)
for f in "${FORMULAE[@]}"; do
  if brew list --formula "$f" >/dev/null 2>&1; then echo "  $f: already installed"; else brew install --quiet "$f" >/dev/null && echo "  $f: installed" || fail "brew $f"; fi
done
git lfs install --skip-repo >/dev/null 2>&1 || true
did "Homebrew tools (${#FORMULAE[@]})"

if [ "$APPS" = 1 ]; then
  step "Apps"
  # OrbStack runs containers (Kestrel's Linux sandbox uses it); Tailscale reaches the Mac mini from anywhere.
  CASKS=(visual-studio-code orbstack tailscale-app google-chrome iterm2 rectangle)
  NAMES=("Visual Studio Code" "OrbStack" "Tailscale" "Google Chrome" "iTerm" "Rectangle")
  for i in "${!CASKS[@]}"; do
    c="${CASKS[$i]}"
    if brew list --cask "$c" >/dev/null 2>&1 || [ -d "/Applications/${NAMES[$i]}.app" ]; then echo "  $c: already installed"
    else brew install --cask --quiet "$c" >/dev/null 2>&1 && echo "  $c: installed" || fail "app $c (install it by hand if you want it)"; fi
  done
  did "Apps"
fi

step "Git"
[ -n "$(git config --global user.name)" ] || git config --global user.name "Manish"
[ -n "$(git config --global user.email)" ] || git config --global user.email "merolaagi@gmail.com"
git config --global init.defaultBranch main
git config --global pull.ff only
did "Git $(git --version | awk '{print $3}')"

step "Python $PYV and the work environment ($VENV)"
PY="$(brew --prefix)/bin/python$PYV"
mkdir -p "$(dirname "$VENV")"
[ -x "$VENV/bin/python" ] || uv venv --python "$PY" "$VENV" || fail "create $VENV"
PKGS=(numpy scipy pandas polars pyarrow matplotlib seaborn plotly scikit-learn statsmodels sympy networkx
      jupyterlab ipykernel ipywidgets tqdm rich requests httpx beautifulsoup4 lxml openpyxl xlsxwriter python-docx pypdf
      fastapi "uvicorn[standard]" sqlalchemy alembic pydantic python-multipart cryptography pyotp
      pytest ruff black mypy pre-commit)
ML_PKGS=(torch torchvision torchaudio mlx mlx-lm transformers accelerate datasets safetensors sentencepiece
         tokenizers huggingface_hub einops onnx onnxruntime rdkit biopython)
VIRTUAL_ENV="$VENV" uv pip install --python "$VENV/bin/python" --upgrade "${PKGS[@]}" && did "Python packages (${#PKGS[@]})" || fail "Python packages"
if [ "$ML" = 1 ]; then
  VIRTUAL_ENV="$VENV" uv pip install --python "$VENV/bin/python" --upgrade "${ML_PKGS[@]}" && did "ML packages (${#ML_PKGS[@]})" || fail "ML packages"
fi
"$VENV/bin/python" -m ipykernel install --user --name work --display-name "Python (work)" >/dev/null 2>&1 || true
if ! grep -q '# merolaagi workstation' "$HOME/.zshrc" 2>/dev/null; then
  cat >> "$HOME/.zshrc" <<EOF

# merolaagi workstation
export PATH="\$HOME/.local/bin:\$PATH"
alias work='source "$VENV/bin/activate"'
alias py='$VENV/bin/python'
alias jl='$VENV/bin/jupyter lab'
EOF
fi

step "Node"
did "Node $(node -v 2>/dev/null) · npm $(npm -v 2>/dev/null)"

if [ "$KESTREL" = 1 ]; then
  step "Kestrel repo ($SITES/kestrel)"
  mkdir -p "$SITES"
  if [ -d "$SITES/kestrel/.git" ]; then git -C "$SITES/kestrel" pull --ff-only --quiet && echo "  updated"
  else git clone --quiet https://github.com/merolaagi/kestrel.git "$SITES/kestrel" && echo "  cloned"; fi
  [ -d "$SITES/kestrel" ] && did "Kestrel $(cat "$SITES/kestrel/VERSION" 2>/dev/null)" || fail "clone Kestrel"

  step "Kestrel Desktop (built here, so macOS opens it without a warning)"
  osascript -e 'quit app "Kestrel"' >/dev/null 2>&1 || true
  if (cd "$SITES/kestrel/desktop" && npm install --no-audit --no-fund --silent && rm -rf dist && npm run dist --silent); then
    APP="$(ls -d "$SITES"/kestrel/desktop/dist/mac*/Kestrel.app 2>/dev/null | head -1)"
    if [ -n "$APP" ]; then ditto "$APP" /Applications/Kestrel.app && did "Kestrel Desktop $(defaults read /Applications/Kestrel.app/Contents/Info.plist CFBundleShortVersionString 2>/dev/null)"
    else fail "Kestrel Desktop: build produced no app"; fi
  else fail "Kestrel Desktop build"; fi
fi

step "Checking"
"$VENV/bin/python" - <<'EOF' || fail "Python check"
import importlib, platform
print(f"  Python {platform.python_version()} ({platform.machine()})")
for m in ["numpy", "scipy", "pandas", "polars", "matplotlib", "sklearn", "jupyterlab", "fastapi", "sqlalchemy", "openpyxl",
          "torch", "mlx.core", "transformers", "rdkit"]:
    try:
        mod = importlib.import_module(m)
        print(f"  {m:13} {getattr(mod, '__version__', 'ok')}")
    except Exception as e:
        print(f"  {m:13} not installed ({type(e).__name__})")
try:
    import torch
    print(f"  PyTorch on the GPU (MPS): {'yes' if torch.backends.mps.is_available() else 'no'}")
    if torch.backends.mps.is_available():
        x = torch.randn(2048, 2048, device="mps"); y = (x @ x).sum().item(); print("  MPS matrix multiply: ok")
except Exception as e:
    print(f"  PyTorch check skipped ({type(e).__name__})")
try:
    import mlx.core as mx
    a = mx.random.normal((1024, 1024)); mx.eval(a @ a); print("  MLX on the GPU: ok")
except Exception as e:
    print(f"  MLX check skipped ({type(e).__name__})")
EOF
echo "  git $(git --version | awk '{print $3}') · node $(node -v) · uv $(uv --version | awk '{print $2}') · gh $(gh --version | head -1 | awk '{print $3}')"
curl -fsS -m 10 -o /dev/null -w "  kestrel.fueldeskpro.com answers: HTTP %{http_code}\n" https://kestrel.fueldeskpro.com/healthz || echo "  kestrel.fueldeskpro.com did not answer from here"

echo; echo "==== Summary"
for x in ${OK[@]+"${OK[@]}"}; do echo "  ok    $x"; done
for x in ${FAILED[@]+"${FAILED[@]}"}; do echo "  FAIL  $x"; done
[ ${#FAILED[@]} -eq 0 ] && echo "  Everything installed."
echo "  Log: $LOG"
echo "  New terminal tabs: 'work' activates the Python environment, 'jl' opens JupyterLab."
echo "  Still to do by hand: sign in to GitHub (gh auth login), Tailscale and OrbStack (open each once)."
if [ "$KESTREL" = 1 ] && [ -d /Applications/Kestrel.app ]; then echo "  Opening Kestrel…"; open /Applications/Kestrel.app; fi
