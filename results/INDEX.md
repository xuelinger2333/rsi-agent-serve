# 实验结果索引

由 `./run.sh report` 自动生成，不要手改。每个实验的问题和当前结论见各目录下的 README.md。

## A_offline — 阶段 A：离线进化是否优于调参，收益来自哪里（Q2 Q3 Q6）

| 开始时间 | 机器 | 提交 | 种子 | 改动的配置 | 标定 | 状态 | 主指标 | 数值 | 对照 | 对照值 | 相对变化 | 结论 | 目录 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-11-28 23:03:00 | laptop | 12733e8 | 8 | llm_arms=['greedy'] | placeholder_3090_7b（占位） | ok | greedy 策略在 select 集上的平均完成时间(秒) | 394.1 | continuum_tuned | 373.5 | +5.5% | greedy 没有胜过调参（+5.5%，select 集，单个种子） | [打开](A_offline/runs/20261128-230300_laptop_12733e8_s8/summary.md) |
| 2026-11-28 23:02:59 | laptop | 12733e8 | 7 | llm_arms=['greedy'] | placeholder_3090_7b（占位） | ok | greedy 策略在 select 集上的平均完成时间(秒) | 360.5 | continuum_tuned | 335.3 | +7.5% | greedy 没有胜过调参（+7.5%，select 集，单个种子） | [打开](A_offline/runs/20261128-230259_laptop_12733e8_s7/summary.md) |
| 2026-11-28 23:02:57 | laptop | 12733e8 | 6 | llm_arms=['greedy'] | placeholder_3090_7b（占位） | ok | greedy 策略在 select 集上的平均完成时间(秒) | 352.6 | continuum_tuned | 332.7 | +6.0% | greedy 没有胜过调参（+6.0%，select 集，单个种子） | [打开](A_offline/runs/20261128-230257_laptop_12733e8_s6/summary.md) |
| 2026-11-28 23:02:56 | laptop | 12733e8 | 5 | llm_arms=['greedy'] | placeholder_3090_7b（占位） | ok | greedy 策略在 select 集上的平均完成时间(秒) | 452.3 | continuum_tuned | 414.7 | +9.0% | greedy 没有胜过调参（+9.0%，select 集，单个种子） | [打开](A_offline/runs/20261128-230256_laptop_12733e8_s5/summary.md) |
| 2026-11-28 23:02:54 | laptop | 12733e8 | 4 | llm_arms=['greedy'] | placeholder_3090_7b（占位） | ok | greedy 策略在 select 集上的平均完成时间(秒) | 356.5 | continuum_tuned | 335.2 | +6.3% | greedy 没有胜过调参（+6.3%，select 集，单个种子） | [打开](A_offline/runs/20261128-230254_laptop_12733e8_s4/summary.md) |
| 2026-11-28 23:02:53 | laptop | 12733e8 | 3 | llm_arms=['greedy'] | placeholder_3090_7b（占位） | ok | greedy 策略在 select 集上的平均完成时间(秒) | 385.2 | continuum_tuned | 347.8 | +10.8% | greedy 没有胜过调参（+10.8%，select 集，单个种子） | [打开](A_offline/runs/20261128-230253_laptop_12733e8_s3/summary.md) |
| 2026-11-28 22:17:19 | laptop | 4b519f9 | 2 |  | placeholder_3090_7b（占位） | ok | 进化策略在 select 集上的平均完成时间(秒) | 346.1 | continuum_tuned | 316.6 | +9.3% | 进化没有胜过调参（select 集，单个种子） | [打开](A_offline/runs/20261128-221719_laptop_4b519f9_s2/summary.md) |
| 2026-11-28 22:17:17 | laptop | 4b519f9 | 1 |  | placeholder_3090_7b（占位） | ok | 进化策略在 select 集上的平均完成时间(秒) | 335.1 | continuum_tuned | 297.5 | +12.7% | 进化没有胜过调参（select 集，单个种子） | [打开](A_offline/runs/20261128-221717_laptop_4b519f9_s1/summary.md) |
| 2026-11-28 22:00:44 | laptop | 4b519f9 | 0 |  | placeholder_3090_7b（占位） | ok | 进化策略在 select 集上的平均完成时间(秒) | 406.7 | continuum_tuned | 365.8 | +11.2% | 进化没有胜过调参（select 集，单个种子） | [打开](A_offline/runs/20261128-220044_laptop_4b519f9_s0/summary.md) |
| 2026-11-28 20:47:02 | laptop | 9928b1d | 2 |  | placeholder_3090_7b（占位） | incomplete | 进化策略在 select 集上的平均完成时间(秒) | 342.9 | continuum_tuned | 1880.1 | -81.8% | 不完整，不能作为结论（大模型调用失败：evolve 68 次）；仅供参考：进化胜过调参（select 集，单个种子） | [打开](A_offline/runs/20261128-204702_laptop_9928b1d_s2/summary.md) |
| 2026-11-28 20:47:00 | laptop | 9928b1d | 1 |  | placeholder_3090_7b（占位） | ok | 进化策略在 select 集上的平均完成时间(秒) | 321.1 | continuum_tuned | 313.9 | +2.3% | 进化没有胜过调参（select 集，单个种子） | [打开](A_offline/runs/20261128-204700_laptop_9928b1d_s1/summary.md) |
| 2026-11-28 20:46:58 | laptop | 9928b1d | 0 |  | placeholder_3090_7b（占位） | ok | 进化策略在 select 集上的平均完成时间(秒) | 406.7 | continuum_tuned | 363.8 | +11.8% | 进化没有胜过调参（select 集，单个种子） | [打开](A_offline/runs/20261128-204658_laptop_9928b1d_s0/summary.md) |

## A_real — 阶段 A（真机标定）：换成真机测得的引擎模型后重做搜索（Q2 Q3）

| 开始时间 | 机器 | 提交 | 种子 | 改动的配置 | 标定 | 状态 | 主指标 | 数值 | 对照 | 对照值 | 相对变化 | 结论 | 目录 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-11-29 02:15:23 | laptop | f7fe13d | 0 | llm_arms=['greedy_tuned'] | cs528_3090_qwen25_7b | ok | greedy_tuned 策略在 select 集上的平均完成时间(秒) | 618.2 | continuum_tuned | 612.2 | +1.0% | greedy_tuned 没有胜过调参（+1.0%，select 集，单个种子） | [打开](A_real/runs/20261129-021523_laptop_f7fe13d_s0/summary.md) |
| 2026-11-29 02:15:23 | laptop | f7fe13d | 1 | llm_arms=['greedy_tuned'] | cs528_3090_qwen25_7b | ok | greedy_tuned 策略在 select 集上的平均完成时间(秒) | 536.9 | continuum_tuned | 523.2 | +2.6% | greedy_tuned 没有胜过调参（+2.6%，select 集，单个种子） | [打开](A_real/runs/20261129-021523_laptop_f7fe13d_s1/summary.md) |
| 2026-11-29 02:15:23 | laptop | f7fe13d | 2 | llm_arms=['greedy_tuned'] | cs528_3090_qwen25_7b | ok | greedy_tuned 策略在 select 集上的平均完成时间(秒) | 485.9 | continuum_tuned | 515.5 | -5.7% | greedy_tuned 胜过调参（-5.7%，select 集，单个种子） | [打开](A_real/runs/20261129-021523_laptop_f7fe13d_s2/summary.md) |
| 2026-11-29 01:59:45 | laptop | 40e4d6d | 1 |  | cs528_3090_qwen25_7b | ok | greedy 策略在 select 集上的平均完成时间(秒) | 606.9 | continuum_tuned | 523.2 | +16.0% | greedy 没有胜过调参（+16.0%，select 集，单个种子） | [打开](A_real/runs/20261129-015945_laptop_40e4d6d_s1/summary.md) |
| 2026-11-29 01:59:45 | laptop | 40e4d6d | 2 |  | cs528_3090_qwen25_7b | ok | greedy 策略在 select 集上的平均完成时间(秒) | 626.0 | continuum_tuned | 515.5 | +21.4% | greedy 没有胜过调参（+21.4%，select 集，单个种子） | [打开](A_real/runs/20261129-015945_laptop_40e4d6d_s2/summary.md) |
| 2026-11-29 01:45:24 | laptop | 40e4d6d | 0 |  | cs528_3090_qwen25_7b | ok | greedy 策略在 select 集上的平均完成时间(秒) | 681.1 | continuum_tuned | 612.2 | +11.3% | greedy 没有胜过调参（+11.3%，select 集，单个种子） | [打开](A_real/runs/20261129-014524_laptop_40e4d6d_s0/summary.md) |

## B_stats — 阶段 B：负载漂移时在线统计量是否有用（Q4）

| 开始时间 | 机器 | 提交 | 种子 | 改动的配置 | 标定 | 状态 | 主指标 | 数值 | 对照 | 对照值 | 相对变化 | 结论 | 目录 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-11-28 23:03:05 | laptop | 12733e8 | 2 |  | placeholder_3090_7b（占位） | ok | 工具变慢后，在线版本的漂移后完成时间(秒) | 553.1 | continuum（固定） | 531.4 | +4.1% | 在线统计在 0/3 个漂移场景里改善 ≥5% | [打开](B_stats/runs/20261128-230305_laptop_12733e8_s2/summary.md) |
| 2026-11-28 23:03:03 | laptop | 12733e8 | 1 |  | placeholder_3090_7b（占位） | ok | 工具变慢后，在线版本的漂移后完成时间(秒) | 576.0 | continuum（固定） | 549.5 | +4.8% | 在线统计在 0/3 个漂移场景里改善 ≥5% | [打开](B_stats/runs/20261128-230303_laptop_12733e8_s1/summary.md) |
| 2026-11-28 23:03:02 | laptop | 12733e8 | 0 |  | placeholder_3090_7b（占位） | ok | 工具变慢后，在线版本的漂移后完成时间(秒) | 550.8 | continuum（固定） | 547.3 | +0.6% | 在线统计在 0/3 个漂移场景里改善 ≥5% | [打开](B_stats/runs/20261128-230302_laptop_12733e8_s0/summary.md) |
| 2026-11-28 21:45:37 | laptop | 25294ab* | 0 |  | placeholder_3090_7b（占位） | ok | 工具变慢后，在线版本的漂移后完成时间(秒) | 550.8 | continuum（固定） | 547.3 | +0.6% | 在线统计在 0/3 个漂移场景里改善 ≥5%；仅人写策略 | [打开](B_stats/runs/20261128-214537_laptop_25294ab-dirty_s0/summary.md) |
| 2026-11-28 17:49:11 | laptop | 7698087 | 0 |  | placeholder_3090_7b（占位） | ok | 工具变慢后，在线版本的漂移后完成时间(秒) | 550.8 | continuum（固定） | 547.3 | +0.6% | 在线统计在 0/3 个漂移场景里改善 ≥5%；仅人写策略 | [打开](B_stats/runs/20261128-174911_laptop_7698087_s0/summary.md) |

## C_online — 阶段 C：在线进化能否跟上负载漂移（Q4 Q6）

| 开始时间 | 机器 | 提交 | 种子 | 改动的配置 | 标定 | 状态 | 主指标 | 数值 | 对照 | 对照值 | 相对变化 | 结论 | 目录 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-11-28 23:16:44 | laptop | 2d25c96 | 2 |  | placeholder_3090_7b（占位） | ok | burst：llm_greedy 适应后的平均完成时间(秒) | 380.8 | retune（在线调参） | 384.8 | -1.0% | 在线大模型迭代对在线调参 -1.0%（burst，单个种子） | [打开](C_online/runs/20261128-231644_laptop_2d25c96_s2/summary.md) |
| 2026-11-28 23:16:43 | laptop | 2d25c96 | 1 |  | placeholder_3090_7b（占位） | ok | burst：llm_greedy 适应后的平均完成时间(秒) | 421.5 | retune（在线调参） | 411.6 | +2.4% | 在线大模型迭代对在线调参 +2.4%（burst，单个种子） | [打开](C_online/runs/20261128-231643_laptop_2d25c96_s1/summary.md) |
| 2026-11-28 23:16:41 | laptop | 2d25c96 | 0 |  | placeholder_3090_7b（占位） | ok | burst：llm_greedy 适应后的平均完成时间(秒) | 353.2 | retune（在线调参） | 340.9 | +3.6% | 在线大模型迭代对在线调参 +3.6%（burst，单个种子） | [打开](C_online/runs/20261128-231641_laptop_2d25c96_s0/summary.md) |

## D_meta — 阶段 D（最小版）：大模型能否自己诊断失败的搜索并提出改法（Q5）

| 开始时间 | 机器 | 提交 | 种子 | 改动的配置 | 标定 | 状态 | 主指标 | 数值 | 对照 | 对照值 | 相对变化 | 结论 | 目录 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-11-28 23:01:19 | laptop | 12733e8 | 0 |  | placeholder_3090_7b（占位） | ok | 元诊断回复数 | 5 |  |  |  | 回复待人工判定，见 results/D_meta/README.md | [打开](D_meta/runs/20261128-230119_laptop_12733e8_s0/summary.md) |

## F_fidelity — 模拟器与真机对照（Q3）

| 开始时间 | 机器 | 提交 | 种子 | 改动的配置 | 标定 | 状态 | 主指标 | 数值 | 对照 | 对照值 | 相对变化 | 结论 | 目录 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-11-29 18:27:41 | cs528 | 5527b17 | 0 | split=select n_tasks=100 rates=[0.08, 0.09] no_touch=[] policies={'continuum': 'continuum_fitted'} | cs528_3090_qwen25_7b | ok | 步进模型对真机平均完成时间的平均绝对误差(%) | 6.95 | 占位标定的误差(%) | 51.2 |  | 1 个格子 | [打开](F_fidelity/runs/20261129-182741_cs528_5527b17_s0/summary.md) |
| 2026-11-29 15:18:09 | cs528 | 5527b17 | 0 | split=select n_tasks=100 rates=[0.08, 0.09] no_touch=[] policies={'continuum': 'continuum_fitted', 'real_tuned': 'policies/evolved/A_real_tuned_s2.py', 'rsi_g1': 'policies/evolved/R_rsi_g1_s2.py'} | cs528_3090_qwen25_7b | ok | 步进模型对真机平均完成时间的平均绝对误差(%) | 3.6 | 占位标定的误差(%) | 49.5 |  | 6 个格子 | [打开](F_fidelity/runs/20261129-151809_cs528_5527b17_s0/summary.md) |
| 2026-11-29 06:25:26 | cs528 | f966c1f | 0 | split=select n_tasks=100 rates=[0.08, 0.09] no_touch=[] policies={'continuum': 'continuum_fitted', 'real_tuned': 'policies/evolved/A_real_tuned_s2.py', 'real_greedy_tuned': 'policies/evolved/A_real_greedy_tuned_s2.py', 'placeholder_greedy': 'policies/evolved/A_greedy_s2.py'} | cs528_3090_qwen25_7b | ok | 步进模型对真机平均完成时间的平均绝对误差(%) | 9.61 | 占位标定的误差(%) | 52.8 |  | 8 个格子 | [打开](F_fidelity/runs/20261129-062526_cs528_f966c1f_s0/summary.md) |
| 2026-11-29 01:55:37 | cs528 | f966c1f | 0 |  | cs528_3090_qwen25_7b | ok | 步进模型对真机平均完成时间的平均绝对误差(%) | 6.44 | 占位标定的误差(%) | 25.6 |  | 8 个格子 | [打开](F_fidelity/runs/20261129-015537_cs528_f966c1f_s0/summary.md) |

## P0_headroom — 预先检查：有没有可进化的空间（Q1）

| 开始时间 | 机器 | 提交 | 种子 | 改动的配置 | 标定 | 状态 | 主指标 | 数值 | 对照 | 对照值 | 相对变化 | 结论 | 目录 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-11-29 01:56:02 | cs528 | f966c1f | 0 | calibration=calibration/cs528_3090_qwen25_7b.yaml rates=[0.07, 0.08, 0.09, 0.11] | cs528_3090_qwen25_7b | ok | 已知最好策略相对调参 Continuum 的提升(%)，rate=0.08，每次 240 个任务 | 14.3 | continuum_tuned | 256.1 | -14.3% | 有空间（有空间4档） | [打开](P0_headroom/runs/20261129-015602_cs528_f966c1f_s0/summary.md) |
| 2026-11-29 01:56:02 | cs528 | f966c1f | 1 | calibration=calibration/cs528_3090_qwen25_7b.yaml rates=[0.07, 0.08, 0.09, 0.11] | cs528_3090_qwen25_7b | ok | 已知最好策略相对调参 Continuum 的提升(%)，rate=0.11，每次 240 个任务 | 8.19 | continuum_tuned | 602.2 | -8.2% | 有空间（没有空间1档，有空间3档） | [打开](P0_headroom/runs/20261129-015602_cs528_f966c1f_s1/summary.md) |
| 2026-11-29 01:56:02 | cs528 | f966c1f | 2 | calibration=calibration/cs528_3090_qwen25_7b.yaml rates=[0.07, 0.08, 0.09, 0.11] | cs528_3090_qwen25_7b | ok | 已知最好策略相对调参 Continuum 的提升(%)，rate=0.08，每次 240 个任务 | 14.2 | continuum_tuned | 321.9 | -14.2% | 有空间（有空间4档） | [打开](P0_headroom/runs/20261129-015602_cs528_f966c1f_s2/summary.md) |
| 2026-11-28 23:03:08 | laptop | 12733e8 | 2 |  | placeholder_3090_7b（占位） | ok | 已知最好策略相对调参 Continuum 的提升(%)，rate=0.16，每次 240 个任务 | 3.63 | continuum_tuned | 311.7 | -3.6% | 不确定（没有空间1档，不确定3档） | [打开](P0_headroom/runs/20261128-230308_laptop_12733e8_s2/summary.md) |
| 2026-11-28 23:03:07 | laptop | 12733e8 | 1 |  | placeholder_3090_7b（占位） | ok | 已知最好策略相对调参 Continuum 的提升(%)，rate=0.16，每次 240 个任务 | 1.73 | continuum_tuned | 221.5 | -1.7% | 不确定（没有空间1档，不确定3档） | [打开](P0_headroom/runs/20261128-230307_laptop_12733e8_s1/summary.md) |
| 2026-11-28 21:37:16 | laptop | 25294ab | 0 |  | placeholder_3090_7b（占位） | ok | 已知最好策略相对调参 Continuum 的提升(%)，rate=0.16，每次 240 个任务 | 4.83 | continuum_tuned | 264.0 | -4.8% | 不确定（没有空间1档，不确定3档） | [打开](P0_headroom/runs/20261128-213716_laptop_25294ab_s0/summary.md) |
| 2026-11-28 17:44:54 | laptop | 5fbd3bc | 0 |  | placeholder_3090_7b（占位） | ok | 已知最好策略相对调参 Continuum 的提升(%)，rate=0.16，每次 240 个任务 | 4.83 | continuum_tuned | 264.0 | -4.8% | 不确定（没有空间1档，不确定3档） | [打开](P0_headroom/runs/20261128-174454_laptop_5fbd3bc_s0/summary.md) |
| 2026-11-28 17:32:17 | laptop | 296a1a4 | 0 |  | placeholder_3090_7b（占位） | ok | 已知最好策略相对调参 Continuum 的提升(%)，rate=0.25 | 0.84 | continuum_tuned | 189.2 | -0.8% | 不确定（没有空间3档，不确定2档） | [打开](P0_headroom/runs/20261128-173217_laptop_296a1a4_s0/summary.md) |

## R_rsi — 阶段 R：搜索方法由大模型自己改，逐代比较（Q5）

| 开始时间 | 机器 | 提交 | 种子 | 改动的配置 | 标定 | 状态 | 主指标 | 数值 | 对照 | 对照值 | 相对变化 | 结论 | 目录 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-11-29 14:19:08 | laptop | e5a5a3b | 0 |  | cs528_3090_qwen25_7b | ok | 最终保留的搜索方法找到的策略，相对默认 Continuum 的完成时间变化(%)，select 集，各种子平均 | -13.3 | 第 0 代搜索方法 | -3.29 |  | 保留到 g1；g0 -3.3%；g1 -13.3%；g2 -13.1%；对照（第 0 代重跑）-1.8% | [打开](R_rsi/runs/20261129-141908_laptop_e5a5a3b_s0/summary.md) |

