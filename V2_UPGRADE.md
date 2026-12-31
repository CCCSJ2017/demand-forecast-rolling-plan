# v2.0.0：可执行 MPS 规则、供应异常、交付指标与 APS 集成

> 数据性质：需求、BOM、成本、提前期、MOQ、冻结期和供应商延迟均为自建合成情景，不代表真实企业订单或供应商表现。

## 1. 本次新增模块

运行：

```powershell
python run_v2_upgrade.py
```

输出目录：`outputs_v2/`。

| 模块 | 输出文件 | 说明 |
|---|---|---|
| 冻结期/MOQ/MPS 规则 | `executable_mps_rules.csv` | 前 4 周冻结；按产品族 MOQ 向上取整；标记冻结期变更、MOQ 批量和建议行动。 |
| 供应商延迟压力测试 | `supplier_delay_stress.csv` | 对采购订单施加 0–3 周延迟，输出预计到货、延迟周数和风险等级。 |
| 交付代理指标 | `weekly_delivery_metrics.csv`、`v2_summary.json` | 输出 SKU-周 full-service 比例、缺货周数、缺货量和 weekly OTIF proxy。 |
| 计划稳定性 | `multi_seed_summary.csv`、`v2_summary.json` | 统计计划变更单位数和计划变更率，体现滚动计划稳定性。 |
| 多种子实验 | `multi_seed_summary.csv` | 2026、2027、2028 三个需求种子 × Baseline-naive、Rolling-best、Rolling-optimized 三种策略。 |
| 提前期情景 | `supplier_lead_time_scenarios.csv` | 采购提前期 2/3/4 周下的 Fill Rate、缺货、组件库存、成本和周转。 |
| APS 订单导出 | `aps_production_orders.csv` | 统一字段：`order_id, sku, family, quantity, release_week, due_week, priority, route_id`，供 FJSP/APS 项目读取。 |

## 2. 三种子平均结果

| 策略 | 平均 Fill Rate | 平均缺货量 | 平均总成本 | 平均库存周转 |
|---|---:|---:|---:|---:|
| Baseline-naive | 83.98% | 2,987 | 1,949,613 | 130.95 |
| Rolling-best | 87.11% | 2,404 | 1,891,487 | 162.67 |
| Rolling-optimized | **88.96%** | **2,059** | **1,874,817** | **168.17** |

相对 Baseline-naive，Rolling-optimized：

- Fill Rate 平均提升约 **4.98 个百分点**；
- 平均缺货量下降约 **31.1%**；
- 平均总成本下降约 **3.84%**；
- 平均库存周转提升约 **28.4%**。

在 2026 种子下，weekly OTIF proxy 为 87.86%，SKU-周完全满足比例为 73.96%，计划变更率为 26.61%。

采购提前期敏感性：

| 提前期 | Fill Rate | 缺货量 | 平均组件库存 | 总成本 |
|---:|---:|---:|---:|---:|
| 2 周 | 87.86% | 2,311 | 394.3 | 1,937,927 |
| 3 周 | 82.43% | 3,344 | 642.6 | 2,045,540 |
| 4 周 | 78.40% | 4,111 | 923.5 | 2,142,681 |

## 3. 指标边界

源数据没有客户订单号、承诺交付日期、发货数量和签收时间，因此不能声称计算了真实客户订单级 OTIF。当前 `weekly_otif_proxy` 是 **SKU-周需求是否被完全满足的代理指标**；面试时必须主动说明这一口径限制。

冻结期、MOQ 和供应商延迟均为规则层模拟，不代表 ERP/MES 系统真实事务。

## 4. 与 FJSP/APS 项目打通

`aps_production_orders.csv` 可复制到：

```text
../flexible-job-shop-optimization/data/integrated_production_orders.csv
```

FJSP v2 runner 会读取前 12 个生产订单并转换为 batch jobs 进行排程。该集成是统一订单字段和文件级打通，不是 API/数据库级集成。

## 5. 测试

```powershell
$env:PYTHONPATH = "src;<Python用户site-packages>"
python -m pytest tests -q
```

当前结果：**14 passed**。

## 6. 简历可用表述（面试可解释版）

> 自建需求预测—MRP—滚动 MPS 仿真，加入 4 周冻结期、产品族 MOQ、供应商延迟和采购提前期情景；在 3 个需求种子下比较朴素计划与滚动优化策略，优化策略平均 Fill Rate 由 83.98% 提升至 88.96%、缺货量下降 31.1%、库存周转提升 28.4%。导出统一生产订单字段，与 FJSP/APS 排产项目完成文件级集成。
