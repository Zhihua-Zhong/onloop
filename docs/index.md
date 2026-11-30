# onloop documentation

- [README](../README.md): what onloop is, why the human is on the loop, and a five-minute quickstart
- [Concepts](concepts.md): policy, reserved classes, classification, the gate, the audit, agent identity, the
  ledger and the watchdog
- [Architecture](architecture.md): the package's layers, the supported surface, the extension points and where state lives
- [Releasing](release.md): how a release is built and attested by CI from its tag, published by a person, and
  verified with `gh attestation verify`
- [The guided run](guided-run.md): a first run on the demo project, start to finish, in plain steps
- [Configuration reference](configuration.md): every field of `onloop.yaml` and `ledger.yaml` (the people's work queue), and every command
- [Slots, pre-flight and the KPIs](automation.md): events, slot, preflight, kpi, and the `slots:` and
  `automation:` policy blocks
- [Security model](security-model.md): what is trusted, what is bound to the head, and what is not protected
- [FAQ](faq.md)
- [The map](map.md): where the work is stuck and whether it is you, at zoom 0, 1 and 2, with its colours, words and
  limits.
- [Replay](replay.md): who did what, how long it took and what it cost, over time; the telemetry behind it, cost by
  step, `onloop open` and a step's products (decision 0019)
- [The UI](ui.md): the eight views onloopd serves (Now, Replay, Map, Outcome, Team, Conversation, Schedules and
  Audit), the retired Flow and Activity, how it is built, served and tested
- [The session carrier](carrier.md): how onloop delivers messages into the role sessions, off by default
- [The supervisor](supervisor.md): the role table and the governed step runner: one bounded headless `claude -p` call per CI job (`onloop step`), the planner, the person's task queue, the digest and the attention rules
- Decisions: [0001](decisions/0001-scope-of-the-loop-without-waiting.md) the 0.3 plan, [0002](decisions/0002-shadow-run-terms.md) the shadow run's terms, [0003](decisions/0003-roles-run-as-ci-jobs.md) role steps run as CI jobs, [0004](decisions/0004-onloop-hosts-the-conversation.md) onloop hosts the conversation, [0005](decisions/0005-package-layout.md) the package layout, [0006](decisions/0006-overlay-ledger.md) the overlay ledger, [0007](decisions/0007-disposition-contract.md) the disposition contract, [0008](decisions/0008-resident-service-and-dead-man-switch.md) the resident service, [0009](decisions/0009-one-read-only-ui.md) the read-only UI, [0010](decisions/0010-session-lease-and-delivery.md) the session lease and delivery, [0011](decisions/0011-ui-write-path.md) the UI write path, [0012](decisions/0012-outcome-line-version-2.md) the outcome line version 2, [0013](decisions/0013-human-task-list.md) the human task list, [0014](decisions/0014-goals-and-outcome-kpis.md) goals and outcome KPIs. The person's task list, goals and KPIs: [tasks.md](tasks.md)
- [Minimal example](../examples/minimal/README.md): a toy configuration that validates
- [Changelog](../CHANGELOG.md)
- [Contributing](../CONTRIBUTING.md) and [Security policy](../SECURITY.md)
