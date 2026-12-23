# Phase 3 开发计划 · CPU Radix LRU 仿真

独立参考模型已完成，见[验收报告](../phase3_results.md)。上游运行差分待验证。预算 5～7 小时，含一次最小上游接入验证。交付一个可离线运行的 simulate 命令，复用 Phase 2 的 PreparedRequest、ReplayEngine 和 VirtualClock。输入文件固定，冷缓存启动，输出逐请求命中、容量变化、淘汰记录和汇总。真实服务端误差留到 Phase 4。

## 1. 先决定复用路径（45～60 分钟）

先在 docs/hisim.md 记录两个上游的提交、依赖、Python 版本、CPU 环境和可重复的验证命令。下面是 main 分支的源码线索，尚未在本机运行。

- [Tair HiSim 的 SGLang 入口](https://github.com/alibaba/tair-kvcache/blob/main/hisim/src/hisim/simulation/sglang/sglang_bench.py) 安装 Scheduler、ModelRunner 和 HiRadixCache 等 hook，支持传入 token_ids。先查兼容版本，确认能否通过 HiSim 单独调用单级缓存并读取逐请求统计，避免两套调度器重复推进时间。
- [SGLang RadixCache](https://github.com/sgl-project/sglang/blob/main/python/sglang/srt/mem_cache/radix_cache.py) 的 create_simulated 支持 page_size 和 mock_allocator。核对所选版本中 match_prefix、insert、inc_lock_ref、dec_lock_ref、evict 的参数、返回值和分配器释放接口。源码按候选叶节点淘汰，释放长度可能超过所需页数。
- 从 [SGLang 请求调度代码](https://github.com/sgl-project/sglang/blob/main/python/sglang/srt/managers/schedule_batch.py) 追踪实际 lookup key、最后一个 Token 的重算条件、完成写回长度及 cached_tokens 的上报路径。用完全重复且页对齐的请求单独验证，不能只看树的匹配长度。

最小探针在无 GPU 环境执行插入、部分命中、加锁、尝试淘汰、解锁、再次淘汰，验证被释放的页号与占用。优先复用兼容的 HiSim 路径或其依赖的 SGLang 缓存类。若运行时需要不可用的依赖，记录错误并实现相同接口的本地 CPU 参考模型。仅在探针通过后标记对应上游已接入。不要同时维护两套生产实现。若只能运行参考模型，单列上游差分验证为未完成项。

## 2. 建立单级缓存模型（90～120 分钟）

在 src/agentic_kv/simulator/ 中实现 cache.py 适配层和容量账本。仅当上游不可用时增加 radix.py 等本地实现。只做 LRU，不扩展多级缓存、其他策略或容量扫描。

- 配置字段为 policy、page_size、capacity_tokens、writeback 和 lookup_rule。容量是可用 KV Token 槽位，页数 P = capacity_tokens / page_size。拒绝非正数和非整页容量。Weka 的 64 Token 块是数据编码粒度，模拟页大小是独立参数。
- 以连续 Token 前缀匹配，每个分支由父路径和当前页共同确定。遇到分歧即停止，压缩边按完整页拆分。原始匹配与请求可复用量分别记录。若调度层要求重算末 Token，先限制查找长度到 max(0, n−1)，再向下对齐页。保留纯树测试模式，报告标明实际规则。
- 命中路径更新访问次序并加锁，同一页被多个请求引用只计一次容量。淘汰时从引用为零的叶节点中选最久未用者，删除后重新检查父节点。参考模型用单调访问序号与稳定节点编号打破同刻平局。若上游使用其他顺序，记录差异。
- 分开记账已写入树的页、在途独占页和空闲页。锁定页属于树内页。每次变更断言三者之和等于 P，引用非负，锁定页不可淘汰。短尾即使不能复用也要占用在途物理页。

## 3. 接入闭环后端（75～105 分钟）

实现 backend.py 中的 CPUSimulatorBackend.execute(request)。保持请求文件只读，禁止按会话重建 Token。沿用 Phase 2 请求键与输入摘要。

1. 提交时查找前缀并保护命中路径。初版按 ceil((输入长度 + 目标输出长度) / 页大小) 预留整次请求的峰值页数，扣除已锁定的命中页。预留是保守近似，可能比逐 Token 分配更早触发淘汰。预检单请求超过总容量时报告请求键、所需页数及可用页数。
2. 空闲不足时先判断可回收总量。能满足再执行 LRU。若受其他请求锁定而无法分配，首版明确返回 capacity_blocked，回滚本次锁和预留，记录失败，禁止把失败当作零命中。沿用引擎的会话隔离，结果标为不完整并返回非零。禁止在当前虚拟时钟外等待未注册的锁释放，否则所有会话可能停住。
3. 调用 clock.sleep(request.api_time_s, request.key, completion=True) 保持请求重叠。首版仅完整写回后对其他请求可见。两个并发冷请求允许重复预留，完成时重新检查已发布前缀，合并重复页，禁止重复计费。
4. 完成时 writeback=prompt_only 仅发布输入的完整页。没有真实输出 IDs，输出只占预留容量。释放未写回的输出及尾页，并在 finally 清理引用和临时分配。此模型不覆盖生成 KV 命中、分块预填充或抢占重排。后续拿到真实输出 IDs 后再校准。
5. 使用现有 RequestResult.cached_tokens 返回请求命中。单独按请求键保存缓存事件，与引擎日志合并。不得改变 MockBackend 的输出格式。模拟耗时来自原轨迹，不据此推断缓存带来的加速。

## 4. CLI 与指标（45～60 分钟）

以下为目标命令，开发完成后执行。配置文件拟放在 configs/phase3.json，初始冷启动，policy=lru，page_size=64，capacity_tokens=131072，writeback=prompt_only。lookup_rule 在步骤 1 核对后显式固定，若未确认则标记为假设。

```bash
export PYTHONPATH=src
python -m agentic_kv simulate --requests results/requests.jsonl --config configs/phase3.json --output results/sim.json
python -m unittest discover -s tests -v
```

容量选择依据为当前 33 轮中最大输入加目标输出 69,841 Token，按 64 对齐至少需 1,092 页，即 69,888 个槽位。131,072 提供 2,048 页，用于单一离线实验。是否触发淘汰由实测决定，容量压力由小型测试覆盖。Phase 4 按服务器实际生效容量重跑双方。

results/sim.json 必须包含以下内容。

- 实验元数据包括请求文件 SHA-256、配置、实现来源及版本、计时与写回假设、完成状态。
- 逐轮保留请求键、输入摘要、时间、输入长度、原始命中、可复用命中、未命中、锁定页、预留页、淘汰页、结束占用和错误。记录每次淘汰的触发请求、目标页数、释放页数和叶节点顺序，便于定位首个分歧。
- 汇总请求成功、失败和跳过数。命中率 = 成功请求 cached_tokens 之和 / 对应 input_tokens 之和。分母为零时返回 null。失败批次不得进入正式对账。
- 分列淘汰调用次数、实际移除叶节点数、释放页数。物理利用率 = (树内页 + 在途独占页) / 总页数。分别报告峰值和末态。运行结束时断言在途页和所有引用归零，允许树保留缓存。

## 5. 测试与验收（45～75 分钟）

小型用例按页大小 4 构造 A、B、C、D 四个不同整页。纯树测试不施加末 Token 限制，输出预算为 0。调度层单独测边界。

|测试|验收结果|
|---|---|
|冷启动与共享|依次 AB、AC、AB、AD，容量 3 页，命中 0、4、8、4，最后淘汰 C，命中率 50%|
|末 Token 重算|重复 8 Token 输入，树可匹配 8，若保留最后一个 Token 重算则只能用 4。9 Token 输入上限为 8|
|路径与尾页|AB 后查询 DB 命中 0。3 Token 输入占用 1 页，完成后无完整页。整页边界两侧均测试|
|压缩边与淘汰|长公共前缀处分叉，删除叶后检查父节点资格。分别核对请求释放页数与实际释放页数|
|锁与并发|预热 A 后两个会话重叠命中 A，引用 0→1→2→1→0。其间制造容量压力，A 不得被淘汰|
|重复写回|两个冷请求同时提交相同页，均未提前命中，完成后只存一份，重复预留已释放|
|容量与异常|单请求超限、全部锁定、执行失败均有明确结果，无引用泄漏、超分配或虚拟时钟死锁|
|真实工作负载|固定请求文件运行两次，33 轮成功，输入合计 1,508,817，最终虚拟时间 2,079.05 秒，逐轮摘要与 Phase 2 一致，两次 JSON 字节一致|
|独立核对|无淘汰的短序列用朴素历史前缀扫描核对逐轮命中。上游探针可用时对相同事件序列差分，记录第一处偏差|

Phase 2 的 22,020 个相邻公共块不能作为命中量验收值。缓存可能保留更早轮次的分支，也可能因容量或末 Token 规则减少命中。真实样本只有一个会话，且局部哈希按会话隔离，必须人工构造共享 Token 的并发夹具。

最终交付 docs/hisim.md、模拟器与测试、configs/phase3.json、results/sim.json、docs/phase3_results.md，保留 Phase 1/2 的 12 项回归。报告区分已验证行为、近似规则和待验证的上游差异。只有 Phase 4 的真实服务端数据可以用于估算仿真误差。
