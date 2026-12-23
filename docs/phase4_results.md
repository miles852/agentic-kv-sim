# Phase 4A 离线验收与 A100 准备

## 已验证的范围

Python 3.14.4 标准库。28 项测试通过。只在 127.0.0.1 临时端口使用 HTTP 测试替身，没有连接用户服务器。测试替身按整页前缀查表，没有模型生成、容量淘汰或调度模拟。它通过 /server_info 声明 fixture，未指定 --fixture 时预检拒绝该来源。

从项目根目录运行下列命令。需要允许本机回环连接，输出目录应为新路径。

```bash
export PYTHONPATH=src
python -m unittest discover -s tests -v
python benchmarks/phase4_fixture.py results/phase4a-repeat
```

[离线报告](evidence/fixture/report.md)和[逐轮差分](evidence/fixture/diff.json)覆盖全部 33 轮。快速实验只将非末轮 wait_after_s 改为 0，保留输入和生成目标。输入共 1,508,817 Token，两侧各计 1,409,280 个命中，33 轮逐项一致。测试替身的监控 Gauge 故意返回 0.5，报告仍从每轮计数得出 93.40298%。这验证了协议和计算逻辑，真实设备上的独立结果见[昇腾报告](ascend.md)。运行清单中的临时端口随测试退出失效。

两轮差分夹具使用 8 和 12 个输入 Token。把第二轮后端命中从 8 改成 4 后，比较器识别出第 1 轮（从零计），CPU 40%，后端 20%，相差 +20 个百分点，MAE 2 Token，最大差 4 Token。另测正负误差相抵、配置变化、缺失计数、超时不重试、拒绝未经确认的冷态、清缓存失败、重叠请求和监控不可用。跨会话并发时首批提交顺序未必等于后端执行顺序，因此检查首次完成前已提交的请求中至少一次零命中。该检查无法独自证明空缓存，必须结合独占实例的冷启动声明或清理成功记录。

## Phase 4B 建议配置（尚未在 GPU 实测）

建议先用已有的单张 A100 40 GB，独占整卡，避免 MIG 分区和其他模型占用。以 [Qwen3-4B-Instruct-2507 的配置](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507/blob/main/config.json)估算。36 层、8 个 KV 头、头维度 128，BF16 每元素 2 字节。K 和 V 共计每 Token 147,456 字节。131,072 槽约占 18 GiB，约 40 亿参数的 BF16 权重约 7.5 GiB。合计约 25.5 GiB，未计 CUDA、激活、工作区和分配碎片。建议主机内存 32 GB 以上、空闲磁盘 40 GB 以上。两次完整实验仅原始等待就需要 3,556 秒，另计推理、部署和复测时间。

以下是依据 [SGLang v0.5.9 启动参数](https://github.com/sgl-project/sglang/blob/v0.5.9/python/sglang/srt/server_args.py)拟定的单会话起始配置。先在 GPU 主机的 SGLang 环境中确认实际版本、驱动、模型修订和所用注意力后端支持的页大小。MODEL_REVISION 设为部署使用的模型提交号。此处 81,920 是单请求上下文，131,072 是整个池的上限。

```bash
nvidia-smi
python -m sglang.launch_server \
  --model-path Qwen/Qwen3-4B-Instruct-2507 --revision "${MODEL_REVISION:?set model commit}" \
  --host 127.0.0.1 --port 30000 --dtype bfloat16 \
  --context-length 81920 --max-total-tokens 131072 --page-size 64 \
  --max-running-requests 1 --chunked-prefill-size 4096 \
  --radix-eviction-policy lru --enable-metrics --disable-cuda-graph
```

该设置用于 E0 至 E2，E4 需要并发大于 1。若 64 Token 页不受支持，按后端支持值调整并重新预检。若显存不足，先减小预填充分块，再降低 KV 上限并重新跑 CPU。64 Token 页下，最大单轮预算 69,841 Token 至少占 69,888 槽，实际还需调度余量。接近下限时不能默认能调度。不能通过截断请求凑容量。

## 真实端操作顺序

在同机或通过 SSH 本地转发访问服务，不公开管理端口。将 configs/phase4.example.json 复制为 configs/phase4.local.json，填入准确的 revision，并按部署的 tokenizer 校验词表和完整特殊 ID 集合。示例仅列常见特殊 ID。服务须显式提供同一修订、上下文长度、页大小及单副本 LRU 配置。预检从 internal_states[0].memory_usage.token_capacity 或唯一的有效容量 Gauge 读取池容量，不使用命令行上限替代。客户端可从 SGLANG_API_KEY 和 SGLANG_ADMIN_KEY 读取密钥，不把它们写入清单。只使用自己生成且可信的 manifest.json。

先做短请求 E0 和页边界 E1，再按以下命令运行完整 E2。每批使用独立目录。以下 fresh 代表操作者确认这是专用、刚完成冷启动且没有接受过业务请求的实例。预热过的实例需要在明确获准、独占且空闲时改为 --cold-start flush。没有显式选择时程序不会清缓存或开始生成。

```bash
export PYTHONPATH=src
python -m agentic_kv preflight --server http://127.0.0.1:30000 \
  --profile configs/phase4.local.json --requests results/requests.jsonl --run-dir results/e2-01
python -m agentic_kv simulate --requests results/requests.jsonl \
  --config results/e2-01/cpu.json --output results/e2-01/sim.json
python -m agentic_kv replay --backend sglang --manifest results/e2-01/manifest.json \
  --cold-start fresh --output results/e2-01/server.json
python -m agentic_kv compare --simulation results/e2-01/sim.json \
  --server results/e2-01/server.json --output results/e2-01/report.md
```

比较器以逐请求摘要、长度、目标输出、等待、配置、状态和请求范围为准。未获得服务端输入 ID 回显时，只能核实发送端摘要和服务端输入长度。监控缺失时记录错误，实际容量仍须可确认。失败批次退出非零，先检查 server.json 的 error 和 diff.json 的 errors。昇腾压力与并发测试已有独立记录，完整时序回放仍待完成。
