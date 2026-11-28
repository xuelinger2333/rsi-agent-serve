# 统一入口（Windows）。用法同 run.sh；setup 只装轻量环境，GPU 部分请在 Linux 上用 run.sh。
Set-Location -LiteralPath $PSScriptRoot
$cmd, $rest = $args
switch ($cmd) {
  'setup' { uv sync; if (-not (Test-Path .env)) { Copy-Item .env.example .env }; uv run pytest -q }
  'test'  { uv run pytest -q @rest }
  $null   { uv run python -m rsi --help }
  default { uv run python -m rsi @args }
}
exit $LASTEXITCODE
