# Agentic KV Replay & Simulator

用 Python 在 CPU 上回放多轮 Agent 请求，模拟按页管理的 Radix LRU 缓存，并逐轮核对 SGLang 的 `cached_tokens`。离线运行只需 Python 3.10+ 标准库，无需 GPU、模型权重或 PyTorch。

**一次真实设备实验** · 在 Ascend 910B2C 上，33 轮缩时回放的逐轮命中量全部一致。另一个容量压力用例中，CPU 少预测了 20,480 个命中 Token。两个实验使用同一套比较器，详见[实测结果与局限](docs/ascend.md)。

## 在本地跑一次

在项目根目录执行，以下命令适用于 Linux、macOS 和 WSL。

```bash
export PYTHONPATH=src
python -m agentic_kv prepare --trace data/processed/agentic.jsonl --output results/requests.jsonl
python -m agentic_kv simulate --requests results/requests.jsonl --config configs/phase3.json --output results/sim.json
```

预期完成 33 轮，输入 1,508,817 Token，命中 1,409,280 Token，加权命中率 **93.403%**。配置为 64 Token 一页、容量 131,072 Token。本次无淘汰。虚拟时间为 2,079.05 秒，程序会跳过真实等待。

也可以在虚拟环境执行 `python -m pip install .`，用 `agentic-kv` 代替 `python -m agentic_kv`。示例数据和配置保留在仓库内。

## 不连接服务器也能复查实测结果

```bash
export PYTHONPATH=src
python -m agentic_kv compare \
  --simulation docs/evidence/ascend/pressure/sim.json \
  --server docs/evidence/ascend/pressure/server.json \
  --output results/review/report.md
```

打开生成的 `results/review/report.md`，查看首个分歧与相邻请求。将两条输入路径中的 `pressure` 换成 `quick` 可以复核缩时回放。原始等待和原始生成预算同时保留的真实长跑已暂停，未计入实测结论。

## 数据如何流动

```text
Weka JSONL → convert → 逐轮轨迹 → prepare → 固定 input_ids
                                            ├─ simulate → CPU Radix LRU
                                            └─ replay   → Mock / SGLang
                                                           ↓
                                              compare → 逐轮差分与报告
```

- **输入** · 样本是 SemiAnalysis 公开 Weka 轨迹的一条完整会话。源文件只提供局部块哈希、长度和时间。程序确定性构造输入 ID，保留已知完整块前缀。原始消息、Assistant 原文和跨会话前缀无法从该样本恢复。
- **回放** · 每个会话在上一轮完成并经过轮后等待后再提交。不同会话可并发。CPU 使用虚拟时钟，HTTP 使用单调时钟。
- **缓存** · 独立 CPU 参考模型支持 LRU、压缩前缀树、末 Token 重算、引用计数和整段叶节点淘汰。整轮预留容量，仅在完成时发布输入完整页。尚未集成 HiSim 或其他策略。
- **比较** · 按会话和轮次配对，核对发送端摘要、输入长度及有效配置。命中率为总命中 Token 除以总输入 Token。监控 Gauge 单列采集。

## 更多命令与测试

```bash
export PYTHONPATH=src
python -m agentic_kv convert --input data/raw/agentx_weka --output results/converted.jsonl
python -m agentic_kv replay --backend mock --requests results/requests.jsonl --output results/events.jsonl
python -m unittest discover -s tests -v
```

测试使用临时文件和本机回环端口，不需要运行中的 SGLang。完成 prepare 后，可执行 `python benchmarks/phase4_fixture.py results/fixture-01` 跑完整 HTTP 夹具，输出目录须为新路径。

## 文档与代码

|主题|入口|
|---|---|
|数据来源和格式|[样本说明](data/README.md) · [字段映射](docs/trace_format.md) · [转换器](src/agentic_kv/trace/)|
|请求与调度|[回放验证](docs/phase2_results.md) · [回放器](src/agentic_kv/replay/)|
|缓存建模|[CPU 验收](docs/phase3_results.md) · [上游调研](docs/hisim.md) · [模拟器](src/agentic_kv/simulator/)|
|真实服务端|[昇腾结果](docs/ascend.md) · [服务预检与使用](docs/phase4_results.md) · [比较器](src/agentic_kv/evaluation/)|
|项目演进|[历史设计](docs/plans/) · [与正式赛题的差距](docs/competition_gap.md)|

代码采用 [Apache-2.0](LICENSE)。数据来源及衍生文件说明见 [data/README.md](data/README.md)。
