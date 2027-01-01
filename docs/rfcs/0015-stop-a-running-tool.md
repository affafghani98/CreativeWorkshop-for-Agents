# RFC 0015: Stop a running tool when its run is cancelled

- **Status:** proposed
- **Affects:** `runtime@1`

## Problem

A program that uses the engine cannot stop a tool that is at work. Only Ctrl+C in `cw` and `CW_PROVIDER_TIMEOUT` can.

An MCP client can cancel a run, and the official TypeScript client does so by itself after 60 seconds. `cw-mcp` has no way to pass that on. The tool works to the end, its result is still written to `cw-out`, and the server answers nothing else until then ([#808](https://github.com/imagine-art/CreativeWorkshop-for-Agents/issues/808)).

## Proposal

`runtime@1` gets one optional attribute:

| Attribute | Meaning |
|---|---|
| `cancel` | `None` (default), or an event with `is_set()`, such as `threading.Event`. The interface sets a new one for each run. |

When the event is set:

1. The running call stops the tool and every program it started, in the same way as `CW_PROVIDER_TIMEOUT`.
2. The call fails with the error code `runtime.cancelled`.
3. Nothing from that call is stored or cached, and its working folder is removed.
4. No fallback tool and no later step of the run starts work.

A session follows the event that was set when it was opened. Sessions end with their run, so a cancel never reaches another run.

If the event is set just after the tool has answered, the call still fails with `runtime.cancelled`. A chain or a batch then stops there too. Results of earlier steps stay in the cache.

What an interface does with this is its own choice. `cw-mcp` would set the event on `notifications/cancelled`, remove files that the run had already written to `cw-out`, and send no reply, as MCP asks.

## Compatibility

- Nobody breaks, and `@2` is not needed. With `cancel` left at `None`, everything works as today.
- Another runtime may ignore the attribute. A cancelled run then works to the end, as it does today.
- The provider protocol does not change, and no tool has to do anything.
- A first-time download of a tool is not stopped. The run ends after it.
- [RFC 0011](https://github.com/imagine-art/CreativeWorkshop-for-Agents/pull/1309) says what happens to the input files of a cancelled call. The two can be accepted separately.

## Alternatives

- **A cancel message in the provider protocol.** A tool could then stop gently, but every adapter would have to listen while it works, and many call a program that cannot.
- **`session.cancel()`.** The interface does not know the sessions. The executor opens them, and a run can use several.
- **A cancel argument for `pipeline.run`, `executor.execute` and `session.call`.** More explicit, but it changes three contracts instead of one.
- **Only a time limit.** `CW_PROVIDER_TIMEOUT` already exists, but it also stops long jobs that somebody is waiting for.

## Acceptance checks

- After a cancel, the tool and a program it started are gone, and the call fails with `runtime.cancelled`.
- `cw-out` and `.cw/work` hold no file from the cancelled run.
- After a cancel, no fallback tool and no later step does any work.
- A cancel that arrives after the run has ended changes nothing, and the next run works normally.
- Without an event, the existing tests pass unchanged.
