# Phase 3 上游调研与运行边界

## 版本和选择

- [HiSim 版本清单](https://github.com/alibaba/tair-kvcache/blob/980043de06291594eab39ed17f1b80d2f693390e/hisim/src/hisim/simulation/sglang/version.py)列出 0.5.6 至 0.5.9 的若干兼容版本。[集成入口](https://github.com/alibaba/tair-kvcache/blob/980043de06291594eab39ed17f1b80d2f693390e/hisim/src/hisim/simulation/sglang/sglang_bench.py)安装 Scheduler、ModelRunner 和 HiRadixCache 等 hook，并可把 token_ids 交给生成引擎。Phase 2 自有时钟负责闭环，避免再次调度。
- 选取 [SGLang v0.5.9 RadixCache](https://github.com/sgl-project/sglang/blob/8e9ed11dc00b7661d2a738a3ed75164fb967010e/python/sglang/srt/mem_cache/radix_cache.py)。create_simulated 可不提供真实内存池，但模块导入依赖 torch 等包。分配器提供 device 和 free。match_prefix 对齐完整页，inc_lock_ref 和 dec_lock_ref 沿父路径操作。拆边时继承引用。evict 使用候选叶的优先级，释放整条叶边后重新检查父节点。实际完成路径可能写入已提交的输出 KV。
- [schedule_batch.py](https://github.com/sgl-project/sglang/blob/8e9ed11dc00b7661d2a738a3ed75164fb967010e/python/sglang/srt/managers/schedule_batch.py#L897-L901) 普通请求查找上限为输入长度减一，logprob 可进一步缩短。服务侧 cached_tokens 还受调度与增量计数影响。当前仅建模普通请求。

## 可复现探针

本机 Python 3.14.4。运行以下命令分别在导入阶段得到 ModuleNotFoundError，缺少 hisim 和 sglang，torch 也未安装。

```bash
python -c 'import hisim.simulation.sglang.sglang_bench'
python benchmarks/probe_sglang.py
```

[上游依赖](https://github.com/sgl-project/sglang/blob/v0.5.9/python/pyproject.toml)包含 torch 2.9.1、sgl-kernel 0.3.21。pip dry-run 找到了对应轮子，但下载 sgl-kernel 时超时，未安装依赖。未据此判定 CPU 不兼容。探针预期插入 8 Token，匹配前 4 个，锁定时只能释放后 4 个，解锁后释放其余部分。该探针仍待在具备依赖的环境执行。

本次交付按计划采用标准库独立参考实现 cpu_reference_v1。已完成行为单测与本地独立前缀核对。未加载 HiSim 或 SGLang，尚未完成上游运行差分。更换实际对账版本时应重新核查接口与统计口径。
