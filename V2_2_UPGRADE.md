# v2.2.0 升级说明：从计划算法 Demo 到可解释的周桶产销协同闭环

v2.2.0 在 v2.1 的冻结期、MOQ、供应商延迟和合成订单 OTIF 基础上，继续补齐换型成本、延迟供应可见性、MOQ 时间相位投影、欠交订单状态机、订单级齐套重建、导入模板、SQL KPI 查询和配对种子统计。

所有主实验仍使用**自建合成数据和周桶简化模型**，不是真实 ERP/MES/APS 上线结果。

## 1. 业务闭环修复

### 1.1 换型时间和成本进入执行链路

- `Product` 新增 `setup_time_min`。
- A/B/C 产品族设置合成换型时间 20/30/15 分钟。
- 当周实际生产数量大于 0 时，执行层扣除换型产能，并累计：
  - `setup_minutes`
  - `setup_cost`
- `production_plan`、执行动作表和总成本均纳入换型字段。

这使“大批量减少换型次数”和“库存持有成本上升”之间的权衡可以被观察，而不是只在计划层假设换型为零。

### 1.2 延迟到货对未来 MRP 可见

v2.1 中延迟采购批次可能只存在于延迟队列，计划层未来供应投影不完整。v2.2 在调用 planner 前合并：

- 当前在途/待到货 `pending_material`；
- 延迟到货队列 `delayed_material_queue`。

因此，已经发生延迟但未来某周会入库的供应会进入未来供应和物料净需求计算，降低“同一批延迟物料被重复下单”的建模偏差。

该实现仍是**周桶供应事件**，不是采购订单行、ASN、质检入库、供应商协同平台或批次级在途跟踪。

### 1.3 MOQ 进入计划投影

`RollingPlanner.plan()` 新增 `moq_by_family` 参数：

- 净需求和后续 MPS 计划可按 MOQ 取整；
- 物料毛需求、未来库存投影和 MRP 结果更接近实际释放批量；
- 执行层原有 MOQ 取整继续保留，并经过首周产能和物料分配。

这改善了“计划投影按净需求、实际下单按 MOQ”造成的口径不一致，但仍不是完整多级批量规则、批量倍数、包装量和经济批量优化器。

### 1.4 Backlog 与延迟发货订单状态机

`run_policy()` 新增 `backlog_enabled`：

- 关闭时保留 v2.1 的“当周未满足即 lost sales”口径，保证旧实验可复现。
- 开启时按 SKU 维护 FIFO 客户订单队列，输出 `order_trace`。
- 订单状态包括：
  - `otif`：按承诺周完整交付；
  - `late`：后续周补齐；
  - `open_backlog`：期末仍欠交。
- 新增指标：
  - `backlog_shipped_units`
  - `ending_backlog_units`
  - `backlog_unit_weeks`
  - `late_penalty_cost`
  - `otif_rate`
  - `late_order_rate`

延迟惩罚采用透明的简化参数：期末欠交量 × 单位缺货成本 × 0.10/周。它是模型内管理会计假设，不是真实合同违约金。

### 1.5 订单级齐套重建

新增 `src/rolling_plan/v2_2.py::compute_order_kitting()`：

- 按组件和周对初始库存、正常采购到货、延迟到货进行确定性 FIFO 分配。
- 输出 `outputs_v2_2/order_kitting_v22.csv`。
- 字段包括 `kitting_ready_week`、`kitting_status` 和缺料明细。
- 齐套周按已释放 MPS 订单生成，v2.2 共 **180 条**订单记录，避免只按实际完工订单统计导致 APS 订单池缺失。

状态解释：

- `kitted`：记录供应可在释放周前满足；
- `future_arrival`：供应存在，但要到更晚周才能齐套；
- `insufficient_recorded_supply`：当前库存、采购和延迟到货记录不足以覆盖该订单的全部组件需求，状态中列出缺料组件和数量。

三种子主运行后重新按 seed 2026 执行明细生成的齐套表中，7 条为 `kitted`、131 条为 `future_arrival`、42 条为记录供应不足。该结果说明当前 MOQ、净需求、产能分配、采购提前期和执行消耗仍未形成完全一致的多级闭环；这些异常应被视为**缺口分析输出**，不能包装成 ERP 级准确齐套率。

## 2. 三种子情景结果

运行种子：2026、2027、2028。MOQ 采用与 v2 执行层一致的合成参数 A=20、B=10、C=5 件；换型时间为 A=20、B=30、C=15 分钟。以下为三种子均值，完整逐种子数据见 `closed_loop_v22_summary.csv`，配对统计见 `paired_seed_statistics.csv`。

| 情景 | Fill Rate | OTIF | 总成本均值 | MPS 修订量均值 |
|---|---:|---:|---:|---:|
| baseline_lost_sales | 0.8734 | 0.7088 | 1,904,775 | 5,414 |
| freeze_moq_setup | 0.8558 | 0.6320 | 1,938,978 | 2,500 |
| delay_with_backlog | 0.7937 | 0.1154 | 2,517,426 | 8,175 |
| full_freeze_moq_delay_backlog | 0.7804 | 0.0238 | 2,544,467 | 3,507 |

情景设计上，`delay_with_backlog` 只打开供应商延迟和 FIFO 欠交状态机，不启用冻结/MOQ MPS 控制；`full_freeze_moq_delay_backlog` 再叠加冻结时界、MOQ 和换型能力扣减，因此可以观察控制手段在供应中断下的权衡。

相对 baseline 的配对均值变化：

- `freeze_moq_setup`
  - Fill Rate：−1.76 个百分点；
  - OTIF：−7.69 个百分点；
  - 总成本：+1.80%；
  - MPS 修订量：−53.83%。
- `delay_with_backlog`
  - Fill Rate：−7.97 个百分点；
  - OTIF：−59.34 个百分点；
  - 总成本：+32.16%；
  - MPS 修订量：+51.00%，说明缺少冻结时界时，延迟到货会放大滚动计划波动。
- `full_freeze_moq_delay_backlog`
  - Fill Rate：−9.30 个百分点；
  - OTIF：−68.50 个百分点；
  - 总成本：+33.58%；
  - MPS 修订量：−35.22%，冻结/MOQ 压低了计划修订量，但在当前简化模型中没有改善短缺和 OTIF。

seed 2026 的完整压力情景输出 183 条客户订单状态记录，其中 127 条为后续补齐的 `late`、56 条为期末 `open_backlog`；期末欠交 4,658 件。延迟+backlog 情景的 OTIF 很低，是因为周桶 FIFO 会优先消化前期欠交订单，而供应商延迟后，当周需求很难在同一承诺周内全部补齐；同时模型没有加班、紧急采购、替代料、客户优先级协商或产能爬坡等恢复动作。**不能把该结果表述为 OTIF 改善**，它展示的是供应延迟在简化订单状态机中的传导压力，以及冻结时界在短缺期可能降低响应弹性。

n=3 时 `ci95_low_small_n`、`ci95_high_small_n` 只是小样本描述性区间，不能作为稳健统计显著性证据。

## 3. 数据工程与 SQL

新增导入模板：

- `templates/demand_import_template.csv`
- `templates/bom_import_template.csv`
- `templates/inventory_import_template.csv`
- `templates/purchase_order_template.csv`
- `templates/mps_import_template.csv`

`validate_plan_import()` 校验：

- 必需列是否缺失；
- 空值、负数、重复 ID；
- 日期/周字段先后关系；
- BOM 父件/子件和采购单、MPS 基本完整性。

新增 `src/rolling_plan/db.py` 和 `load_outputs_sqlite.py`，可把六张核心 CSV 幂等载入 `outputs_v2_2/planning_kpi.sqlite`，并创建订单履约和齐套异常视图：

```powershell
python load_outputs_sqlite.py
```

本次完整运行载入：MPS 执行 192 行、客户订单 183 行、延迟事件 21 行、物料订单 95 行、齐套订单 180 行、库存流水 288 行。SQLite 文件被 `.gitignore` 排除，不提交二进制数据库。

新增 `sql/planning_kpi_queries.sql`，覆盖：

1. 生产执行与换型；
2. OTIF 与欠交订单；
3. 供应商延迟；
4. 物料到货；
5. 订单齐套异常；
6. 库存周转与持有。

这些 SQL 以项目导出的 CSV/关系表字段为目标，可作为接入 SQLite、PostgreSQL 或 BI 看板前的查询层样例；当前尚未内置数据库 loader 和定时调度。

## 4. APS 数据契约修复

修复 `v2_1.export_aps_orders_v21()` 的产品族派生问题：

- 旧逻辑把 `SKU-A01` 错误派生为 `A01` 和 `ROUTE-A01`；
- v2.2 正确派生为 `A/B/C` 产品族和 `ROUTE-A/B/C`。

v2.2 导出：

- `outputs_v2_2/aps_production_orders_v22.csv`
- `outputs_v2_2/component_arrivals_v22.csv`
- `outputs_v2_2/order_kitting_v22.csv`

基础订单字段：

```text
order_id, sku, family, quantity, release_week, due_week,
priority, route_id, kitting_ready_week
```

齐套扩展字段：

缺料明细直接编码在 `kitting_status` 的 `insufficient_recorded_supply:<物料:缺口数量;...>` 文本中。

## 5. 复现方式

```powershell
$env:PYTHONPATH = "src;C:\Users\寄晴\AppData\Roaming\Python\Python311\site-packages"
python run_v22_upgrade.py
python -m pytest -q
```

快速模式：

```powershell
python run_v22_upgrade.py --quick
```

本地测试结果：

```text
20 passed
```

工程文件：

- `Dockerfile`、`.dockerignore`
- GitHub Actions 增加 `python run_v22_upgrade.py --quick`
- `pyproject.toml` 版本升级至 `2.2.0`

## 6. 不能夸大的边界

1. 不是完整多级 MPS/MRP/CRP/APS 系统；冻结时界、批量规则、提前期和产能均为简化周桶模型。
2. Backlog 是 SKU 级 FIFO 合成订单状态，不是真实客户订单、发货单、应收或 ERP 欠交表。
3. 齐套计算是周粒度供应分配，不是采购单—工单—批次—序列号级 pegging。
4. 延迟惩罚、换型时间、换型成本和供应商延迟分布均为合成参数。
5. 三种子只能做小样本情景比较，不能证明统计显著或真实业务收益。
6. 当前齐套异常较多，说明计划、采购、产能与执行之间仍有进一步统一为工单/采购单状态机的空间。

## 7. 面试可讲法

> “v2.2 我把 PMC 项目从算法指标对比推进到订单履约和物料齐套闭环：换型时间进入产能和成本，延迟到货进入未来供应投影，MOQ 进入 MRP 时间相位，欠交订单用 FIFO backlog 状态机追踪，并输出订单级齐套异常和 SQL KPI。三种子结果显示冻结/MOQ 让 MPS 修订量下降约 54%，但 Fill Rate 和 OTIF 有代价；供应商延迟叠加 backlog 后 OTIF 明显恶化。我会明确说这是周桶合成仿真，不是 ERP 上线，齐套也不是批次级 pegging。”
