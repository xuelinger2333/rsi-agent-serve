#!/usr/bin/env bash
# 新机器一次性启动。
#   scripts/bootstrap.sh          只装轻量环境（模拟器、进化循环），不下载任何模型
#   scripts/bootstrap.sh --gpu    另外在仓库外装 vLLM 并下载本地模型（GPU 部分尚未在真机上验证）
set -euo pipefail
cd "$(dirname "$0")/.."
GPU=0
[[ "${1:-}" == "--gpu" ]] && GPU=1

if ! command -v uv >/dev/null 2>&1; then
  echo ">> 安装 uv"
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

[[ -f .env ]] || { cp .env.example .env; echo ">> 已生成 .env，请填写 RSI_MACHINE 和 API key"; }
while IFS='=' read -r k v; do      # 只导出非空的键，避免空的 HF_ENDPOINT 之类的变量生效
  [[ -z "$k" || "$k" == \#* || -z "$v" ]] && continue
  export "$k=$v"
done < .env
: "${RSI_CACHE:=$HOME/.cache/rsi-agent-serve}"
: "${RSI_MODEL:=Qwen/Qwen2.5-Coder-7B-Instruct}"

echo ">> 同步 Python 环境"
uv sync
echo ">> 自检"
uv run pytest -q

if [[ $GPU == 1 ]]; then
  command -v nvidia-smi >/dev/null 2>&1 || { echo "!! 没有找到 nvidia-smi，这台机器不能跑 --gpu"; exit 1; }
  nvidia-smi --query-gpu=name,memory.total --format=csv
  mkdir -p "$RSI_CACHE"
  VENV="$RSI_CACHE/venv-vllm"
  if [[ ! -x "$VENV/bin/python" ]]; then
    echo ">> 在 $VENV 安装 vLLM（独立虚拟环境，不进仓库）"
    uv venv "$VENV" --python 3.12
    uv pip install --python "$VENV/bin/python" vllm huggingface_hub
  fi
  echo ">> 下载模型 $RSI_MODEL 到 $RSI_CACHE/hf"
  HF_HOME="$RSI_CACHE/hf" "$VENV/bin/python" -c "from huggingface_hub import snapshot_download; print(snapshot_download('$RSI_MODEL'))"
  echo ">> GPU 环境就绪。接下来：./run.sh calibrate，然后 ./run.sh record（这两个命令在 M1 阶段实现）"
fi
echo ">> 完成。常用：./run.sh exp P0_headroom --smoke ；./run.sh report"
