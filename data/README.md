# 样本来源与许可

- 原作者为 SemiAnalysis。原始数据集为 [semianalysisai/cc-traces-weka-042026](https://huggingface.co/datasets/semianalysisai/cc-traces-weka-042026/tree/ae1ab9b568b8b5896c561692c40a6703cf5f8525)，[数据卡](https://huggingface.co/datasets/semianalysisai/cc-traces-weka-042026/blob/ae1ab9b568b8b5896c561692c40a6703cf5f8525/README.md)标注 Apache-2.0。许可文本见 [LICENSE](../LICENSE)。
- [原始样本](raw/agentx_weka/trace_0002.jsonl)保留上游 traces.jsonl 第 2 行原始字节。该目录名来自项目约定，尚未确认与主办方指定的 AgentX 版本一致。
- [规范化样本](processed/agentic.jsonl)由本项目转换，拆为 33 行，重命名字段、增加轮次和尾块长度，将下一轮的等待映射至本轮结束后。详见[字段说明与文件校验值](../docs/trace_format.md)。
- 不向仓库添加私有对话、原始服务器日志、下载缓存或其他未经许可的数据。其他样本放在本地并显式传入 CLI。
