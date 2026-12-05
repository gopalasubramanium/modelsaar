# ModelSaar product roadmap

Reviewed 6 December 2026. **Current release: [1.1.0](releases/v1.1.0.md).** The milestones below are proposed product work. Their order expresses priority. The thresholds are release targets, not benchmark results or promised delivery dates.

## What success looks like

A person connects their assistant once. When they ask for research, they can see which sources were read and which claims those sources support. When they ask for a code fix, the relevant evidence is a passing test. When they ask a question about a scanned form, it is the field and page where the answer came from. An operator can change models, hardware or serving software and find out which of those outcomes still hold.

Today the gateway filters deployments by capability and policy, measures task performance, preserves tool-call continuity and explains each choice in the [admin console](admin-console.md). For research it can rank using imported counts of search execution and citation support. Those counts describe **past trials**. A search can run today, the page reader can fail, and the answer can still sound certain. Closing that gap comes first.

## Now · Make a research answer checkable

**R1. Receipts for research.** Connect a client’s tool run to the answer that followed it. In Requests & Logs, distinguish a requested search, an executed search, a snippet, a retrieved page, a cited passage and a checked claim. Show the observation time for time-sensitive facts, opposing evidence and material claims that lack a source. A user should be able to open a citation and find the passage that supports the claim. Missing client telemetry stays “unknown.” Search success alone earns no citation credit.

**First usable slice.** A consent-based Hermes integration and a local report for one completed conversation, followed by an Open WebUI integration using the same receipt format. Default records hold counts and provenance. Text excerpts and private URLs require explicit local retention with expiry and deletion. Opening sources follows the client’s network policy. Retrieved text cannot grant tools new permissions.

**Proposed release test.** Freeze 100 English research questions across current events, technical documentation, conflicting sources and unanswerable cases. Hold out whole topics and time windows. Run identical tasks through auto, fixed-fast and fixed-strong with the same tools, deadlines and source snapshots. Have blinded reviewers adjudicate disagreements. Publish denominators for supported material claims, citation coverage, abstentions and false passes. Target at least 90% material-claim coverage and 95% support among cited claims on answerable cases. Every deliberately failed retrieval must be labelled accurately. Report completion too, so refusing every hard question cannot look like progress.

## Next · Compare choices before changing defaults

**R2. Replay a decision and test the alternative.** Today the console explains why a model won. Add a local comparison that separates an estimated score under another policy from a measured result on another model. Start with consented, redacted examples and inert tool-result recordings. Repeat them under matched warm/cold conditions and record whether the cheaper model found the source or passed the test. Never re-execute a client’s side effects during replay.

**Proposed gate.** On at least 200 paired tasks, publish the quality, p95 end-to-end time and resource use of auto and both fixed baselines, including ties and failures. Adopt a new default only if the lower bound of a paired 95% quality-difference interval stays above −2 percentage points versus fixed-strong and the candidate saves at least 15% on one declared cost metric. Otherwise keep the existing policy and publish the trade-off. R1 supplies the first task scorer.

**R3. Portable compatibility checks.** Ship a small, offline-capable test pack an operator can run after switching engines, drivers, models or quantization. It should answer practical questions: Will a 64K agent request fit? Will a streamed tool call survive a round trip? Will the same image reach the model? Key results by model digest, runtime version, template and served settings. Mark changed or unobserved combinations for a fresh check. Add a guided first run with one working app connection and a plain-language fix when a check fails.

**Proposed gate.** Publish a matrix for Linux, macOS and Windows distinguishing installation, routing and actual inference. Exercise Ollama, llama.cpp and vLLM on hardware each runtime supports, plus one separately implemented compatible server. Mark unavailable combinations explicitly. Require detection of all seeded identity/context changes. In a first-use trial, at least 8 of 10 new operators should complete a real request and find its explanation within ten minutes from an installed backend.

## Later · Plan a whole job across a mixed fleet

**R4. Give an agent session a budget.** Let a team specify privacy boundaries, maximum elapsed time, spend, and when to ask before escalating. A private laptop could extract a document locally, a permitted GPU could compare passages, and a small model could format the answer. Today’s cascades, worker placement and admission checks are building blocks. The new work is to reserve a budget across stages, explain each handoff and keep stateful tool turns on their owner. Degrade to a single-model route when another stage would exhaust the budget.

**Proposed gate.** Replay research, coding and document jobs across a CPU host and GPU host with a worker going offline mid-job. Require zero disallowed transfers and duplicate side effects, publish deadline misses and compare quality and wall time with the best eligible single-model route. Publish energy per successful task only on hosts with a measured energy counter. Label estimates and missing meters explicitly. R2 provides the comparison method and R3 identifies which stages can run where.

**R5. Learn which capability to measure next.** When two models tie on five prior trials, show how uncertain that tie is. Offer the smallest useful additional test within the operator’s budget. Start with opt-in synthetic tasks in a private evaluation queue. Later, let peers exchange signed summaries containing test-pack versions, sample sizes and confidence intervals. Validate imported evidence locally before it can affect a production policy. This extends the existing opt-in learning and rollback system.

**Proposed gate.** Against a uniform sampling baseline with equal evaluation time, reach the same held-out selection quality using at least 25% fewer trials on two independent installations. Test stale, tampered and poorly transferable summaries. Require no raw prompts, answers, private URLs or client identifiers in default exports. If the savings fail to reproduce, keep this an experiment.

## Long-range experiment · Move a workflow between providers

A developer should be able to hand a colleague a small, read-only description of what made a workflow succeed: the task, permitted tools, privacy boundary, time budget and acceptance checks. For a scanned invoice, the checks might require the correct total, currency and an exact page reference. The colleague should be able to run the same checks with different weights and a different engine and see where the result stops matching. The portable part is the expected outcome. Each machine chooses its own deployment.

**Experiment after R1–R3.** Publish synthetic examples for research, code and document extraction. Invite an independent operator to reproduce them on a backend excluded from development. Count completed tasks, silent regressions and failures correctly labelled “cannot verify.” Move this into the delivery queue only if seeded failures are detected, private inputs stay local and a second operator can reproduce the comparison from the public instructions. A signed result identifies its producer and inputs; independent replay is still required to establish accuracy.

## How priorities will change

Start with researchers and agent users for R1, then operators comparing deployments for R2 and developers onboarding a new runtime for R3. R4 and R5 depend on reproducible measurements from those earlier milestones. After the English research baseline, test intent detection and source support on bilingual prompts and non-Latin sources, with native-speaker adjudication. Coding and document extraction each need a separate outcome test before sharing a policy with research. A new connector moves up when a user can supply a failing workflow and a reproducible acceptance test. Use [GitHub issues](https://github.com/gopalasubramanium/modelsaar/issues) to describe the app, operating system, backend and expected outcome with a synthetic example. At each stable release, update the milestone status and link to its shipped contract, measurements and remaining limits.

The outcome metric across all five milestones is **verified task completions per unit of time or money under the caller’s policy**. Report each workload separately, alongside quality, abstentions, p95 latency, privacy violations and sample sizes. A fast uncited answer and an expensive answer to the wrong question both fail the research task.

## Research behind the priorities

| What already exists | What it changes for ModelSaar |
| --- | --- |
| [LiteLLM routing](https://docs.litellm.ai/docs/routing) offers load balancing and fallbacks. [OpenRouter provider selection](https://openrouter.ai/docs/guides/routing/provider-selection) exposes price, throughput and latency preferences. | Offer these controls as a baseline. Compare the cost of a *successful workflow*, including retries, retrieval and verification. |
| [OpenRouter Auto Exacto](https://openrouter.ai/docs/guides/routing/auto-exacto) optimizes provider choice for tool calls. [TensorZero](https://www.tensorzero.com/docs/gateway/guides/metrics-feedback) associates feedback with complete episodes and supports [adaptive experiments](https://www.tensorzero.com/docs/experimentation/run-adaptive-ab-tests). | A valid tool call is an intermediate event. Tie the final answer to source passages, and let operators reproduce the result on two local deployments without repeating external actions. |
| [RouteLLM](https://arxiv.org/abs/2406.18665) learns strong/weak selection from preference data. [RouterBench](https://arxiv.org/abs/2403.12031) compares policies on recorded model outcomes. [FrugalGPT](https://arxiv.org/abs/2305.05176) studies cost and quality in cascades. | Evaluate against fixed choices on held-out tasks. Measure where learned preferences transfer to the user's hardware, tools and workload before adopting them. |
| [vLLM Semantic Router](https://github.com/vllm-project/semantic-router) makes routing decisions programmable from request signals. [NVIDIA Dynamo](https://github.com/ai-dynamo/dynamo) coordinates distributed inference and cache-aware placement. | Use engine-specific signals when available. Keep the public workflow contract portable and measure what happens when a backend exposes fewer signals. |
| [ALCE](https://arxiv.org/abs/2305.14627) evaluates correctness and citation quality separately. A fluent answer can still lack evidence. | Score support and coverage at the claim level. Show a broken retrieval path and uncertainty in the same console where the operator sees routing cost. |
| [MLPerf Inference](https://mlcommons.org/benchmarks/inference-datacenter/) specifies system-level power measurement alongside performance. | Name the meter, hardware and time window. Keep wall power and device-only measurements in separate comparisons. |

This is a design hypothesis about combining these capabilities on an operator’s own machines. Comparative performance will be decided by the published trials. For shipped work, see the [acceptance and hardware matrix](roadmap-matrix.md), [0.3 implementation record](roadmap-expanded.md), [platform support](platforms.md) and [measured routing results](https://modelsaar.com/benchmarks/).
