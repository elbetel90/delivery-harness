Client-neutral example tests for an app built for any client.

The build copies these into the product checkout before implement: `counter/tests`
holds the plumbing every app needs (world results, the MCP transport, the store,
the process). `rules/tests` is filled by the specify stage with the client's own
rules. Halden keeps its own tests in the repository's `counter` and `returns`.
