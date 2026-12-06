# ZimaOS client checks on a GX10

On 6 December 2026 we tested Odysseus in a browser and Hermes through Telegram. Both used ModelSaar 1.1.0 on the GX10. These are individual compatibility checks with synthetic data. The gateway stores routing metadata. The client UI provided the answers and tool events.

| Input and expected result | Odysseus | Hermes |
|---|---|---|
| Text, arithmetic, JSON and Python. Red 12, blue 17, green 5. | Returned 34, blue, and `max(d, key=d.get)`. | Same three correct answers. |
| Attached PNG. A purple circle on the left and an orange nearly square rectangle on the right. | Initial attempt received a filename and reported missing vision. After setting **Settings → AI Defaults → Vision → auto-vision**, a new blind PNG returned the correct blue triangle and red circle, in order. Default Chat Model stayed `auto`. | Called `vision_analyze`, reported unavailable auxiliary vision, then attempted image inspection with local tools. The first run produced no verified visual answer. Hermes subsequently reported saving auxiliary vision provider `main` and model `auto-vision`. We opened a fresh session and sent [a third blind image](fixtures/image-c.png). Its first request ended with HTTP 503 after three retries in the shared queue. |
| Attached WAV. “The lantern code is silver maple seven.” | After the GX10 update, the app showed the 2.38-second WAV as an upload but reported that its session could not read the bytes or transcribe the speech. | Inspected the audio file, identified 16 kHz mono speech, and reported no working local speech-to-text engine. |
| Attached silent MP4. Three 1.5-second scenes, red → blue → green. | Displayed the MP4 attachment and answered that the session could not inspect it. | Decoded the 36 frames with local FFmpeg and correctly reported all three colours in order. This exercises client-side video processing. |
| CSV. Line values 12, 14, 5. | Correct total 31 and highest item beech (14). | Found the correct three-row file, then discussed an unrelated table. The upload caption could not be verified. Outcome failed to establish a grounded answer. |
| Search, standards research, release news | Search and fetch tools ran. Correctly explained that 404 does not establish permanence and sourced Python 3.15.0 on 9 October 2026, 58 days before the run. The release page's visible heading is “Python 3.15.0”. A subsequent search during concurrent use hit the shared admission queue timeout. A separate news check correctly named the 30 November 2026 PSF security roadmap headline using a page already fetched in the conversation. | In a fresh session, web search ran and returned zero hits. Hermes fetched both specified primary sources directly. It correctly cited 21 October 2026 for Python 3.15.1 and RFC 9110 §15.5.5 for the meaning of 404. |

The news headline was checked against [Python.org’s Latest News](https://www.python.org/blogs/). The other source checks used [RFC 9110 §15.5.5](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.5.5), the [Python 3.15.0 release page](https://www.python.org/downloads/release/python-3150/) and the [Python 3.15.1 release page](https://www.python.org/downloads/release/python-3151/).

Repeat these checks with the original [speech](fixtures/speech.wav), [scene sequence](fixtures/scenes.mp4), [first image](fixtures/image-a.png), [second image](fixtures/image-b.png) and [CSV](fixtures/records.csv). The speech file contains 38,042 mono PCM samples at 16 kHz. A separate empty WAV attachment has been excluded from the speech test.

## What the production gateway received

| Control | Live observation |
|---|---|
| Direct inline PNG via `auto` | HTTP 200, Qwen3.8, `req_15edba2fe0a244a9`. Identified purple circle and orange square, in order. |
| Native MP4 on the Ollama-only installation | HTTP 422, `req_542ba77207f84c6f`. All chat deployments lacked native `video_in`. |
| Same MP4, opt-in frame sampling after enabling the production decoder | HTTP 200, Qwen3.8, `req_0b9e735a506f4d5c`. ModelSaar reported four frames. The answer was “Red, Blue, Green, Green.” The final two samples fell in the same scene. Audio is discarded in this mode. |
| Direct inline WAV before adding an audio chat model | HTTP 422, `req_c32a0176325a4107`. Audio-capable embeddings could not serve the chat request. |
| Same WAV after adding gemma4:e2b and refreshing discovery | HTTP 200, `req_df2f2ad3ddd04ff4`. `auto` selected gemma4:e2b and returned the exact sentence. |

The first post-change requests timed out waiting for the configured single pool slot (HTTP 503). Both succeeded when run sequentially after the slot became available. Discovery, model installation, and increased concurrency are distinct. General throughput was not measured.

## Development verification

A separate gateway running the candidate code used the same GX10 Ollama backend. We selected the
configured `auto-video-as-stills` alias, uploaded the synthetic MP4 as a normal `video_url` and
omitted the custom request extension. The gateway returned HTTP 200, reported Qwen3.8 and four
frames, and answered “red, blue, green, green.” This test exercised the alias without changing
the production gateway binary. The native-video capability probe was tested with simulated
backend responses. This session did not have a live vLLM video backend to run that probe against.

The local regression suite completed with 807 passes and 15 skips. The packaged wheel contained
the same probe clip and implementation used for the tests. The website build and consistency
checks covered 47 pages. After the live checks, the GX10 health endpoint reported `ok` on 1.1.0.

## Additional ZimaOS coverage

The installed Open WebUI can cross-check browser chat and native tool execution. The App Store also listed **n8n** for workflow tests (for example, validating JSON from an HTTP Request step) and **LibreChat** for another chat and attachment implementation. SearXNG supplies search results. It can be checked independently when an agent returns no hits. No additional application was installed during the catalogue review.

## Limits this run can and cannot resolve

* **Transport.** A chat app can upload a file to its own server yet pass only a filename to ModelSaar. For Odysseus photos an explicit Vision model resolved this. Hermes supports an auxiliary vision endpoint. Audio requires a client that submits the bytes, and native video requires a video-capable backend. On the production Ollama path, a client can instead opt into bounded still-frame sampling.
* **Fresh information.** Test the search tool, page retrieval and each cited claim independently. A successful model response or a search icon alone does not prove the source supports the answer.
* **Concurrency.** A single GPU pool slot can make one client wait behind the other's agent loop. The observed HTTP 503s were admission timeouts. A bigger queue changes waiting time; higher parallelism requires a separate capacity test.
* **Capacity and quality.** Context limits, model memory, cold-start latency, silent gaps between sampled frames and speech recognition errors depend on the runtime, hardware and workload. These controls do not measure or remove those limits. Code generation here was checked on a deterministic expression. Executing arbitrary generated code still requires isolation.
* **Remaining coverage.** These runs do not establish long-video understanding, speaker diarization, subtitle timestamps, image generation, multilingual speech, large document retrieval, simultaneous-user throughput, accessibility or equivalence across operating systems.
