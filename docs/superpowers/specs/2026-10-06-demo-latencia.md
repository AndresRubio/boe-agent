# The demo's latency: what was measured, what was researched, what to do. 2026-10-06

**Date:** 2026-10-06. **Machine:** Apple M1 Pro (8 performance + 2 efficiency cores, 14-core integrated GPU through Metal,
16 GB unified memory). **Ollama:** 0.35.1, which serves every GGUF model through the `llama-server` bundled in Ollama.app
(build `0.5.0-dev`, commit `6f767fe96`, llama.cpp tag `b11232`). **Prompt:** the frozen one, huella `3ef39f777eb8`, 4,524 tokens
for gemma4 and 4,558 for qwen, `num_ctx` 8192, `temperature` 0, `think` false, `keep_alive` -1, structured output.
**Measured on the M1 Pro; the cloud numbers are estimates unless marked [M]** (measured by a third party, cited) **or [E]**
(an estimate, with its arithmetic in the source). Part of the Mac measurements was taken by the controller with
`medir.py`, part by Fable (the research agent) in its own scratch directory. *(2026-10-07: the raw
outputs are kept, at the owner's request, in the folder `2026-10-06-demo-latencia/` beside this file: every
`evaluar_preguntas` run (`eval-*.txt`: gemma4 dev 1–4 and held-out, qwen 7b and 3b dev and held-out, the
baked gemma4 dev run), the controller's `medir.py` and its GPU/CPU runs, and Fable's experiment outputs
(`e2-*`, `e3-reload`, `e4510-*`, `e6-*`, `e9-*-t2/t4/t8`, `e12-*`). The model chosen from them is DW-20.)* Design decisions that follow from this are DW-19 and A17
(`2026-10-01-demo-web-design.md` §5.4); this file is the evidence, the design does not repeat it.

Short names in the URLs below: O = `https://github.com/ollama/ollama/blob/v0.35.1/`,
L = `https://github.com/ggml-org/llama.cpp/blob/b11232/`.

## 0. What the measurements say

- **(a) The prefill is already cached in memory while the model stays loaded.** A warm request logs `cached n_tokens = 4542`
  and evaluates only the 33 new tokens; `prompt_eval_count` still reports the whole 4,5xx, but the prefill time drops from
  15-45 s to about 0.2 s. **A Modelfile does not persist it:** it stores text and defaults (`image.template`, `image.system`,
  `image.params`, `image.messages`), never a KV state (O `create/manifest.go` L175-262; reference
  <https://docs.ollama.com/modelfile>). Ollama's gemma4 runs with one slot (`-np 1`) and `cache_prompt` hard-coded
  (O `llm/llama_server.go` L1652-1655).
- **(b) Only llama.cpp's slot save/restore persists it across restarts.** It works for qwen and not for Ollama's gemma4 file
  (E7, section 5). Ollama never passes `--slot-save-path` and has no environment variable for it; the open requests are
  <https://github.com/ollama/ollama/pull/17953> (`OLLAMA_PREFILL_CACHE=1`) and
  <https://github.com/ollama/ollama/issues/17247>.
- **(c) Warm latency is generation:** 35-92 output tokens at about 31 tok/s on the GPU and 20 on the CPU for gemma4.
- **(d) On a 2-vCPU CPU, the cold first answer is at or over the 120 s budget.** With `num_thread 2` on this Mac's performance
  cores: qwen 7b 213.2 s, gemma4 143.1 s, both over; qwen 3b 103.0 s, under by 17 s, with no room for a retry. A cloud vCPU is
  estimated at a third to a half of an M1 performance core's per-core throughput [E], and the estimate for `m7i-flex.large`, the one free-plan type with RAM for a 7B,
  is 179 s for a 3B and about 506 s for a 7B [E] (section 7).
- **Memory.** gemma4 is not 3.2 GB: `/api/ps` reports 3.24 GB, all of it VRAM, on the GPU, but 9.58 GB when it runs on the CPU.
  The CPU buffers explain the real footprint of about 9.6 GB: 527 MiB + 2,827 MiB repacked Q4_K + 5,376 MiB mapped
  `per_layer_token_embd.weight`. The GPU figure leaves out what stays in CPU memory.

## 1. The prompt

Huella `3ef39f777eb8`: 16,567 characters, 3.66 characters per token.

| part | chars | about tokens | share |
|---|---|---|---|
| preamble | 235 | 64 | 1% |
| 15 rules | 3,133 | 856 | 19% |
| schema, 32 relations | 10,498 | 2,868 | 63% |
| few-shot, 9 examples = 18 messages | 2,667 | 729 | 16% |
| chatml framing + question | n/a | about 40 | 1% |

The eight taxonomies are about 700 tokens in all (about 90 each).

## 2. Measurements, `medir.py` (frozen prompt, structured output, model unloaded first)

### gemma4:latest, GPU

| request | wall s | load s | prefill tokens | prefill s | prefill speed | generated tokens | gen s | gen speed |
|---|---|---|---|---|---|---|---|---|
| 1 (cold) | 22.9 | 6.4 | 4524 | 15.2 | 297 tok/s | 35 | 1.1 | 31.7 tok/s |
| 2 | 3.1 | 0 | 4526 | 0.23 | (cached) | 86 | 2.75 | 31.2 |
| 3 | 3.2 | 0 | 4532 | 0.22 | (cached) | 92 | 2.97 | 31.0 |
| 4 | 1.9 | 0 | 4524 | 0.20 | (cached) | 50 | 1.6 | 31.2 |

### gemma4:latest, CPU only (`num_gpu: 0` per request)

| request | wall s | load s | prefill tokens | prefill s | prefill speed | generated tokens | gen s | gen speed |
|---|---|---|---|---|---|---|---|---|
| 1 (cold) | 58.6 | 11.5 | 4524 | 45.2 | 100 tok/s | 35 | 1.8 | 19.6 tok/s |
| 2 | 3.7 | 0 | 4526 | 0.24 | (cached) | 78 | 3.5 | 22.5 |
| 3 | 4.8 | 0 | 4532 | 0.32 | (cached) | 92 | 4.4 | 20.8 |

### The three models, same script

| model / mode | cold wall s | load s | cold prefill s (tok/s) | warm wall s | gen tok/s | memory (`/api/ps`) |
|---|---|---|---|---|---|---|
| qwen 7b GPU | 27.3 | 4.0 | 21.8 (209) | 2.9-4.2 | 23 | 4.98 GB |
| qwen 7b CPU | 67.3 | 7.9 | 57.1 (80) | 5.5-6.3 | 14-16 | 5.46 GB |
| qwen 3b GPU | 12.3 | 1.6 | 9.9 (462) | 1.9-2.2 | 47 | 2.39 GB |
| qwen 3b CPU | 31.3 | 3.1 | 26.9 (169) | 2.4-3.2 | 31-34 | 2.67 GB |
| gemma4 GPU | 22.9 | 6.4 | 15.2 (297) | 1.9-3.2 | 31 | 3.24 GB VRAM (about 9.6 GB real) |
| gemma4 CPU | 58.6 | 11.5 | 45.2 (100) | 3.7-4.8 | 20-22 | 9.58 GB |

Warm prefill is 0.1-0.6 s for every model: the prefix cache works for all three. It is lost on any reload of the model: a
restart, an eviction, a change of `num_ctx`, `num_batch`, `num_gpu`, `main_gpu`, `use_mmap` or `num_thread`, adapters, or another
model taking its place (`needsReload`, O `server/sched.go` L1390-1440). Sampling options (`temperature`, `stop`, `num_predict`,
`format`, `think`) never reload. `OLLAMA_NUM_PARALLEL` defaults to 1 (O `envconfig/config.go` L276-277), so a second slot would start cold.

### E9: CPU only, by thread count (`num_gpu 0`, `num_thread` T, `num_predict 512`; controller rerun)

Two other sessions' models stayed loaded during the later cells, so the cells measured late (7b at 8 threads, gemma4) ran under
memory pressure; treat them as upper bounds.

| model | threads | cold first answer s (prefill s) | warm answer s | gen tok/s |
|---|---|---|---|---|
| qwen 3b | 2 | 103.0 (96.3) | 5.3-6.6 | 15.5-16.1 |
| qwen 3b | 4 | 56.3 (50.9) | 3.2-3.8 | 25.8-27.2 |
| qwen 3b | 8 | 41.7 (30.3) | 2.7-3.4 | 28.9-30.1 |
| qwen 7b | 2 | 213.2 (198.3) | 11.5-15.1 | 6.3-6.9 |
| qwen 7b | 4 | 114.2 (103.0) | 6.1-9.7 | 9.7-12.7 |
| qwen 7b | 8 | 72.6 (61.8) | 8.0-8.7 | 8.9-13.8 |
| gemma4 | 2 | 143.1 (128.8) | 9.5-9.7 | 10.6-13.2 |
| gemma4 | 4 | 78.0 (68.1) | 4.8-6.0 | 16.8-21.1 |
| gemma4 | 8 | 51.9 (42.0) | 3.6-4.7 | 21.3-25.6 |

### E6: the retry

A retry evaluates about 35 new tokens; the prefix, the question and the first answer stay cached (the slot holds prompt plus
generated tokens). It costs about one more generation, plus the Postgres round trip: 2.2-4.6 s for gemma4 and 2.6-4.9 s for qwen 3b
on the CPU, 4.7-7.5 s for qwen 7b (one 23.9 s outlier at 4 tok/s). No gemma4 sliding-window penalty was seen, though Fable had
inferred up to 512 re-evaluated tokens from its checkpoint logic.

### E7: slot save and restore (bundled `llama-server`, port 8081, controller)

- **qwen 3b, CPU:** cold prefill of 4,558 tokens 28.9 s. The slot saves as a 168 MB file in 51 ms. After a process restart it
  restores in 19 ms (18.5 ms), and the first request then evaluates 1 token (`prompt_n` 1, `cache_n` 4557): about 1 s
  against 29 s.
- **gemma4, GPU:** the save is 98 MB and the restore succeeds (4,710 tokens), but the next request re-evaluates all 4,710 (17 s).
  Ollama's gemma4 file loads only with `--mmproj` (multimodal), and llama-server disables cache reuse for multimodal models
  (L `tools/server/server-context.cpp` L1185-1206).
- The restore validates layer count, cells and K/V types, not the weights: key a file by model digest and KV type (L
  `src/llama-context.cpp` L3342-3360; `tools/server/server-context.cpp` L2601-2660).

## 3. The other experiments (Fable, phase 2; gemma4 GPU unless stated)

- **E2, the Modelfile.** `boe-demo-gemma4:3ef39f777eb8` (9.6 GB listed, shares the gemma4 blob),
  `boe-demo-qwen25coder3b:3ef39f777eb8` (1.9 GB), `boe-demo-qwen25coder7b:3ef39f777eb8` (4.7 GB); each adds 17 KB of layers
  (`system` 13,866 characters, 18 `messages`, `num_ctx 8192`, `temperature 0`). On 20 development questions the baked path
  gives the same SQL and the same explanation as the current one: **20/20 byte-equal** for gemma4 and qwen 3b. Cold wall
  23.5 s to 22.6 s (gemma4), 12.7 s to 12.4 s (qwen 3b); warm median 3.16 s to 2.91 s and 1.86 s to 1.68 s; prompt tokens equal
  (4,532 and 4,567). The baked call after the base call on the same question evaluated 1 token: there is no warm gain beyond the
  question's about 25 tokens (0.1-0.2 s), and none cold.
- **E3, reload triggers.** On the base model, a request that forgets `num_ctx` reloads at Ollama's default here, 16384
  (load 4.2 s, prefill 15.0 s), and going back reloads again. A baked model with no options reuses the
  runner (load 0.0 s). A baked model whose client sends `num_ctx 4096` reloads (3.7 s, 13.1 s) and **truncates
  the prompt to 3,997 tokens, giving different SQL**: the Modelfile removes the forgotten-option reload and cannot stop an
  explicit override.
- **E4, grammar.** `format` costs nothing: 31.6-32.1 against 31.0-32.1 tok/s, same token counts (35/86/92/50/55). Ollama forwards the
  schema as `json_schema` to llama.cpp, which samples first and masks only on rejection (L `common/sampling.cpp` L634-676).
- **E5, shorter output.** Without `explicacion`: 18 against 35 tokens (cold q1), 62 against 86, 62 against 92, 26 against 50, 35
  against 55; warm wall 2.24 against 3.02 s, 2.19 against 3.22, 1.01 against 1.83, 1.32 against 1.98, that is **-26% to -45%**;
  gen tok/s unchanged (31-33). The prompt shrinks 206 tokens. `num_predict 400` changes nothing (35/86/92 tokens).
- **E10, prefill size (cold only; warm stays 0.19-0.22 s).** Base 4,524 tokens, 15.06 s. Without the eight taxonomies 3,895 (-14%),
  12.77 s (-15%), same SQL except q2's count column. Minimal schema (11 relations) 2,747 (-39%), 8.67 s (-42%), but 2 of 5
  questions went wrong. Linear in tokens; only the cold number moves.
- **`num_predict`.** The longest legitimate outputs on the 20 development questions: gemma4 175 tokens (p10), 156 (p20), 138 (p29),
  median 89; qwen 3b 108 (p29, p10), 100 (p20), median 76. qwen 3b's p11 without a cap generated **28,212 tokens in 10 min 45 s**
  (43.8 tok/s; `--context-shift` keeps going) until the client gave up. 512 is about 3 times the longest real answer, a ceiling of
  about 16 s on the GPU and 26 s on the M1 CPU. This is A17.
- **E12, accuracy without `explicacion`** (huella `1ea44e49a69e`, development slice only, since the held-out slice is spent;
  prompt 4,279 tokens for gemma4, 4,291 for qwen 3b):

  | model | frozen prompt, 1st / retry | without `explicacion`, 1st / retry | median / max s |
  |---|---|---|---|
  | gemma4 | 13/20, 14/20 | 12/20, 15/20 | 3.6 / 6.8 (frozen 4.0 / 12.9) |
  | qwen 3b | 6/20, 6/20 | 8/20, 8/20 | 2.3 / 120.0 (p11 runaway again) |

  No measurable loss, with E5's gain. The misses are the same families as before. A `sql: null` answer would lose its explanation,
  so the page would need a fixed sentence. It changes the huella, so it is not adopted without the owner.
- **E8 (n-gram self-speculation), not run.**

## 4. Levers that were read, not run

- **Speculative decoding.** Ollama's `DRAFT` directive maps only to `--spec-type draft-dflash|draft-mtp` (O `llm/llama_server.go`
  L801-834), and qwen2.5-coder has no MTP head, so a 0.5b draft cannot serve the 7b through Ollama. Standalone `llama-server` has
  `--spec-draft-model` and the n-gram types; 0.5b is a valid draft for the 7b (<https://github.com/ggml-org/llama.cpp/pull/10455>).
  Expected 1.2-1.7x with a draft and 0-30% with n-gram, unmeasured; on a CPU a verified batch is not free
  (<https://github.com/ggml-org/llama.cpp/pull/9921>).
- **Quantization.** The CPU backend repacks Q4_0 and Q4_K at load, not IQ4_XS. Q4_0 repack on Graviton3, 4 threads: pp 38 to 111,
  tg 17 to 39 tok/s (PR 9921); Q4_K repack on AVX2, 7B: pp +54%, tg -1.7% (<https://github.com/ggml-org/llama.cpp/pull/12332>).
- **Threads.** On Linux llama.cpp defaults to physical cores and ignores cgroup quotas (inferred), and Ollama passes `-t` only if
  `num_thread` is set (O `llm/llama_server.go` L415-419): on a container set it to the allotted physical cores.
- **Flash attention** saves memory, not time, and on Graviton costs about 2x on prefill (Qwen2.5-1.5B Q4_0, c8g.4xlarge: 854 against
  430 tok/s, <https://github.com/ggml-org/llama.cpp/issues/27086>), so test `OLLAMA_FLASH_ATTENTION=0` there.
- **Schema trimming** is an accuracy experiment for the 3b (<https://sol.sbc.org.br/index.php/bracis/article/view/40907>) and a
  cold-latency lever for the rest; per-question retrieval of relations would break the fixed prefix.
- **vLLM, SGLang, LMCache** keep prefixes in process only, or need an NVIDIA GPU; not a fit for a one-user CPU box.

## 5. Ranking of the levers

**Mac demo (GPU, 1.9-3.2 s warm).**
1. Drop or shorten `explicacion`: -26% to -45% warm, measured; no loss on dev (E12). A prompt change, so the owner's.
2. `num_predict 512`: no latency change; the only stop short of the 120 s budget for a runaway (done, A17).
3. The Modelfile: 0 s warm gain; removes the forgotten-`num_ctx` reload (20 s each way) and versions the prompt by name (done, DW-19).
4. A smaller model if it passes held-out: qwen 3b generates at about 47 tok/s on the GPU. On the frozen prompt it scored 6/20 on dev and 4/10 held-out, so this is
   conditional.
5. Grammar: no cost, keep `format`. Slot restore: 15 s to under 1 s, only at a restart; rare benefit on the Mac.

**CPU cloud box.**
1. **Bedrock instead of a CPU instance**, if accuracy holds: no cold prefill, per question of 4,500 in and 100 out (eu-west-1,
   <https://aws.amazon.com/bedrock/pricing/>): Nova Micro $0.0002, Nova Lite $0.00034, Gemma 3 12B $0.00053, Qwen3 Coder 30B-A3B
   $0.00088, Llama 3.1 8B $0.001, Claude Haiku 4.5 $0.0055. 1,000 questions a month cost $0.20-1 for the small open models, less than
   an hour of `c8g.2xlarge` ($0.34). Needs DW-7's second `Traductor` and a re-score on that model. Claude needs at least 4,096
   tokens per cache checkpoint, which the 4,524-token prefix barely meets
   (<https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html>).
2. **Model size.** 3b against 7b is about 2x on prefill and generation (measured here); decisive if self-hosting, gated by held-out
   accuracy.
3. **Instance and build.** `c8g.2xlarge` (8 physical cores, Paid plan, $0.341/h) with Q4_0 and flash attention off: 3B 23 s cold
   and 1.3 s generation [E].
4. **Restore the slot at boot** (cold minutes become seconds; needs `llama-server` directly, which works for qwen and not for
   Ollama's gemma4 file), or, if Ollama stays, run the warm-up before the first visitor with `keep_alive -1`.
5. **Shorter output**: -2 to -8 s per answer at 5-15 tok/s.
Speculative decoding and prefill trimming rank below: the first is uncertain on a CPU, the second only moves the cold number.

## 6. Recommendations

- **Mac.** Keep Ollama, the baked model and `keep_alive -1`, and the warm-up at start (all done). Decide on `explicacion`. Slot
  restore is not worth a second runtime here.
- **Cloud.** Two paths, the owner's call for the AWS session: Bedrock through DW-7's second `Traductor`; or self-hosted
  `llama-server` with slot restore for qwen, on a 4 to 8 vCPU Graviton (Paid plan) with `num_thread` set to the physical cores,
  the 3b unless held-out accuracy needs the 7b. gemma4 (9.6 GB) fits no free-plan instance and its file defeats slot restore.

## 7. The cloud target: sources and estimates

- **Free plan** (accounts since 2025-07-15): $100 credit at sign-up plus up to $100 for five activities, one of which is a Bedrock
  prompt; it ends after 6 months or when the credits run out
  (<https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html>). Free-eligible EC2 types: `t3/t4g.micro|small`,
  `c7i-flex.large`, `m7i-flex.large` (<https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-free-tier-usage.html>); a hands-on report
  found xlarge and larger cannot be launched on the Free plan (secondary source:
  <https://dev.classmethod.jp/en/articles/try-new-aws-free-tier-2025/>). So **4 or more vCPU means the Paid plan**, where the
  same credits apply first. The only free-eligible box with RAM for a 7B is `m7i-flex.large` (2 vCPU, 8 GiB).
- **Prices**, on-demand Linux, eu-west-1, $/h (<https://aws.amazon.com/ec2/pricing/on-demand/>): `m7i-flex.large` 0.107;
  `c7g.xlarge/2xlarge` 0.155/0.310; `c8g.xlarge/2xlarge` 0.171/0.341; `c7i.xlarge/2xlarge` 0.192/0.383; `c7a.xlarge/2xlarge`
  0.220/0.441; `t4g.xlarge` 0.147. Graviton and c7a vCPUs are physical cores; c7i vCPUs are hyperthreads.
- **Measured elsewhere [M]** (Spare Cores, llama.cpp of 2025-02, 7B Q4_K_M, 512-token prompt,
  <https://keeper.sparecores.net/server/aws/c8g.2xlarge/benchmarks>): 7B generation c7g.xlarge/2xlarge 6.0/10.7 tok/s,
  c8g.xlarge/2xlarge 6.5/11.4, c7i.xlarge/2xlarge 3.5/6.3, m7i-flex.large 2.1; the build predates the Arm i8mm and Q4_K repack
  kernels, so Graviton rows understate. Graviton4, Q4_0 repacked, c8g.4xlarge, 4/8/16 threads: prompt 95/177/316 tok/s, generation
  24/41/62 (<https://learn.arm.com/learning-paths/servers-and-cloud-computing/arcee-foundation-model-on-aws/07_evaluating_the_quantized_models/>).
- **Estimates [E]** for 4,500 prompt and 80 output tokens, Q4_0, scaled from that anchor by parameter count (cold / per answer):
  `c8g.xlarge` (4 vCPU) 3B 43 s / 2.2 s, 7B 106 s / 5.4 s; `c8g.2xlarge` (8) 3B 23 / 1.3 s, 7B 57 / 3.2 s; `c7g.xlarge` 3B 60 /
  2.6 s, 7B 148 / 6.4 s; `c7i.xlarge` Q4_K_M 3B 83 / 10 s, 7B 302 / 27 s; `m7i-flex.large` 3B 179 / 17 s, 7B about 506 / 44 s.
  A second estimate, from this Mac's CPU rows at a third to a half of the M1's per-core throughput, for 4-vCPU Graviton: 7b cold
  110-180 s and 11-20 s per answer; 3b cold 55-80 s and 5-8 s. Compare the measured 4-thread rows in E9: 3b 56.3 s, 7b 114.2 s cold.
- Ollama's Linux arm64 build already carries the SVE/i8mm variants and the `sapphirerapids` AMX variant
  (<https://github.com/ollama/ollama/blob/main/llama/server/CMakePresets.json>); it publishes `qwen2.5-coder:3b-instruct-q4_0`
  (1.8 GB) and `7b-instruct-q4_0` (4.4 GB) (<https://ollama.com/library/qwen2.5-coder/tags>).

## 8. Unresolved

- Whether the runtime may be `llama-server` directly (a second `Traductor`, slot restore, n-gram speculation) or must stay Ollama,
  and whether to wait for Ollama's PR 17953: the owner's, for the AWS session.
- Whether AWS credits are spendable on `c7g/c8g.xlarge`, or the demo is bound to `m7i-flex.large` (2 vCPU, 8 GiB), which limits it to
  the 3b model or to Bedrock.
- E8 (n-gram speculation) was not run. A count of 16 occurrences of "xgrammar" in the bundled `llama-server` binary, against the
  source reading that xgrammar is built only for Ollama's MLX runner, is unexplained and harmless.
