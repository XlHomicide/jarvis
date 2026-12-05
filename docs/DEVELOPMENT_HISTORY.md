# Development history (development memory)

JARVIS records its own development in the `dev_history` table: analyses, proposals, decisions, built modules,
agents and extensions, test runs, installs, updates, rollbacks, failed changes (with fingerprints), repairs and known
bugs. It is used for planning (`summary_for_planning` feeds self-analysis) and to avoid repeating failed approaches
(`failed_approaches(ref)`).

* View: Evolution Centre → **History**, or chat ("show your development history"), or
  `GET /api/evolution/history?kind=…`.
* Kinds: `analysis, proposal, decision, module, agent_created, extension_installed, extension_updated,
  extension_removed, extension_rollback, test_run, upgrade, repair, failed_change, bug`.
* Each development task also keeps its own log, branch, workspace, attempts and result (`dev_tasks`); each validation
  keeps per-stage results (`test_runs`).

The human-readable project history is in [DEVELOPMENT_LOG.md](DEVELOPMENT_LOG.md) and [../CHANGELOG.md](../CHANGELOG.md).
