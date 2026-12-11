# Your first session with Sam Ambient AI

Sam v0.3.0 is a Windows-first experimental prerelease. Start with a typed
conversation, then try the Living Surface, reviewed Memory or a small workspace.

## Install and start

You need Python 3.12 or later and installed Microsoft Edge or Google Chrome.
Download the wheel and `SHA256SUMS-0.3.0.txt` from the [v0.3.0 release](https://github.com/AlfonsoFR2020/sam-ambient/releases/tag/v0.3.0).
From the download folder, check that the SHA-256 printed below matches the wheel
entry in the checksum file. Stop if they differ.

```powershell
Get-FileHash .\sam_ambient-0.3.0-py3-none-any.whl -Algorithm SHA256
Get-Content .\SHA256SUMS-0.3.0.txt
```

Then install into a dedicated Python environment and launch with speech off.

```powershell
py -3.12 -m venv .sam-venv
& .\.sam-venv\Scripts\python.exe -m pip install .\sam_ambient-0.3.0-py3-none-any.whl
& .\.sam-venv\Scripts\sam-ambient.exe --no-voice --no-tts
```

Use the dedicated Sam window. An ordinary browser tab lacks the owner controls.
Quit from **Controls → System → Quit Sam** or press **Ctrl+Q**.
If you already use Sam, [prepare a verified Memory backup and rollback copy](https://github.com/AlfonsoFR2020/sam-ambient/blob/v0.3.0/docs/USER_GUIDE.md#prepare-for-the-memory-schema-3-upgrade)
before upgrading. Conversation and Memory files are local plaintext.

## Connect a model and have a conversation

1. In a separate local runtime such as LM Studio or Ollama, install a compatible
   **chat or instruct** model that fits your hardware. An embedding model serves
   a different purpose. A compact quantised model is a reasonable starting point.
2. Load or start serving the model according to your provider. In Sam open
   **Controls → System** and use **Rescan providers/models** if it is missing.
3. Use **Choose model**, pick the exact model and select **Load selected model**
   if shown. Wait for Sam to report the active model. Try a short typed request.

You can try different compatible community-customised, fine-tuned and specialist
models. Their speed, context size and capabilities vary. Sam neither downloads
models nor silently switches a local request to the cloud.

## Make the experience yours

- **Conversation.** In Controls, set the preferred reply language, name or style.
  Try a short question after switching to confirm the new preference is useful.
- **Appearance.** Try **Suspended films (experiment)** in **Living Surface
  preview**. Use **Reduced Motion** for a calmer view. Lifted films use WebGL2,
  and their mist requires effective High quality.
- **History and Memory.** Use **History** to revisit a saved conversation.
  In **Memory**, review the source of a claim before approving it, and correct or
  supersede it if it becomes outdated. Work with sample data at first.
- **Console.** Try listing a small sample workspace, searching for a phrase and
  reading a matching excerpt. Review the path and bounds before submitting a
  suggested inspection. Local model recommendations require separate opt-in;
  each proposed operation has its own submission.
- **Voice.** Once typed interaction works, configure the local microphone and
  speech components before enabling voice. Physical speech remains experimental.
  [Voice setup and limitations](https://github.com/AlfonsoFR2020/sam-ambient/blob/dev/docs/GETTING_STARTED.md).

## If something goes wrong

| Symptom | First check |
| --- | --- |
| Sam has no active model | Verify that your provider is serving the expected chat model. Rescan, select the exact model and wait for readiness. |
| A request disconnected | Check saved History and the current conversation before sending it again. |
| The orb is too busy or rendering is slow | Lower quality or enable Reduced Motion in Appearance. Diagnostics reports the effective renderer. |
| Voice is silent or unreliable | Start with `--no-voice --no-tts` and verify typed interaction. Check the installed speech components separately. |

[Troubleshooting](https://github.com/AlfonsoFR2020/sam-ambient/blob/v0.3.0/docs/TROUBLESHOOTING.md) ·
[Full user guide](https://github.com/AlfonsoFR2020/sam-ambient/blob/dev/docs/USER_GUIDE.md) ·
[Release notes](https://github.com/AlfonsoFR2020/sam-ambient/releases/tag/v0.3.0)
