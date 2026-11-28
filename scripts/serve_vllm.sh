#!/usr/bin/env bash
# 在 tmux 里启动本地 vLLM（只监听 127.0.0.1）。用法：scripts/serve_vllm.sh start|stop|status|log
# 需要 .env 里有 RSI_VLLM_BIN（vllm 可执行文件）、RSI_MODEL_PATH（本地权重目录）；可选 RSI_VLLM_PORT、
# RSI_VLLM_GPU_UTIL、RSI_VLLM_MAX_LEN、RSI_VLLM_MAX_SEQS、RSI_VLLM_EXTRA。
set -euo pipefail
cd "$(dirname "$0")/.."
while IFS='=' read -r k v; do
  [[ -z "$k" || "$k" == \#* || -z "$v" ]] && continue
  export "$k=$v"
done < .env
: "${RSI_CACHE:=$HOME/.cache/rsi-agent-serve}"
: "${RSI_VLLM_PORT:=8011}"
: "${RSI_VLLM_GPU_UTIL:=0.92}"
: "${RSI_VLLM_MAX_LEN:=17000}"
: "${RSI_VLLM_MAX_SEQS:=32}"
: "${RSI_VLLM_EXTRA:=}"
LOG="$RSI_CACHE/vllm.log"
SESSION=rsi-vllm
case "${1:-status}" in
  start)
    mkdir -p "$RSI_CACHE"
    if tmux has-session -t $SESSION 2>/dev/null; then echo "already running"; exit 0; fi
    used=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | head -1)
    if (( used > 1000 )); then echo "!! GPU 已被占用 ${used} MiB，不启动"; exit 1; fi
    tmux new-session -d -s $SESSION "HF_HUB_OFFLINE=1 VLLM_USE_FLASHINFER_SAMPLER=0 $RSI_VLLM_BIN serve $RSI_MODEL_PATH \
      --served-model-name local --host 127.0.0.1 --port $RSI_VLLM_PORT --dtype float16 \
      --gpu-memory-utilization $RSI_VLLM_GPU_UTIL --max-model-len $RSI_VLLM_MAX_LEN \
      --max-num-seqs $RSI_VLLM_MAX_SEQS --enable-prefix-caching --enable-prompt-tokens-details \
      $RSI_VLLM_EXTRA > $LOG 2>&1"
    echo "started, log: $LOG"
    for i in $(seq 1 120); do
      curl -sf -m 2 "http://127.0.0.1:$RSI_VLLM_PORT/health" >/dev/null && { echo "ready after ~$((i*5))s"; exit 0; }
      tmux has-session -t $SESSION 2>/dev/null || { echo "!! vLLM 退出了"; tail -30 "$LOG"; exit 1; }
      sleep 5
    done
    echo "!! 超时"; exit 1 ;;
  stop)   tmux kill-session -t $SESSION 2>/dev/null && echo stopped || echo "not running" ;;
  status) tmux has-session -t $SESSION 2>/dev/null && curl -sf -m 2 "http://127.0.0.1:$RSI_VLLM_PORT/health" >/dev/null && echo up || echo down ;;
  log)    tail -${2:-40} "$LOG" ;;
esac
