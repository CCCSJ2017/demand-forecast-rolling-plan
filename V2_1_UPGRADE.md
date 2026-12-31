# Demand Forecast & Rolling Plan v2.1：MPS/MOQ、供应异常、订单 OTIF 与 APS 闭环

## 版本定位

v2.1 把 v2.0 中偏“预测 + 库存策略 + 滚动优化”的计划模型，向 PMC/生产计划岗位更关心的执行层推进：冻结期、MOQ、供应商延迟、客户订单级交付指标，以及向 APS/FJSP 项目输出可校验订单和齐套时间。

项目数据仍为**自建合成需求、合成 BOM、合成采购提前期和合成客户订单**，不是真实 ERP/MES 导出数据。

## 新增能力

### 1. MPS 冻结与 MOQ 真正进入执行仿真

`run_policy()` 新增：

- `mps_enabled`
- `frozen_weeks`
- `moq_by_family`

生产明细新增：

- `released_mps_quantity`
- `mps_action`
- `mps_lot_increment_units`

指标新增：

- `schedule_nervousness_units`：相邻 MPS 版本在已接受计划上的修订量。
- `frozen_changes_blocked_units`：落入冻结窗口、被冻结规则拦截的计划变更请求量。
- `mps_round_up_units` / `mps_round_up_orders`：MOQ 取整增量和订单行数。

### 2. 供应商延迟事件模型

供应商延迟不再只是风险标签。延迟到货会进入单独的延迟批次队列，在修订后的到货周入库，并输出 `supplier_delay_events.csv`。

v2.1 修复了“同一批延迟到货在后续周被重复顺延”的口径问题：每个原始到货批次只应用一次延迟映射。

### 3. 客户订单级 OTIF 口径

`customer_order_table()` 将每个正需求 SKU-周桶转换为一条可审计的合成客户订单：

- `requested_qty`
- `fulfilled_qty`
- `short_qty`
- `fill_rate`
- `is_otif`

OTIF 要求该周订单数量全部满足；部分交付不计为 OTIF。由于源模型没有真实客户订单号，当前粒度是 **SKU-周合成订单**，不能表述为真实客户订单 OTIF。

### 4. APS v2.1 订单契约

`export_aps_orders_v21()` 优先使用 `released_mps_quantity`，输出：

```text
order_id, sku, family, quantity, release_week, due_week,
priority, route_id, kitting_ready_week
```

`validate_aps_orders()` 校验必需列、空表、数量、交期/释放周和订单号唯一性。`sync_pmc_orders.py` 可将订单和到货记录同步到 FJSP/APS 项目的 `data/`。

## 三种子闭环实验

种子：`2026、2027、2028`；下表为三种子均值。

| 情景 | Fill Rate | 缺货量 | 总成本 | 平均成品库存 | MPS 修订量 | 冻结拦截变更请求 | MOQ 增量 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 无 MPS 规则基线 | 88.96% | 2,059 | 1,874,817 | 219.71 | 5,321.3 | 0 | 0 |
| 仅冻结 | 85.5% | 2,705 | 1,936,067 | 291.58 | 3,022.3 | 7,039.0 | 0 |
| 仅 MOQ | 87.5% | 2,327 | 1,894,054 | 249.76 | 5,878.3 | 0 | 874.7 |
| 冻结 + MOQ | 79.87% | 3,753 | 2,033,293 | 417.04 | 6,548.7 | 11,169.3 | 827.7 |
| 仅供应商延迟 | 73.39% | 4,959 | 2,130,828 | 160.08 | 17,529.3 | 0 | 0 |
| 冻结+MOQ+延迟 | 74.03% | 4,847 | 2,147,353 | 365.38 | 8,515.0 | 13,293.3 | 823.0 |

### 如何解释这些结果

- **仅冻结**使已接受 MPS 修订量从 5,321.3 降至 3,022.3，约下降 **43.2%**；代价是 Fill Rate 下降约 3.5 个百分点、平均库存上升约 32.7%。这是“计划稳定性 vs 需求响应速度”的权衡，而不是冻结必然改善所有指标。
- **仅 MOQ** 产生约 875 件取整增量，Fill Rate 小幅下降、库存和成本上升。合成 BOM 下，批量取整会改变共用物料分配，不能简单解释为 MOQ 无效；它说明批量规则需要和物料齐套、换型成本一起评估。
- **冻结 + MOQ 组合**的负面交互更明显，说明两个规则同时收紧时，计划刚性和物料错配会被放大。
- **供应商延迟情景**设置为一个关键组件延迟 1 周。由于该组件在合成 BOM 中被多类产品共用，Fill Rate 降至约 73%。这是压力测试，不是供应商真实延迟分布。
- 延迟情景中平均成品库存可能下降，原因是大量需求未被满足、生产和入库减少；不能误读为“延迟降低库存”。

## 订单交付输出

以种子 2026 的冻结+MOQ 情景为例：

- 合成 SKU-周客户订单：183 个。
- 订单级 OTIF 率：59.56%。
- 数量满足率：79.59%。
- 未全量满足订单：74 个。
- 导出 APS 订单：173 条。
- 供应商延迟事件：33 条。
- MOQ 取整增量：864 件。

## 复现

```powershell
python run_v21_upgrade.py
python run_v21_upgrade.py --quick
pytest -q
```

输出目录：`outputs_v2_1/`

- `closed_loop_policy_summary.csv`
- `mps_execution_actions.csv`
- `supplier_delay_events.csv`
- `customer_order_otif.csv`
- `aps_production_orders_v21.csv`
- `aps_production_orders.csv`
- `component_arrivals.csv`
- `v21_summary.json`

同步到 FJSP/APS 项目：

```powershell
python ..\flexible-job-shop-optimization\sync_pmc_orders.py `
  --orders outputs_v2_1\aps_production_orders_v21.csv `
  --arrivals outputs_v2_1\component_arrivals.csv
```

## 当前模型边界

1. 时间桶为周，`production_lead_time=1`。冻结逻辑表达的是“已进入承诺/执行窗口的 MPS 桶不被新一轮预测覆盖”，还不是完整 ERP 中多级时界、主生产计划订单池和车间工单报工闭环。
2. 客户订单由正需求周桶合成，没有真实客户、订单行、承诺交期、分批发货和运输周期。
3. 供应商延迟是单一延迟周数的确定性压力情景，不是历史采购提前期分布或供应商风险模型。
4. MOQ 按产品族配置，未与供应商采购批量、经济订货批量或换型成本联合优化。
5. 指标用于展示机制和权衡，不代表真实工厂收益。

## 面试可使用的表述

> “我把预测、库存和滚动 MPS 做成了闭环仿真，加入冻结期、MOQ 和关键物料延迟事件，并把 SKU-周需求转成订单级 OTIF 统计和带齐套周的 APS 订单契约。三种子实验显示，冻结可降低约 43% 的 MPS 修订量，但会带来服务水平和库存代价；MOQ 与供应延迟也会通过共用物料产生交互影响。”

必须同时说明：这是合成数据和教学型计划模型，不是真实 ERP/APS 上线结果。
