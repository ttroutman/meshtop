# Contributing to MeshTop

Start with the operator's question. What did you need to know, which screen did you use, and what would have helped you decide what to do next?

## Try a change offline

Use Python 3.11 or newer with curses and SQLite on Linux or macOS. From the repository root, run the demo in a terminal.

```sh
./bin/meshtop --demo
./bin/meshtop --demo --view senders
./bin/meshtop --demo --view reach
```

The demo uses synthetic traffic. No repeater, credentials or station configuration are needed. Press `?` for shortcuts, `h` for the operator guide and `q` to quit.

## Check your work

```sh
make test
make smoke
```

The unit tests use fixtures. The smoke tests build a standalone archive, exercise each view and drive the keyboard in a pseudo-terminal. For display changes, also try a narrow 66×15 terminal and a typical 80×24 SSH session.

- Keep monitoring read-only. Avoid opening the radio port, transmitting packets or changing station settings.
- Use invented names, messages and IDs in fixtures. Include cases where a source is missing, stale or ambiguous.
- Keep unknown values distinct from zero. Explain what an operator can infer from a new metric.
- Update the [operator guide](src/meshtop/GUIDE.md) when controls or readings change.

## Open a pull request

Describe the operator task, the change and how you tested it. A demo screenshot can help with layout changes. Mention any hardware-specific behavior you could not verify.

Keep live archives, configuration, access tokens and identifying details out of issues, screenshots and commits. Follow the [security reporting instructions](SECURITY.md) if the issue could expose private information or affect a running station.
