# Ascend 910B2C 实测记录

在 64 GB Ascend 910B2C 上运行 SGLang 0.5.18 与 Qwen3-4B-Instruct-2507 的真实 safetensors 权重。环境为 Python 3.12.16、CANN 9.2.1、torch_npu 2.10.0.post7。单副本、BF16、上下文 81,920、最大并发 2、分块预填充 4,096、页大小 64，实际 KV 池 131,072 Token。各组运行前清空专用实例缓存。接口探针使用的占位权重结果未纳入此表。

|实验|逐轮一致|观察|
|---|---:|---|
|[单会话缩时](evidence/ascend/quick/report.md)|33/33|输入 1,508,817 Token，两侧都命中 1,409,280，命中率 93.40298%|
|[页边界](evidence/ascend/boundary-128/report.md)|12/12|分别重复 63、64、65、127、128、129 Token 请求，第二次命中 0、0、64、64、64、128|
|[串行共享](evidence/ascend/serial/report.md)与[并发共享](evidence/ascend/overlap/report.md)|6/6|预热后各请求复用 4,096 Token。并发组实际请求时间有重叠|
|[无压力对照](evidence/ascend/control/report.md)|6/6|短分支全部可驻留|
|[容量压力](evidence/ascend/pressure/report.md)|5/6|命中率 CPU 16.65139%，服务端 26.13261%，差 −9.48122 个百分点|

## 如何解释

缩时实验沿用 Weka 驱动的合成输入，将轮间等待降至零，每次生成 1 Token。保留原始时间和输出预算的实验仅完成部分轮次，已停止，未报告总分。短实验无法证明完整负载或未知轨迹上的精度。

压力组按 A、B、C、A、D、B 顺序访问四条独立分支，每条 36,001 Token。最后一次访问 B 时，参考模型命中 0，服务端仍命中 20,480。一个可能原因是 CPU 按整条压缩叶边释放，而服务端分块写回后能保留部分前缀。运行 `python benchmarks/pressure_prediction.py` 可查看该假设的预测。8,192 分块复测尚未执行，原因有待验证。

## 证据和复现范围

[实验用例生成器](../benchmarks/ascend_cases.py)读取 prepare 输出，生成边界、压力、并发和缩时请求。生成器使用的人工分支由脚本直接构造。实测报告保留请求摘要、逐轮差分与配置。quick 和 pressure 另有可重新比较的 sim.json 和 server.json，后者已将本机模型路径替换为公开模型名。revision 为本次模型文件清单的摘要。未收录原始环境变量、服务地址、启动日志、权重或完整运行清单。

服务端重新运行需要可访问的独占 SGLang 实例。先阅读[预检和冷启动要求](phase4_results.md)。脚本 run_ascend.py 会在每个用例前请求清空缓存，只能用于已获授权的独占实例。
