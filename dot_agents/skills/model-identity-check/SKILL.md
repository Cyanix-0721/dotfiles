---
name: model-identity-check
description: 核实 API/网关实际服务的模型版本与实测 TPS——用 Dubias（lm.ikale.io / lmfpd）数字指纹检测，结合 magpie 路由、渠道元数据与 usage 计算吞吐。当用户问“当前是不是某版本的某模型”“测下实际模型/吞吐”“是不是被降级/混跑/限速”，或怀疑中转偷换模型快照时加载。
---

# 模型身份与 TPS 实测

回答两个问题：接口背后到底是谁（哪个模型、哪个日期版本），以及真实 TPS 是多少。证据按“路由/元数据 → Dubias 指纹实测 → TPS 统计”递进；不要只凭模型自报、响应里的 `model` 名或 config 默认值下结论。

## 0. 先定位本轮真实路由（不额外花额度）

- Codex + magpie：`~/.codex/config.toml` 的 `model` 可能不是当前线程实际用的。
- 查本轮实际路由：

  ```powershell
  $r = Invoke-RestMethod "http://127.0.0.1:3425/v1/magpie/route?session=$env:CODEX_SESSION_ID"
  $r.route | Select-Object asked, model, effort, served, status, done
  $r.route.tries | Format-Table model, effort, status
  ```

  `tries` 有多个模型 = 发生过 fallback。`served` 是上游回包自称的模型名。
- 网关与数据目录：`magpie status --json`（给 url / data 路径；scoop 版通常在 `...\apps\magpie-ai-latest\current\data`）。
- 渠道元数据：`<data>\cache\providers-state.json` → `providers.providers[]` 里找 `id=<provider>` → `.models[]` 找目标模型，看 `name` / `released` / `efforts` / `context` / `output`。`released` 能直接把别名对上日期（如 `2026-12-14`）。
- 注意：`served` 常不带日期（例 `DeepSeek-V4.1-Flash`），只能证明家族/别名，不能单独证明快照；`released` 是渠道目录的映射，也不是最终证据。

## 1. Dubias 指纹实测（决定性证据）

- 网站 `https://lm.ikale.io/`；CLI 包 `lmfpd`（Node 22+ 或 Bun 1.4.4+）。文档：`/docs/cli/detect`；参考库与采样变更：`/docs/reference/data`。网页版和 CLI 共用同一参考库与评分器。
- 先读参考库变更记录，确认目标版本的参考样本是用什么条件采的，并照抄条件（协议、`reasoning_effort`、渠道）。条件不一致会降低命中率。
  - 例：`deepseek-v4.1-flash-1214` 的参考是 OpenRouter 流式 Chat Completions + `reasoning_effort=low` → 用 `-a cc -e low`；协议参数 `-a` 还支持 `responses`（默认）/ `message`。
- 命令模板（PowerShell；缓存放工作区，别污染用户目录）：

  ```powershell
  $env:npm_config_cache = Join-Path $PWD 'work\npm-cache'
  $env:npm_config_update_notifier = 'false'
  npx --yes lmfpd@latest -b http://127.0.0.1:3425/v1 -k local -m qwenwork/deepseek-flash `
    -a cc -e low --count 3 -p 3 -n 3 -r 1 --timeout 120 --no-update-check `
    --json --output outputs\fpd-qwenwork-deepseek-flash.json
  ```

- 本地 magpie 接受任意 key，用 `-k local` 即可；真实渠道用环境变量 `BASE_URL` / `API_KEY` / `MODEL` 传，绝不回显或落盘密钥。
- 模型 id 用第 0 步 route 里的 `asked`（本轮实际值），不要用 config 默认值。
- 轮次与耗时：
  - `--count 3` 才有一条校准置信度（3 个样本）；1–2 个样本只给排名。
  - 先 `-n 3`；出现不一致或想更稳再补 `-n 5`，用“最常见第一名”而不是单轮定论。
  - 模型即使 `-e low` 也可能想很多：单样本 20–115s 很常见，5 轮约 5–7 分钟。`--timeout 120` 是 SSE 首字节时限，不是总时长；别因跑得久就杀进程。
- 同族旧版常作为第二名出现（如 `deepseek-v4.1-flash-1017` / `1214` / 更早的 `deepseek-v4.1-flash`），看第一名分布。

## 2. 读 fpd 结果

- `rounds[].analysis`: `prediction`、`probability`、`probability_status`、`results[]`（按分数排序的候选）与 `diagnostics[]`；`samples[].state == "complete"` 且 `diagnostics[].accepted` 全为 true 才算有效。
- 用本 skill 的脚本汇总（支持多份报告 / batch 报告）：

  ```powershell
  uv run python <skill-dir>\scripts\summarize_fpd.py outputs\a.json outputs\b.json
  ```

  （沙箱里 `uv` 若报 `Could not acquire lock`，先设 `$env:UV_CACHE_DIR = Join-Path $PWD 'work\uv-cache'`。）

- 报告里看：每轮第一名、概率、top3、有效样本数、可见正文 TPS/延迟，以及“最常见第一名”聚合。
- 判读：
  - 3 样本/轮且 `probability_status=reference_calibrated` 时置信度可用；概率是**参考库闭集**内概率，不是身份证明。
  - 结论要写清：多少轮判目标版本、置信度范围、有没有反对轮。例：8 轮中 7 轮判 1214，6 轮 99.5–99.9%，1 轮 74%，唯一例外低置信度 1017 57.8% vs 1214 29.3%。不要只挑高置信轮。
  - 参考库没有真实模型时，别的模型也可能排第一；要和路由/元数据/官方公告交叉验证。

## 3. 实测 TPS 与延迟（两种口径都报）

- **正文流式 TPS**：fpd 报告 `samples[].throughput.tokensPerSecond`（首段正文之后的吐字速度，不含思考/首字等待）；`throughput.ttftMs` 是首段正文等待（很多模型主要是思考耗时）；`firstByteMs` 是 SSE 首字节。
- **含思考的总吞吐**（更接近用户说的 TPS 上限）：magpie `data\usage.jsonl` 里筛本轮指纹请求（`agent=node`）：

  ```powershell
  $d = "<magpie-data>"
  Get-Content "$d\usage.jsonl" | Where-Object { $_ -match '"agent":"node"' -and $_ -match '"req":"qwenwork/deepseek-flash"' } |
    ForEach-Object {
      $o=[double][regex]::Match($_,'"out":(\d+)').Groups[1].Value
      $r=[double][regex]::Match($_,'"reasoning":(\d+)').Groups[1].Value
      $ms=[double][regex]::Match($_,'"ms":(\d+)').Groups[1].Value
      [pscustomobject]@{ tps=[math]::Round($o/($ms/1000),1); reasoning_share=[math]::Round($r/$o,3) }
    }
  ```

  `out` 含 reasoning（`reasoning` 是其中子集），`out / (ms/1000)` 是总输出 TPS；顺带核对 `status=200` 与 `effort` 是否真等于请求值。
- 本次样例：总吞吐中位 173.4、均值 172.2、最大 201.9 tok/s（约 200 上限）；思考占输出 token 约 88%；正文流式中位 300.8 tok/s；首段正文中位等 24.2s → 慢在思考阶段。只报正文 TPS 会误以为有 300+ tok/s。

## 4. 交付与限制

- 结论顺序：先明确“是/不是/证据不足”，再列路由证据、渠道 `released`、指纹轮次统计、TPS 两个口径数字、报告 JSON 路径（放 `outputs/`，`work/` 放缓存/日志）。
- Dubias 是统计指纹闭集排名（约 80+ 身份），不是密码学证明；上游 `model` 字段常无日期（如 `DeepSeek-V4.1-Flash`）。强结论 = 多轮指纹一致 + `served` 家族一致 + 渠道 `released` / 官方更新说明吻合。
- 不要把“模型没在参考库”误判成“不是该模型”；必要时用同条件多测几轮，或把目标/备选家族加入参考库后重测。
