# Phase 2 验收记录

Python 3.14.4，标准库，输入为 Phase 1 的 trace_0002。默认 seed=0、起始偏移为 0。执行两次以下命令，第二次改用临时目录。cmp 对两份请求和两份事件分别比较，均逐字节相同。

```bash
export PYTHONPATH=src
python -m agentic_kv prepare --trace data/processed/agentic.jsonl --output results/requests.jsonl
python -m agentic_kv replay --backend mock --requests results/requests.jsonl --output results/events.jsonl
python -m unittest discover -s tests -v
sha256sum results/requests.jsonl results/events.jsonl
```

|文件|SHA-256|
|---|---|
|requests.jsonl|ec9d0d4fb858bcffe778493780a190eba5999ccacee9688137f47413b04ed568|
|events.jsonl|99c7298781eb4cedd059296db3330dc66ca1729de52237913e48b8bedc7150dc|

## 实测

|项目|结果|
|---|---:|
|成功 / 失败 / 跳过|33 / 0 / 0|
|输入 / 目标输出 Token|1,508,817 / 18,463|
|服务时间 / 等待时间|301.05 / 1,778 秒|
|第 0 轮完成 / 第 1 轮提交|5.23 / 8.23 秒|
|末轮提交 / 完成|2,075.31 / 2,079.05 秒|
|相邻轮完整公共前缀块数合计|22,020|
|超出已知完整前缀的偶然匹配 Token 总数|0|

末轮比原记录的到达时间晚 1.31 秒。每次提交按上一轮完成时间和 wait_after_s 计算，因此会累积源数据时间残差。虚拟时间采用整数微秒，日志单位为秒。相同时间先处理完成，再按请求键提交。事件按提交顺序记录，跳过的轮次没有提交时间。可用 --offset trace_0002=2.5 增加首轮偏移。

12 项测试通过。两个记录型后端使用不同回复和耗时，逐键输入 ID 与摘要相同。双会话夹具中 A0 从 5 秒延长到 9 秒，A1 提交由 7 秒推迟到 11 秒，B1 仍在 3 秒提交。单会话失败后跳过后续轮次，另一个会话正常结束。

## 适用范围

shake256-u14-v1 按种子、会话和局部哈希生成整块，按会话和轮次独立生成尾部，ID 范围为 [256, 16640)。仅供离线使用。接入模型前必须核对词表及特殊 ID，重新构造双方共用的请求。真实轨迹未含消息，recorded_history 会给出明确错误。

模拟后端只复用记录的服务时间，输出长度为目标值。没有执行模型生成、LRU 或真实服务器请求。cached_tokens 为空，公共前缀块数不能直接当作缓存命中量。当前实现将样本载入内存，未验证全量语料的内存开销。
