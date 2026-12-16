# 科研统计与结果解读

在包根目录试运行 `python3 -B examples/run_minimal_demo.py`。
使用 Python 3.9+，无需安装依赖或联网。SciPy 可选，仅用于复核。
PDF 可选 PyMuPDF、pdftotext、pypdf、pdfminer、pdfplumber，均缺失时仍可提取部分文字。
使用 --stdlib-only 跳过外部读取器和统计复核。

## 从新数据开始

将数据字典、数据、协议、case.json 和 task.md 放在输入目录。
下列命令在包根执行，I、W、O 必须互相隔离。每次分析用全新工作目录。
在第二步前参考 examples/minimal_case_replay.json 写入计划。
第四步前写入同结构的解读载荷和 draft.md，使用实际引句和锚点。
`--prepare` 自动填入实算数字，检查后再运行无此选项的核验。
`--projection` 接受 JSON 对象或文件，可用 $.stat_results 映射已算字段。

~~~sh
I=/input W=/app/work O=/app/output
python3 -B scripts/stat_data_inventory.py --input "$I" --case "$I/case.json" --work "$W" --output "$O"
python3 -B scripts/inspect_stat_data.py --work "$W" --dict --limit 20 --max-chars 6000
python3 -B scripts/assumption_and_plan_auditor.py --work "$W" --plan "$W/analysis_plan.json"
python3 -B scripts/stat_executor.py --work "$W" --output "$O"
python3 -B scripts/stat_executor.py --work "$W" --rollback-verify
python3 -B scripts/interpretation_and_reconciler.py --work "$W" --prepare
python3 -B scripts/interpretation_and_reconciler.py --work "$W" --payload "$W/interpretation_payload.json"
python3 -B scripts/contract_compiler.py --work "$W" --case "$I/case.json" --output "$O" --append-missing-claims
python3 -B scripts/consistency_auditor.py --work "$W" --case "$I/case.json" --output "$O"
~~~

## 核验与维护

- result.json 按案例契约投影。封闭契约的补充证据保存在其他文件。
- report.md 汇总设计、诊断、结果、敏感性、图表与证据。
- assumption_diagnostics.csv 给出分组诊断。原始、排除和重复计数按终点，组内有效量见 n_valid。
- statistical_results_table.csv 区分主口径、剔除口径和事后比较。
- tool_trace.json 保存命令和摘要。final_reply_brief.md 可直接用于简短回复。
- cleaned_tables/ 保留行状态。charts/ 存放 SVG。运行 python3 -B repro_analysis.py 独立验证指纹。
- 复现文件内嵌原始观测和执行代码，按原数据保密级别管理，勿上传公共仓库。
- 退出 2 时查看 *_errors.json 或 gate_report.json。修正语义后开新目录重跑，保留旧记录。
- 配置使用 YAML 的 JSON 子集。改动后运行 python3 -B scripts/self_check.py。版本 1.0，MIT。
- 可审计性依赖受信工作目录，散列不具备数字签名效力。tool_runner.py 只用于受信的只读命令。
- 大表需能载入内存。只支持长表配对、单个连续因变量的线性模型和原始分类记录。扫描件不做 OCR。
