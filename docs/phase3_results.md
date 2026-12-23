# Phase 3 离线验收报告

在 Python 3.14.4 下，使用标准库参考模型、Phase 2 的 33 轮固定合成 ID 和 [phase3.json](../configs/phase3.json) 冷启动。无需 GPU、PyTorch 或模型权重。上游探针状态见[调研记录](hisim.md)。

```bash
export PYTHONPATH=src
python -m agentic_kv simulate --requests results/requests.jsonl --config configs/phase3.json --output results/sim.json
python -m unittest discover -s tests -v
```

|指标|实测|
|---|---:|
|完成 / 失败 / 跳过|33 / 0 / 0|
|输入 / 命中 / 未命中 Token|1,508,817 / 1,409,280 / 99,537|
|Token 加权命中率|93.403%|
|容量|131,072 Token，2,048 页，每页 64 Token|
|物理占用峰值|1,541 页，75.244%|
|结束占用|1,539 页，75.146%|
|淘汰调用 / 移除叶 / 释放页|0 / 0 / 0|
|结束在途页 / 锁定页|0 / 0|
|虚拟耗时|2,079.05 秒|

[完整报告](evidence/sim.json) 的 SHA-256 为 ebd8ae7735147e5111aad0b6d53dc73a86eaa6d0beac1e417a72086bc2c7ca27。两次 CLI 执行经 cmp 逐字节一致。21 项测试通过。逐轮摘要、提交和完成时间与 Phase 2 相同。基于原始局部块哈希的独立历史前缀树逐轮核对命中量，另用 100 个固定种子的短请求对照朴素扫描。

该样本的完整前缀全部能驻留，所以不能用这次运行验证淘汰顺序。独立的三页纯树夹具 AB、AC、AB、AD 命中 0、4、8、4，淘汰 C。另测压缩叶超额释放、父节点再次入选、锁定路径拆分、双重引用、并发冷写回去重和全锁定失败。纯树测试用 full_prefix，默认配置用 recompute_last。

## 解释边界

每轮先计算原始整页命中，再按最后一个 Token 重算规则限制查找长度。提交时按输入和目标输出总长向上取整预留，完成时仅写回完整输入页。在途私有页与驻留页相加得到物理占用，锁定页包含在驻留页中。时间沿用记录耗时，未预测加速。容量不足且无法淘汰时返回 capacity_blocked，终止该会话，报告 complete=false，CLI 返回非零。

真实输出 ID 未知，模型不模拟生成内容复用、分块预填充、排队和抢占。实际分配时点、同刻 LRU 排序和输出写回可能造成偏差。93.403% 是构造负载上的仿真命中率，缩时实测与压力测试另见[昇腾结果](ascend.md)。
