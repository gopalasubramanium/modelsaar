# Output-budget sensitivity on the GX10

The fixed scorer passed 2/19 cases at 400 output tokens and 16/19 at 1,600. Across paired cases, 14 changed from fail to pass and 0 from pass to fail.

| Output token cap | Scorer passes | Length terminations | Empty answers |
|---:|---:|---:|---:|
| 400 | 2/19 | 17/19 | 17/19 |
| 1,600 | 16/19 | 4/19 | 3/19 |

The [October analysis](../2026-10-15-gx10-stage-b-pass1/reasoning-budget-analysis.json) identified 19 model/task pairs whose failed answers could have exhausted their output budget. Before running any requests we selected every one of those pairs, fixed two caps (400 and 1,600), kept temperature at zero and alternated which cap ran first between consecutive pairs sorted by model and task. Each model received the same public task once per cap. ModelSaar's existing evaluation request builder and scorer were imported from candidate `8ae087660a88`. Requests went directly to the Ollama OpenAI-compatible endpoint on the GX10. The test used Ollama 0.40.21 and the scorer version `2026.10.12-3`. Code answers were evaluated through the existing docker isolation backend.

The [38 records](results.json) include both model digests, the dataset hash, finish reason, completion-token usage, visible-answer length, elapsed time and score. The sample deliberately selects earlier failures. This follow-up measures sensitivity on these two models and this runtime. Its counts do not estimate population accuracy, identify the cause of an individual October failure, or change the original routing-quality results.
