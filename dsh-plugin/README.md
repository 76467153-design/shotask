# ShotAsk screenshot switch (DeepSeek Harness bundle)

This local DSH bundle adds a **截图问问** switch to the conversation composer tool row.

- **On** → starts the local Windows helper at `../shotask.py` (screenshot → text extraction / image summary / send to current chat popup).
- **Off** → stops that helper process.
- Closing the plugin or DSH also stops the helper.

The switch itself does not enable Windows autostart. Nothing runs until you turn it on in DSH.

## Requirements

- The parent `shotask` project is set up with `.venv` and a valid `config.json`.
- The bundle is installed as a local DSH plugin (Plugins → add local directory, or `plugin_manager` `install_bundle`).
- Windows only.

## How it works

The Host half registers local same-origin endpoints under `/shotask-api`:

- `GET` → `{ ok, running }`
- `POST {"action":"on"|"off"}` → starts/stops the helper and returns `{ ok, running, error? }`
- `POST {"sessionId":"..."} /context` → remembers the session whose composer is current
- `POST {"dataUrl":"data:image/png;base64,..."} /pending` → queues a screenshot for the current conversation
- `GET /pending?sessionId=...` → returns that screenshot to the current composer
- `POST {"id":"..."} /pending/ack` → acknowledges it after adding it to the draft

On the Client, **3 发送到当前对话** adds the pending screenshot through the conversation composer's draft-attachment API (`createDrafts` + `input.addAttachments`) and focuses the input. It does not send the message for you.

The Client half registers a switch in the `conversation.input.left` slot and talks only to that endpoint.
