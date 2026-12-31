# 需求预测与滚动生产计划仿真系统

这是一个可运行、可复现的制造计划项目，覆盖需求预测、滚动预测回测、ABC-XYZ 分类、安全库存、时间分段 MRP、多周期产能与库存分配、成本评价、生产执行仿真和公开 M4 Weekly 评测。

项目使用多品种制造场景的自建脱敏仿真数据。数据用于展示方法和代码链路，不代表真实企业订单、库存或生产记录。

> **v2.0.0 更新：** 新增冻结期、MOQ、供应商延迟、采购提前期情景、SKU-周交付代理指标、计划稳定性、多种子实验和面向 APS 的统一生产订单导出。详见 [`V2_UPGRADE.md`](V2_UPGRADE.md)。

> **v2.1.0 更新：** 将冻结/MOQ/供应商延迟接入可执行生产仿真，拆分冻结、MOQ 和延迟情景，新增 SKU-周合成客户订单 OTIF、带齐套周的 APS v2.1 订单契约、到货表和数据校验。详见 [`V2_1_UPGRADE.md`](V2_1_UPGRADE.md)。

> **v2.2.0 更新：** 换型时间/成本进入执行链路，延迟到货进入未来供应投影，MOQ 进入 MRP 时间相位，新增 FIFO backlog 订单状态机、订单级齐套重建、导入模板、计划 KPI SQL、SQLite 载入器、三种子配对统计、Docker 和 v2.2 CI。详见 [`V2_2_UPGRADE.md`](V2_2_UPGRADE.md)。

## 项目能力

- 生成 8 个 SKU、4 类物料、60 周需求和生产场景
- 使用 Naive、移动平均、季节性 Naive、Holt、Croston、TSB 和 Ridge 滞后特征模型
- 使用滚动起点回测比较 MAE、RMSE、WAPE、MAPE、sMAPE 和 Bias
- 按 SKU 选择回测表现较好的预测模型
- 在训练数据之外保留独立 24 周留出期，并输出留出期指标
- 同时输出 SKU 宏平均 WAPE 和需求量加权 Global WAPE
- 按每个候选模型的一步预测残差计算安全库存，保证策略对比公平
- 完成 ABC-XYZ 分类
- 生成 4 周滚动需求预测
- 计算成品补货量和组件 MRP 需求
- 加入生产提前期、采购提前期、产品族生产时间和物料可用性
- 比较 Naive 基线、滚动贪心计划和整数线性规划计划
- 计算生产、采购、库存持有和缺货成本
- 仿真真实需求逐周到达、成品入库、组件到货、生产执行、缺货和订单履约
- 输出服务水平、Fill Rate、缺货量、库存、库存周转、产能利用率、短缺归因和计划变更量
- 运行产能敏感性实验
- 支持多个随机种子复跑和 JSON 场景配置
- 提供 Python 模块入口和 console entry point
- 支持多随机种子复跑，检查策略结论在场景随机性下的稳定性
- 生成预测图、库存图、计划对比图、产能图和 Markdown 报告

## 项目结构

```text
demand_forecast_rolling_plan/
├── README.md
├── DATA_CARD.md
├── scenario_config.example.json
├── requirements.txt
├── requirements-lock.txt
├── pyproject.toml
├── run_project.py
├── src/rolling_plan/
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py
│   ├── schemas.py
│   ├── data.py
│   ├── forecast.py
│   ├── planning.py
│   ├── simulation.py
│   └── report.py
├── tests/test_system.py
└── outputs/
    ├── demand_history.csv
    ├── backtest_metrics.csv
    ├── holdout_metrics.csv
    ├── holdout_summary.json
    ├── model_selection.csv
    ├── safety_stock_by_model.csv
    ├── simulation_metrics.csv
    ├── replication_metrics.csv
    ├── production_plan_rolling_best.csv
    ├── production_plan_rolling_optimized.csv
    ├── material_plan_rolling_best.csv
    ├── material_plan_rolling_optimized.csv
    ├── inventory_trace_rolling_best.csv
    ├── inventory_trace_rolling_optimized.csv
    ├── capacity_sensitivity.csv
    └── report.md
```

## 运行方式

```bash
cd demand_forecast_rolling_plan
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python run_project.py
```

默认会对 `seed` 到 `seed + 11` 共 12 个场景进行复跑。只生成主场景时可以关闭复跑。

```bash
python run_project.py --replications 0
python run_project.py --seed 2048 --replications 20 --output outputs_seed_2048
python run_project.py --config scenario_config.example.json
```

Windows PowerShell：

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python run_project.py
```

安装项目后可以使用正式入口：

```bash
pip install -e .
rolling-plan --config scenario_config.example.json
python -m rolling_plan --replications 5
python run_public_forecast_benchmark.py --limit 30
```

运行测试：

```bash
pytest -q
```

## 核心方法

### 预测模型

项目对每个 SKU 使用时间序列滚动起点回测，避免随机打乱时间顺序。候选模型包括：

- 最近值 Naive
- 4 周移动平均
- 13 周季节性 Naive
- Holt 线性趋势
- Croston 间歇需求模型
- TSB 间歇需求模型
- Ridge 滞后特征模型

模型根据回测 WAPE 和 Bias 组合分数选择。训练期结束后，选定模型在独立留出期上计算 WAPE、MAE、RMSE、MAPE 和 Bias。生产仿真则在每周观测到新需求后，用同一个模型重新生成未来 4 周预测。

对训练期零需求占比达到 20% 的 SKU，模型选择限制在 Naive、移动平均、Croston 和 TSB，避免用趋势模型处理明显的间歇需求。

### 安全库存

每个 SKU 和每个候选模型都使用自己的滚动一步预测残差估计误差波动。多步误差仍用于回测指标，但不重复计入安全库存样本。安全库存使用 ABC 服务等级系数，并按采购提前期加生产提前期进行保护期换算。

Baseline-naive 使用 Naive 模型的安全库存，Rolling-best 和 Rolling-optimized 使用选定模型的安全库存。三种策略使用相同的 ABC 服务等级系数，避免人为缩放安全库存带来的对比偏差。

### 滚动生产计划

每周更新需求历史，预测未来 4 周需求，计算成品目标库存和组件需求。计划器根据库存位置、服务等级、产品生产分钟和周产能分配下一周生产量。Rolling-best 使用可解释的贪心启发式规则，Rolling-optimized 使用整数线性规划分配产能。

组件订单根据 4 周滚动计划进行 BOM 展开，并按到货周进行净需求计算。采购提前期、生产提前期、组件成本、持有成本和采购订单固定成本由场景配置控制。当前项目仍需要真实业务数据来校准最小批量、换型成本和供应商交期分布。

### 执行仿真

仿真按周推进：

1. 接收前期下达的组件订单
2. 执行上一周排定的生产任务
3. 接收生产完成品
4. 用真实需求消耗成品库存
5. 统计销售、缺货和库存
6. 更新需求历史并生成下一周滚动计划

生产记录同时保存总短缺量、物料约束短缺量、产能约束短缺量和两种约束同时绑定时的联合短缺量。

## 指标口径

- `Fill Rate` 是总销售量除以总需求量
- `service_level` 是无缺货 SKU-week 占全部 SKU-week 的比例
- `macro WAPE` 是各 SKU WAPE 的简单平均
- `Global WAPE` 是所有 SKU、所有留出周合并后的需求量加权 WAPE
- `average_finished_inventory` 是每周所有成品 SKU 期末库存之和的平均值
- `inventory_turns` 是销售成本除以平均成品库存成本并年化到 52 周的库存周转
- `planned_capacity_gap_units` 是计划所需产量与容量分配产量的差额
- `planned_material_gap_units` 是计划所需产量与可用组件约束下产量的差额
- `total_cost` 包含生产成本、采购成本、成品持有成本、组件持有成本和缺货成本
- `shortage_units` 是请求生产量与实际生产量的差额
- `material_shortage_units`、`capacity_shortage_units` 和 `combined_shortage_units` 对短缺原因进行互斥归因

## 策略边界

Rolling-optimized 的滚动窗口内部使用多周期库存平衡 MILP，同时对第一周额外执行物料可用性校验。它仍然是滚动窗口优化，不代表完整计划期的全局最优解。

## 场景配置

场景配置使用 JSON。可以调整训练长度、评估长度、产能、生产提前期、采购提前期、组件成本和采购订单固定成本。示例文件为 `scenario_config.example.json`，未知字段会被拒绝。

## Public benchmark

项目内置 M4 Weekly 公开数据的训练和官方 13 周测试文件。`run_public_forecast_benchmark.py` 对选定序列执行滚动模型选择，并与 Seasonal Naive 比较 WAPE、sMAPE、Bias 和胜率。默认只评估前 30 条序列，完整来源和许可记录在 `PUBLIC_DATA_SOURCES.md`。

## 结果使用边界

所有结果均来自自建制造场景仿真。真实企业项目需要替换为脱敏订单、库存、BOM、采购提前期、标准工时、产能日历和真实履约记录。

当前模型更适合作为可复现的计划策略原型。生产部署还需要冻结期、最小批量、换型、供应商交期波动、质量返工、订单优先级、计划员确认和异常审批流程。

To replace the generated demand path with a validated long-form CSV, use the demand-csv option. The required schema and boundaries are documented in DATA_IMPORT_GUIDE.md.

PROJECT_AUDIT.md records the evidence boundary, the reproducibility workflow and the data required before making an enterprise claim.

