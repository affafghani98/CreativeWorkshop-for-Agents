# Provider process limits

By default, a provider call can run as long as it needs. For unattended runs, set `CW_PROVIDER_TIMEOUT` in the environment of the CLI or MCP server to a whole number of seconds.

```sh
CW_PROVIDER_TIMEOUT=120 bin/cw run image.adjust.invert examples/landscape.png
```

The limit applies separately to each provider call. A batch of ten files gets a fresh deadline for each call. Environment setup and downloads are outside the limit. On timeout the runtime stops the provider and its child processes and reports `runtime.timeout`. Set the variable to `0` or remove it to disable the limit.

## File access

On Linux 5.19 or newer, a tool can read only:

- the files of the current call, its output folder and its temporary folder
- its own environment (`.cw/envs/<tool>`), its provider folder and the Python installation behind it
- system libraries, system fonts and the few settings that programs need to start

This uses Landlock, a part of the Linux kernel. It needs no root and also covers programs that the tool starts. On macOS, Windows and older kernels, a tool can read every file of the account. Choose the behaviour with `CW_FILE_SANDBOX`:

| Value | Meaning |
|---|---|
| `auto` (default) | limit reading where possible |
| `require` | fail with `runtime.no-sandbox` where it is not possible |
| `off` | never limit reading |

```sh
CW_FILE_SANDBOX=require bin/cw run image.adjust.invert examples/landscape.png
```

The files of a call are copied to the tool's own folder in `.cw/work` and removed after the call, so a tool never changes the original or the stored file through them. If a call is cancelled, or its files cannot be removed, the tool is stopped. The next call starts it again with a new folder and cannot read the old one.

The limit covers the contents of files and lists of folders. A tool can still find out whether a path exists, and it can still write where the account can. A tool that needs another file has to take it as an input or list it in `runtime.files`. If a tool only works with `off`, look in `.cw/logs/<tool>.log` for the file it could not read.
