# rsi-agent-serve

一个用来**理解 RSI（递归自我改进）系统真实效果**的实验台：让大模型在后台持续改写
agent-serving 的调度策略代码（KV cache 保留与排队优先级），看它在什么地方有用、什么地方不行。
不是产品，也不是论文代码；目标是拿到可信的结论。

## 要回答的问题

| # | 问题 | 对应实验 |
|---|---|---|
| Q1 | 这个场景有没有可进化的空间 | `P0_headroom` |
| Q2 | 收益来自大模型先验、迭代搜索还是调参 | `A_offline` |
| Q3 | 进化出的策略能否泛化（evolve→select→test，模拟器→真机） | `A_offline`、`A_real`、`F_fidelity`、`T_final_test` |
| Q4 | 负载漂移时自适应是否有用 | `B_stats`、`C_online` |
| Q5 | 改进搜索过程本身是否有用 | `D_meta` |
| Q6 | 代价与失败模式（花费、无效候选、钻模拟器漏洞、平台期、可读性） | 各实验都记录 |

## 快速开始

```bash
./run.sh setup                     # 轻量环境，不下载模型（Windows 用 .\run.ps1 setup）
./run.sh exp P0_headroom --smoke   # 小规模试跑，写到 results/_scratch/（不进 git）
./run.sh exp P0_headroom --seed 0  # 正式运行，写到 results/P0_headroom/runs/
./run.sh report                    # 重新生成 results/INDEX.md
```

迁移到 GPU 机器：`git clone` → 填 `.env` → `./run.sh setup`。GPU 只在标定和真机对照时需要；
标定文件（只有数字，很小）提交进 git 之后，搜索实验在任何机器上都能跑。

```bash
# .env 里填 RSI_VLLM_BIN（已装好的 vllm 可执行文件）和 RSI_MODEL_PATH（本地权重目录）
scripts/serve_vllm.sh start                  # 在 tmux 里启动本地 vLLM，只监听 127.0.0.1
./run.sh calibrate --name <机器>_<显卡>_<模型>   # 约 3 分钟，写 calibration/<name>.yaml 和原始测量
./run.sh exp F_fidelity --seed 0             # 同一份负载在模拟器和真机上各跑一遍；中断后可 --resume
scripts/serve_vllm.sh stop
```

真机部分的代码在 `rsi/real/`：`client.py`（只用标准库的 vLLM 客户端）、`calibrate.py`（测量与拟合）、
`runner.py`（真机回放，策略钩子和显存记账沿用模拟器的代码）。

## 结果怎么看

- `results/INDEX.md`：所有历史运行，一次运行一行。自动生成。
- `results/<实验ID>/README.md`：这个实验的问题和当前结论。
- `results/<实验ID>/runs/<时间>_<机器>_<提交号>_s<种子>/`：`manifest.json`（这次运行是什么）、
  `config.yaml`、`metrics.json`、`summary.md`（一页结论），以及该实验特有的产物。

结果只能由 `./run.sh exp <ID>` 写入。标定名带“（占位）”的运行没有经过真机测量，结论只作初步参考。

## 目录

```
rsi/                  代码
  policies/           策略接口（base.py）、带硬约束检查的加载器
  sim/                离散事件模拟器（fluid / step 两种引擎模型）、标定参数
  real/               真机：vLLM 客户端、标定、回放
  traces/             trace 格式、合成生成器
  eval/               评分函数
  baselines/          基线的拟合、调参、随机抽样
  exp/                实验运行器、各实验实现、索引生成
policies/baselines/   基线策略文件（与进化出的策略用同一个接口、同一个加载器）
policies/evolved/     进化出的策略
calibration/          每台 GPU 每个模型一份标定
traces/               evolve / select / test（封存）/ drift
experiments/          每个实验一份固定配置
results/              见上
scripts/bootstrap.sh  新机器一次性启动
```

## 评测纪律

1. test 集只用一次：只有 `T_final_test --unseal` 能读。
2. 预算对齐：各方案与各基线用相同的模拟器评估次数和大模型调用次数上限。
3. 三个种子，方向一致才算成立。
4. 没有提升和变差的结果同样记录。
