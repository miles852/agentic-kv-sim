# Phase 4 开发计划 · 真实 SGLang Server 对账

Phase 4A 已通过离线验证。Phase 4B 已完成[部分实测](../ascend.md)。见[验收与操作说明](../phase4_results.md)。目标是对每个请求回答“同一输入下，两侧各复用了多少 Token，第一次分歧发生在哪里，哪个实验支持原因判断”。先实现离线可测的对账工具，再接入独占服务。预计开发 4～5 小时，另计服务部署、真实回放和复测时间。

## 先确定可比范围

现有 results/requests.jsonl 来自 trace_0002，共 33 轮，输入 1,508,817 Token，最大输入加目标输出 69,841 Token，最大目标输出 2,563 Token。Phase 3 采用 64 Token 页、131,072 个槽位、冷启动、LRU、末 Token 重算、仅写回完整输入页。其 93.403% 是本地参考值。该负载未发生淘汰，不能单凭这一组结果验收 LRU 顺序。

现有 ID 是根据局部块哈希构造的合成序列，范围 [256,16640)。实验验证构造负载下的缓存行为，无法恢复原始对话。客户端优先复用标准库，不需要本地 GPU。真实测量依赖能访问的独占 SGLang 实例、模型与词表版本、有效配置和必要的管理权限。共享线上实例不得随意清缓存或施压。

## 开发顺序

|任务|预算|交付与退出条件|
|---|---|---|
|P4-01 结果契约和比较器|55～65 分钟|evaluation/compare.py。读 Phase 3 JSON 与服务端 JSON，按请求键配对。先用固定夹具测相等、已知偏差、乱序和不可比输入|
|P4-02 真实时钟与客户端|65～80 分钟|replay/clock.py 增加基于 monotonic 的时钟，replay/server_client.py 实现异步后端。复用 ReplayEngine，标准库 HTTP 调用放到 asyncio.to_thread，避免阻塞其他会话|
|P4-03 预检与采集|45～55 分钟|configs/phase4.example.json、服务探测和实验清单。记录有效配置、冷启动证据、逐轮指标及监控快照。无服务时用本地 HTTP 测试替身验证协议|
|P4-04 CLI 和报告|45～55 分钟|evaluation/report.py 和 CLI 生成机器可读差分与 Markdown 表，输出首个分歧及相关请求，保留原始报告|
|P4-05 联调与回归|30～45 分钟|运行现有 21 项回归、新增离线测试和真实小样本探针。具备服务时启动完整实验，结果写入 docs/phase4_results.md|

## 服务契约和实验清单

以 SGLang v0.5.9 为调研基线，实际部署版本须重新探测。每次实验单独目录，先生成 manifest.json，再锁定请求文件，最后从同一清单派生 CPU 参数与服务端回放设置。

1. 参考 [HTTP 接口](https://github.com/sgl-project/sglang/blob/v0.5.9/python/sglang/srt/entrypoints/http_server.py)。GET /server_info 获取启动参数和运行状态。只保存允许字段，避免记录密钥。确认版本、模型修订、上下文长度、页大小、LRU、Radix 开启、缓存层级、并行拓扑、分块预填充及调度设置。首轮选择单副本、单级缓存，禁用额外缓存层、推测解码和请求改写。记录实际有效 KV 槽位，可用 /metrics 的 sglang:max_total_num_tokens 和启动日志交叉确认。不能把配置上限、显存比例或多个副本容量之和当成单池实际容量。
2. 根据实际模型词表核查全部 ID、特殊 ID、上下文与最大生成预算。若需要重映射，扩展 prepare 及 parse_request，对两侧同时重新生成和验证前缀。禁用自动截断。若服务端不支持 64 Token 页或原始容量，按实际有效值生成 CPU 配置并重跑。容量不足以容纳最大请求时先跑标注范围的小样本，完整实验仍待验证。
3. 正式采样前做短请求预检。预热不计入报告。仅在明确授权的独占空闲实例上显式 POST /flush_cache，检查返回状态，禁止默认清缓存。也可使用可证明已冷启动的新实例。清理后不再发送生成式健康检查，确认首个有效请求为冷命中。每次独立实验重新建立冷态。
4. POST /generate，使用 input_ids、stream=false 和 sampling_params，温度 0、ignore_eos=true、max_new_tokens 取固定文件中的目标值。禁止二次套模板或把服务端回复追加到下一轮。请求发送前复算实际发送 ID 的摘要。按 [响应组装源码](https://github.com/sgl-project/sglang/blob/v0.5.9/python/sglang/srt/managers/tokenizer_manager.py) 提取 meta_info.prompt_tokens、cached_tokens、completion_tokens、finish_reason，保留实际输出 ID 或摘要（若可得）。发送端摘要和服务端长度只能验证发送内容与收到的长度，若无服务端 ID 回显，明确标记验证边界。
5. 真实时钟与 VirtualClock 统一微秒单位。首轮偏移和轮后等待只由引擎消费。HTTP 返回即完成，不额外 sleep 记录的 api_time_s。记录就绪、提交、接收时间和请求状态。超时或连接断开后禁止自动重发，避免重复改变缓存。标记该轮失败、后续跳过，受污染批次不能正式对账。
6. 在实验前后及运行中定时抓取 /metrics，带时间戳和实例标签保存 [sglang:cache_hit_rate](https://github.com/sgl-project/sglang/blob/v0.5.9/python/sglang/srt/metrics/collector.py) 等 Gauge。监控采样独立于请求，不延迟下一轮。记录缺失、窗口和标签，禁止把多个快照的简单平均当成全程命中率。服务端未暴露的淘汰和利用率记 N/A。

## 实验顺序

|实验|设计|能检验的问题|
|---|---|---|
|E0 协议与冷态|独占冷启动，重复一条短请求，固定生成 1 Token，保存响应和指标|请求是否按 ID 发送、冷缓存、cached_tokens 字段是否真实可用|
|E1 页边界|设实际页大小为 p，构造长度 2p−1、2p、2p+1 的重复请求，每组独立冷态，另测相同后缀不同父路径|首轮应无命中，重复轮按 floor((n−1)/p)×p 检查，区分末 Token 重算和页对齐|
|E2 主实验|同一份 33 轮请求，两侧独立冷启动，单会话、原始生成预算、原始等待，完整运行两次|定位真实工作负载首个差异，报告重复性。每次真实回放仅等待就有 1,778 秒，另加推理和网络时间|
|E3 淘汰压力|在独占可控池内构造同页长分支，复用旧分支后引入新分支，确认实际产生容量压力，再探测被淘汰前缀。对照无压力组|区分 LRU、压缩叶超额释放和分配时点。只有间接命中证据时不得声称测得淘汰次数|
|E4 并发共享|人工构造两会话共享相同预制 ID，先串行再重叠，记录提交和完成顺序。追加 CPU 按实测时序的诊断回放|区分并发写回可见性和引用保护。客户端时间只近似服务端调度，归因不足时标为待确认|

E0、E1 通过后再跑 E2。E3、E4 独立报告。优先完成单会话闭环，扩展实验若缺少容量或调度证据须明确留项。调整等待、输出长度或请求范围的快速实验使用新清单，不能替代主实验。

## 对账规则

- 配对键为 (session_id, turn_id)。比较文件 SHA-256、每轮摘要与服务端输入长度、目标和实际输出长度、会话内顺序、等待策略、缓存配置和冷态证据。跨会话完成顺序可不同。拒绝重复、缺失、范围不同、失败、截断、缺失命中量、非整数或超出 [0,prompt_tokens] 的计数。缺关键证据时写出不可比原因，返回非零。保留诊断差分，禁止将其标为有效结果。
- 命中率 H = Σ cached_tokens / Σ prompt_tokens。分母为零时不计算。每轮差值 d = CPU 命中量 − Server 命中量。报告两侧总量、命中率、带符号差 100×(Hcpu−Hserver) 个百分点、平均绝对误差 Σ|d|/N、最大绝对误差、完全一致轮数、首个不同请求和前后两轮。Server 零命中时仍可报告绝对差。
- 离线验收夹具用两轮输入 8、12，CPU 命中 0、8，Server 命中 0、4。期望 40% 对 20%，差 +20 个百分点，MAE 2 Token，最大差 4 Token。另测正负误差相抵、缺字段、HTTP 超时、清理失败、指标端点不可用、双会话互不阻塞。模拟服务结果必须标注 fixture，禁止作为真实结果。
- 误差调查按输入一致性、页边界、生成写回、分配与淘汰时点、并发可见性、监控窗口依次排查。对首个分歧保留原始证据，每次只改变一个变量。Phase 3 的 prompt_only 与真实生成 KV 写回存在已知差异，可追加固定 1 Token 输出的成对诊断实验。不能直接据此认定根因。
- 验收以可复现的有效对账和证据为准。没有依据时不预设误差阈值。分别声明离线工具验证、真实主实验、淘汰和并发验证的完成状态。

## 真实端 CLI（待联调）

以下命令以已启动的独占实例为例。预检生成运行清单和 CPU 配置，冷态在回放开始前单独确认。令牌从环境读取，不进入文件或命令历史。

```bash
export PYTHONPATH=src
python -m agentic_kv preflight --server http://localhost:30000 --profile configs/phase4.local.json --requests results/requests.jsonl --run-dir results/e2-01
python -m agentic_kv simulate --requests results/requests.jsonl --config results/e2-01/cpu.json --output results/e2-01/sim.json
python -m agentic_kv replay --backend sglang --cold-start fresh --manifest results/e2-01/manifest.json --output results/e2-01/server.json
python -m agentic_kv compare --simulation results/e2-01/sim.json --server results/e2-01/server.json --output results/e2-01/report.md
python -m unittest discover -s tests -v
```

每次保留 manifest.json、cpu.json、sim.json、server.json、metrics.jsonl、diff.json 和 report.md。README 给出从预检到报告的复现命令。
