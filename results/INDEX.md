# 实验结果索引

由 `./run.sh report` 自动生成，不要手改。每个实验的问题和当前结论见各目录下的 README.md。

## A_offline — 阶段 A：离线进化是否优于调参，收益来自哪里（Q2 Q3 Q6）

| 开始时间 | 机器 | 提交 | 种子 | 改动的配置 | 标定 | 状态 | 主指标 | 数值 | 对照 | 对照值 | 相对变化 | 结论 | 目录 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-11-28 22:17:19 | laptop | 4b519f9 | 2 |  | placeholder_3090_7b（占位） | ok | 进化策略在 select 集上的平均完成时间(秒) | 346.1 | continuum_tuned | 316.6 | +9.3% | 进化没有胜过调参（select 集，单个种子） | [打开](A_offline/runs/20261128-221719_laptop_4b519f9_s2/summary.md) |
| 2026-11-28 22:17:17 | laptop | 4b519f9 | 1 |  | placeholder_3090_7b（占位） | ok | 进化策略在 select 集上的平均完成时间(秒) | 335.1 | continuum_tuned | 297.5 | +12.7% | 进化没有胜过调参（select 集，单个种子） | [打开](A_offline/runs/20261128-221717_laptop_4b519f9_s1/summary.md) |
| 2026-11-28 22:00:44 | laptop | 4b519f9 | 0 |  | placeholder_3090_7b（占位） | ok | 进化策略在 select 集上的平均完成时间(秒) | 406.7 | continuum_tuned | 365.8 | +11.2% | 进化没有胜过调参（select 集，单个种子） | [打开](A_offline/runs/20261128-220044_laptop_4b519f9_s0/summary.md) |
| 2026-11-28 20:47:02 | laptop | 9928b1d | 2 |  | placeholder_3090_7b（占位） | incomplete | 进化策略在 select 集上的平均完成时间(秒) | 342.9 | continuum_tuned | 1880.1 | -81.8% | 不完整，不能作为结论（大模型调用失败：evolve 68 次）；仅供参考：进化胜过调参（select 集，单个种子） | [打开](A_offline/runs/20261128-204702_laptop_9928b1d_s2/summary.md) |
| 2026-11-28 20:47:00 | laptop | 9928b1d | 1 |  | placeholder_3090_7b（占位） | ok | 进化策略在 select 集上的平均完成时间(秒) | 321.1 | continuum_tuned | 313.9 | +2.3% | 进化没有胜过调参（select 集，单个种子） | [打开](A_offline/runs/20261128-204700_laptop_9928b1d_s1/summary.md) |
| 2026-11-28 20:46:58 | laptop | 9928b1d | 0 |  | placeholder_3090_7b（占位） | ok | 进化策略在 select 集上的平均完成时间(秒) | 406.7 | continuum_tuned | 363.8 | +11.8% | 进化没有胜过调参（select 集，单个种子） | [打开](A_offline/runs/20261128-204658_laptop_9928b1d_s0/summary.md) |

## B_stats — 阶段 B：负载漂移时在线统计量是否有用（Q4）

| 开始时间 | 机器 | 提交 | 种子 | 改动的配置 | 标定 | 状态 | 主指标 | 数值 | 对照 | 对照值 | 相对变化 | 结论 | 目录 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-11-28 21:45:37 | laptop | 25294ab* | 0 |  | placeholder_3090_7b（占位） | ok | 工具变慢后，在线版本的漂移后完成时间(秒) | 550.8 | continuum（固定） | 547.3 | +0.6% | 在线统计在 0/3 个漂移场景里改善 ≥5%；仅人写策略 | [打开](B_stats/runs/20261128-214537_laptop_25294ab-dirty_s0/summary.md) |
| 2026-11-28 17:49:11 | laptop | 7698087 | 0 |  | placeholder_3090_7b（占位） | ok | 工具变慢后，在线版本的漂移后完成时间(秒) | 550.8 | continuum（固定） | 547.3 | +0.6% | 在线统计在 0/3 个漂移场景里改善 ≥5%；仅人写策略 | [打开](B_stats/runs/20261128-174911_laptop_7698087_s0/summary.md) |

## P0_headroom — 预先检查：有没有可进化的空间（Q1）

| 开始时间 | 机器 | 提交 | 种子 | 改动的配置 | 标定 | 状态 | 主指标 | 数值 | 对照 | 对照值 | 相对变化 | 结论 | 目录 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-11-28 21:37:16 | laptop | 25294ab | 0 |  | placeholder_3090_7b（占位） | ok | 已知最好策略相对调参 Continuum 的提升(%)，rate=0.16，每次 240 个任务 | 4.83 | continuum_tuned | 264.0 | -4.8% | 不确定（没有空间1档，不确定3档） | [打开](P0_headroom/runs/20261128-213716_laptop_25294ab_s0/summary.md) |
| 2026-11-28 17:44:54 | laptop | 5fbd3bc | 0 |  | placeholder_3090_7b（占位） | ok | 已知最好策略相对调参 Continuum 的提升(%)，rate=0.16，每次 240 个任务 | 4.83 | continuum_tuned | 264.0 | -4.8% | 不确定（没有空间1档，不确定3档） | [打开](P0_headroom/runs/20261128-174454_laptop_5fbd3bc_s0/summary.md) |
| 2026-11-28 17:32:17 | laptop | 296a1a4 | 0 |  | placeholder_3090_7b（占位） | ok | 已知最好策略相对调参 Continuum 的提升(%)，rate=0.25 | 0.84 | continuum_tuned | 189.2 | -0.8% | 不确定（没有空间3档，不确定2档） | [打开](P0_headroom/runs/20261128-173217_laptop_296a1a4_s0/summary.md) |

