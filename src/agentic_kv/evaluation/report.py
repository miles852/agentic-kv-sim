import json

from ..trace.loader import write_rows
from .compare import compare


def report(simulation, server, output):
    diff = output.with_name("diff.json")
    if len({p.resolve() for p in (simulation, server, output, diff)}) != 4:
        raise ValueError("report paths must be distinct")
    cpu = json.loads(simulation.read_text())
    remote = json.loads(server.read_text())
    r = compare(cpu, remote)
    write_rows(diff, [r])
    title = "离线 HTTP 夹具 · 无真实推理" if r["kind"] == "fixture" else "SGLang 服务端"
    lines = [f"# KV Cache 对账 · {title}", "", f"请求文件 SHA-256 为 `{r['requests_sha256']}`。",
             f"页大小 {r['config']['page_size']}，容量 {r['config']['capacity_tokens']} Token。",
             "监控快照不参与命中率计算。输入核对覆盖发送端摘要和服务端报告长度。",
             f"监控采集异常快照数为 {r['metrics_errors']}。", ""]
    if r["errors"]:
        lines += ["## 不可比", ""] + ["- " + e for e in r["errors"]]
    else:
        lines += ["|指标|CPU|HTTP 后端|", "|---|---:|---:|",
                  f"|请求数|{r['requests']}|{r['requests']}|",
                  f"|输入 Token|{r['input_tokens']}|{r['input_tokens']}|",
                  f"|命中 Token|{r['cpu_cached']}|{r['server_cached']}|",
                  f"|加权命中率|{r['cpu_rate']:.5%}|{r['server_rate']:.5%}|",
                  f"|淘汰页数|{cpu['summary']['evicted_pages']}|N/A|", "",
                  f"CPU 减 HTTP 后端为 {r['delta_pp']:+.5f} 个百分点。"
                  f"MAE 为 {r['mae']:.3f} Token，最大绝对差 {r['max_abs']} Token。",
                  f"完全一致 {r['exact']}/{r['requests']} 轮（{r['exact_rate']:.2%}）。"]
        first = r["first_difference"]
        if first:
            lines += ["", f"## 首个分歧 · {first['session_id']} 第 {first['turn_id']} 轮（从 0 计）",
                      "", "|轮次|CPU|HTTP|差值|", "|---|---:|---:|---:|"]
            lines += [f"|{x['turn_id']}|{x['cpu']}|{x['server']}|{x['delta']}|" for x in r["neighborhood"]]
        else:
            lines += ["", "逐轮命中量全部一致。"]
    output.write_text("\n".join(lines) + "\n", encoding="utf8")
    return r["comparable"]
