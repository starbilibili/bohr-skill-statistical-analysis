# 合成演练

仅为接口示例，不含正式案例。包根目录执行以下命令。

~~~sh
python3 -B examples/run_minimal_demo.py
python3 -B examples/run_minimal_demo.py --stdlib-only
~~~

原始 CSV 使用 UTF-8 和 GB18030 共有的 ASCII 字符与 CRLF 换行，随访表使用带 BOM 的 UTF-8。
脚本在临时目录读取 minimal_case_replay.json，把 PROTOCOL 替换为本次盘点所得的实际锚点。
载荷中的计数和估计由 --prepare 绑定，随后独立复核。sample_outputs 只展示输出片段。
应得到 complete，三个终点分别使用 Fisher、Kruskal–Wallis、配对 t。运行结束自动清理临时文件。
