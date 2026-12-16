# 从字典到分析单位

先核对观测单位、主键、检测限、访视与批次。快照清单用相对路径和 SHA-256 定位原件。
检查 SQLite 声明类型和实际值，TEXT 中的浓度先拆分数值与后缀；未识别量纲暂停推断。
CSV 或数据库可能是相同记录的两份导出，按键核对，只选择一份作为终点来源，切勿拼接扩大样本量。

| 原记录 | 标记 | 分析 |
|---|---|---|
| 0 | MEASURED_ZERO | 保留 |
| ND | NOT_DETECTED | 未检出 |
| <LOD | BELOW_LOD | 左删失 |
| 空白或哨兵 | MISSING_SENTINEL | 缺失 |
| 非法数值 | INVALID_RAW_VALUE | 原件复查 |

默认保留 Na、Fe、Ca 等元素代码。指定额外 missing_codes 需核对字典，元素代码需提供 anchor 和 quote。
mg/L 和 ug/mL 数值相同，ug/L 到 mg/L 乘 0.001。ppb 需要密度依据，不自动跨基质套用。
单位列用 unit_col 指定。清洗表与 _audit/row_changes.jsonl 对照，后者含原值。
预先列出复合键，重复测量在键中加入时间点或重复序号。技术重复可指定 aggregation_policy 为 mean 和 pairing_col。
冲突键保留原行并隔离。完整案例按终点排除，缺失机制未知时须说明选择偏倚。默认不插补。
物理边界为闭区间。IQR 在整表有效值上计算，阈值为上下四分位数外延 1.5 倍 IQR，应人工核对组间结构。
