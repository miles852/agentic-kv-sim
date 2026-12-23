# Phase 1 · Weka 转换与验收

样本来自 [SemiAnalysis cc-traces-weka-042026](https://huggingface.co/datasets/semianalysisai/cc-traces-weka-042026/tree/ae1ab9b568b8b5896c561692c40a6703cf5f8525)，数据卡标注 Apache-2.0。保留 traces.jsonl 第二行原始字节，包括换行。尚未确认它与特定 AgentX 基准发行版完全一致。

## 重新获取与验证

仓库已含样本，离线验证直接运行 README 的命令。重新下载时可只取前 4 MiB，最后一个不完整行不参与验证。

```bash
curl -fsSL --range 0-4194303 --max-filesize 5000000 'https://huggingface.co/datasets/semianalysisai/cc-traces-weka-042026/resolve/ae1ab9b568b8b5896c561692c40a6703cf5f8525/traces.jsonl' -o /tmp/weka.part
sed -n '2p' /tmp/weka.part | sha256sum
head -n 2 /tmp/weka.part > /tmp/weka-two.jsonl
PYTHONPATH=src python -m agentic_kv convert --input /tmp/weka-two.jsonl --output /tmp/weka-two-out.jsonl
```

原始第二行 SHA-256 为 `166def3908fcb9baf7b80d41e560a8f693253924c9284da07a010c30345154e3`。
规范化样本 SHA-256 为 `ee43712a4a560982ec401e5b4ac306b57ac3c6bdcc95846199e48c0a4d9402a9`。

## 数据契约

输入为单个 JSONL 或目录下递归排序的 JSONL，每行一个完整会话。输出每行一轮，按源顺序排列。拒绝重复会话 ID、时间倒退、非法长度和块数不符，失败时保留已有输出。

|源字段|输出|含义|
|---|---|---|
|id、requests 下标|session_id、turn_id|联合主键，轮次从 0 开始|
|t、api_time|arrival_s、api_time_s|会话相对到达时间、服务耗时，单位秒|
|think_time|think_time_s|原始等待，含工具执行或用户等待|
|下一轮 think_time|wait_after_s、wait_source|本轮结束后等待，末轮 null，来源 terminal|
|in、out|input_tokens、output_tokens|长度，非原始 Token ID|
|block_size、hash_id_scope、hash_ids|同名|仅支持 local，跨会话不可直接比较|
|in % block_size|tail_tokens|未提供哈希的尾部长度|
|type、model、stop、input_types、output_types|同名|按存在情况保留|
|messages、assistant、assistant_reply|同名|可选透传，真实样本没有这些字段|

顶层 models、system_tokens、tool_tokens 保留在原文件。源数据未提供消息内容，不能还原 Assistant 原文或直接交给 SGLang agentic_trace 加载器。后续需用共用请求构造器生成可复现的输入，并标注合成来源。

## 等待方向的实测依据

在 trace_0002 中，首轮从 0 秒开始，耗时 5.23 秒，第二轮在 9 秒到达。首轮 think_time 为 0，第二轮为 3 秒。按下一行的等待计算，残差为 0.77 秒。

timing_residual_s = 下一轮到达 − 当前到达 − 当前服务耗时 − 下一轮 think_time。原始等待存在时保留残差，缺失时用时间差推算等待并标记 inferred，推算为负则报错。回放只消费 wait_after_s 一次。该方向依据此版本实测，其他来源应重新核对。

|会话|轮数|用下一行等待的最大绝对残差|用当前行等待的最大绝对残差|
|---|---:|---:|---:|
|trace_0001|41|0.81 s|2882.64 s|
|trace_0002|33|0.90 s|778.93 s|

两会话共 72 个间隔均在 1 秒内。仓库保留较短的 trace_0002，其输入长度合计 1,508,817，输出长度合计 18,463，轮间等待合计 1,778 秒。最长单轮输入 69,787 Token，后续运行前需核对上下文与 KV 容量，4096 Token 无法容纳该会话的任一完整请求。
