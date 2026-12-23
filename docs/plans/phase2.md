# Phase 2 开发计划 · 共用 Agentic Replay Engine

离线实现已完成，详见[验收记录](../phase2_results.md)。预计 3～4 小时。交付一个离线可运行的闭环引擎和两份可核查的产物，即固定请求文件与逐轮回放日志。使用标准库和模拟后端，无需 GPU、模型或网络。

## 先锁定验收基线

固定输入为 [Phase 1 产物](../../data/processed/agentic.jsonl)。默认首轮从 0 秒开始，模拟后端按 api_time_s 完成请求，无排队。

|检查项|预期|
|---|---:|
|trace_0002 成功轮次|33，编号 0 至 32|
|输入长度合计 / 目标输出长度合计|1,508,817 / 18,463|
|服务时间合计|301.05 秒|
|32 个间隔的等待合计|1,778 秒|
|最长等待|787 秒|
|第 0 轮完成 / 第 1 轮提交|5.23 / 8.23 秒|
|末轮提交 / 完成|2,075.31 / 2,079.05 秒|

原始末轮到达为 2,074 秒。闭环累计提交时间比它晚 1.31 秒，来自逐轮时间残差。日志保留原始到达与模拟提交两个值，不用强制对齐时间戳来消除偏差。上述数值只用于默认模拟后端。

## 依赖顺序与交付物

|步骤|预算|文件与完成条件|
|---|---:|---|
|1. 固化输入与契约|25～30 分钟|trace/loader.py、replay/interfaces.py。读取 JSONL，按 session_id 分组，检查轮次从 0 连续递增、键唯一、时长非负有限、末轮等待为 null，非末轮必须有等待值。错误包含行号及请求键。|
|2. 生成固定请求|40～55 分钟|replay/prepare.py。实现 prepare CLI，保存逐轮 input_ids、长度、来源、摘要和构造参数。验证真实样本完整块前缀、尾部和跨会话隔离。|
|3. 实现闭环调度|60～75 分钟|replay/engine.py、clock.py、mock.py。先写双会话时序测试，再实现共享虚拟时钟、后端完成通知、等待和异常处理。|
|4. CLI 与回归|55～80 分钟|接入 __main__.py，新增 tests/test_prepare.py、tests/test_replay.py 和 docs/phase2_results.md。运行完整样本两遍，逐轮比对请求与事件，记录命令、摘要、偏差及失败数。|

步骤 1 后可先用手写短请求验证调度。步骤 4 合并两条路径。每一步保持 Phase 1 测试通过。

## 接口边界

- TraceTurn 遵循[字段映射](../trace_format.md)。PreparedRequest 用 (session_id, turn_id) 标识，携带只读 input_ids、input_digest、input_source、output_tokens、arrival_s、api_time_s、wait_after_s。摘要统一为紧凑十进制 JSON 数组 UTF-8 字节的 SHA-256，加载时复核长度和摘要。
- prepare 只执行一次。Weka 路径用固定版本、种子及允许的 Token ID 集合，从 (session_id, hash_id) 确定性生成整块。对不同块的完整序列检测碰撞。未知尾部按请求键独立生成。检查生成前后相邻请求的完整块最长公共前缀，记录可能的页内偶然匹配。默认 ID 范围仅供离线测试，接入真实模型前按词表和特殊符号重新准备一次，两个后端使用同一文件。
- 当前输入标注 synthetic_ids，不能反推出 Assistant 原文或真实生成 KV。预留 recorded_history 构造入口，缺少消息或 tokenizer 时显式报错。后端响应不能改变后续预制请求。
- ReplayEngine.run 接收请求、起始偏移、时钟和后端。Backend.execute(request) 异步返回结果。模拟后端按记录耗时完成，测试可覆盖单轮耗时。引擎记录提交与完成时间，输出每轮一条 Observation，含请求键、摘要、原始到达、就绪、提交、完成、轮后等待、状态和错误。缓存指标未知填 null。
- 每个会话至多一条在途请求。首轮就绪时间为配置偏移加首轮 arrival_s，偏移默认 0 且写入日志。后续就绪时间为上一轮完成时间加上一轮 wait_after_s。只消费这一个等待字段，末轮直接结束。出错则终止该会话后续轮次，其他会话继续，汇总失败与跳过数量，CLI 返回非零。
- 全局虚拟时钟以整数微秒维护事件队列。并发任务注册定时事件，当前可运行任务全部让出后才跳到下一时刻。相同时间先处理已到期完成，再按会话 ID 和轮次提交就绪请求。零耗时新事件在同一时刻继续处理。禁止每个会话独自累加全局时间。为后续真实端保留单调时钟接口。

## 必过测试

1. 真实会话逐轮核对上表，验证所有轮次恰好提交一次，重复运行请求和事件文件字节一致。
2. 两个独立小会话都从 0 开始。A0 耗时 5 秒、等 2 秒，B0 耗时 2 秒、等 1 秒，A1 和 B1 各耗时 1 秒。预期提交 A0@0、B0@0、B1@3、A1@7，最终在 8 秒结束。将 A0 延长到 9 秒后仅 A1 改为 11 秒提交。另测非零起始偏移。
3. 两个记录型后端读取同一份请求，对每个键逐项比较 input_ids 和摘要。改变后端返回文本和耗时，确认后续输入保持一致。
4. 覆盖零等待、同刻完成和提交、末轮、空输入、重复键、缺轮、负时间、篡改摘要、单会话中途失败。验证已失败会话不会继续提交。
5. 检查相同局部块在同会话复用，跨会话隔离，非整块尾部不补齐。全量输入长度与原始记录一致。

## 离线命令

```bash
export PYTHONPATH=src
python -m agentic_kv prepare --trace data/processed/agentic.jsonl --output results/requests.jsonl
python -m agentic_kv replay --backend mock --requests results/requests.jsonl --output results/events.jsonl
python -m unittest discover -s tests -v
```

上述测试通过并写出验收报告后进入 Phase 3。HiSim、LRU、真实 HTTP 服务、真实模型词表及服务端对账留给后续阶段。模拟结果仅验证负载和调度语义。
