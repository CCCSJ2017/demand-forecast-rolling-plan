# 需求预测与滚动生产计划仿真报告

场景：**Multi-SKU actuator production planning cell**  
SKU 数：**8**  
物料数：**4**  
历史周数：**36**  
评估周数：**24**  

## 项目结论

Rolling-best 相比 Baseline-naive 的 Fill Rate 变化为 **3.42 个百分点**，缺货量变化为 **20.1%**。独立留出期的需求加权 Global WAPE 为 **0.135**，SKU 宏平均 WAPE 为 **0.215**。结果来自自建仿真场景。
Rolling-optimized 相比 Baseline-naive 的 Fill Rate 变化为 **4.85 个百分点**，总成本为 **1937927**。

预测模型先通过滚动起点回测选择，再进入库存、时间分段物料计划和生产计划仿真。计划策略每周更新预测、成品目标库存、组件订单和下一周生产订单。

## 预测模型回测

| SKU | 选择模型 | 回测 WAPE | 留出 WAPE | 留出 sMAPE | MAE | RMSE | Bias | ABC-XYZ | 安全库存 |
|---|---|---:|---:|---:|---:|---:|---:|---|---:|
| SKU-A01 | seasonal_naive | 0.114 | 0.103 | 0.104 | 24.06 | 29.47 | -12.11 | AX | 76.4 |
| SKU-A02 | tsb | 0.105 | 0.165 | 0.168 | 14.74 | 19.07 | 5.25 | AX | 47.3 |
| SKU-B01 | ridge_lag | 0.092 | 0.106 | 0.105 | 10.12 | 13.36 | 0.07 | AX | 43.3 |
| SKU-B02 | seasonal_naive | 0.100 | 0.131 | 0.138 | 10.10 | 12.09 | -1.90 | AX | 36.8 |
| SKU-B03 | seasonal_naive | 0.106 | 0.116 | 0.120 | 6.91 | 8.62 | -4.76 | BX | 17.4 |
| SKU-C01 | seasonal_naive | 0.074 | 0.145 | 0.146 | 3.30 | 4.00 | 1.00 | CX | 7.3 |
| SKU-C02 | seasonal_naive | 0.084 | 0.132 | 0.139 | 3.02 | 4.20 | -0.90 | CX | 7.4 |
| SKU-C03 | tsb | 1.127 | 0.820 | 1.157 | 8.37 | 9.33 | -0.52 | CZ | 17.6 |

## 生产计划仿真结果

| 策略 | Fill Rate | 服务水平 | 缺货量 | 平均成品库存 | 年化库存周转 | 产能利用率 | 计划容量缺口 | 计划物料缺口 | 实际物料短缺 | 计划变更单位 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Baseline-naive | 83.01% | 65.62% | 3233 | 251.38 | 142.01 | 75.90% | 1482 | 898 | 0 | 6369 |
| Rolling-best | 86.43% | 67.71% | 2583 | 217.67 | 168.46 | 79.18% | 822 | 773 | 0 | 4803 |
| Rolling-optimized | 87.86% | 73.96% | 2311 | 225.00 | 166.66 | 79.50% | 397 | 665 | 0 | 4614 |

## 成本评价

| 策略 | 总成本 | 生产成本 | 采购成本 | 成品持有成本 | 组件持有成本 | 缺货成本 |
|---|---:|---:|---:|---:|---:|---:|
| Baseline-naive | 2009192 | 1112609 | 313317 | 1109 | 1797 | 580360 |
| Rolling-best | 1944031 | 1161902 | 330126 | 976 | 1427 | 449600 |
| Rolling-optimized | 1937927 | 1165873 | 332737 | 991 | 1276 | 437050 |

## 产能敏感性

| 产能倍数 | Fill Rate | 缺货量 | 产能利用率 |
|---:|---:|---:|---:|
| 0.8 | 81.75% | 3473 | 90.11% |
| 1.0 | 87.86% | 2311 | 79.50% |
| 1.2 | 89.07% | 2080 | 67.44% |
| 1.4 | 89.05% | 2084 | 57.78% |

## 方法与限制

- 需求预测使用时间顺序滚动回测，并在训练数据之外保留独立留出期。
- 报告同时提供 SKU 宏平均 WAPE 和按需求量加权的 Global WAPE。
- 间歇需求 SKU 的模型选择限制在 Naive、移动平均、Croston 和 TSB。
- Baseline-naive 使用 Naive 模型自己的滚动一步残差计算安全库存，Rolling-best 和 Rolling-optimized 使用所选模型的一步残差。
- 安全库存保护期按采购提前期加生产提前期计算。
- 组件订单按到货周进行时间分段净需求计算，生产提前期和采购提前期都由场景参数控制。
- Rolling-best 使用可解释的贪心产能分配，Rolling-optimized 使用整数线性规划进行产能分配。
- 服务水平定义为无缺货 SKU-week 占比，Fill Rate 定义为销售量除以需求量。
- 年化库存周转按销售成本除以平均成品库存成本，再按 52 周年化。
- 总成本包含生产、采购、成品持有、组件持有和缺货成本。
- 当前需求、BOM 和成本数据为自建仿真数据，没有接入真实订单、MES、采购或生产执行记录。
- 真实部署还需要订单欠交、冻结期、最小批量、换型、供应商交期分布、质量返工和计划员确认流程。

## 输出文件

- demand_history.csv 需求历史
- backtest_metrics.csv 所有预测模型回测指标
- model_selection.csv 每个 SKU 的模型选择和指标
- holdout_metrics.csv 独立留出期 SKU 指标
- holdout_summary.json 独立留出期宏平均和 Global 指标
- safety_stock_by_model.csv 各候选模型的安全库存
- simulation_metrics.csv 多种策略仿真对比
- production_plan_rolling_best.csv 贪心策略生产明细
- production_plan_rolling_optimized.csv 优化策略生产明细
- material_plan_rolling_best.csv 贪心策略物料计划
- material_plan_rolling_optimized.csv 优化策略物料计划
- inventory_trace_rolling_best.csv 贪心策略库存轨迹
- inventory_trace_rolling_optimized.csv 优化策略库存轨迹
- capacity_sensitivity.csv 产能敏感性结果
- replication_metrics.csv 多随机种子复跑结果
- figures/ 预测、库存、产能和策略对比图
