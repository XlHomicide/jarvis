# Self-repair

1. **Detect**: `recent_errors` collects tracebacks from `~/.local/share/jarvis-core/logs/jarvis.log` and failed
   operations from the audit log (Evolution Centre → Development).
2. **Locate**: traceback frames are mapped to JARVIS source files (virtualenv frames ignored).
3. **Analyse** (`investigate_error`, allowed in every mode): OpenAI receives the error, the code around each frame
   and related development history. It returns the component, root cause, explanation, whether it is a code bug or an
   environment problem (missing key, network, permissions), the fix strategy, files to change and confidence. Nothing
   is changed.
4. **Repair** (`repair_error`, modes 2–3): if it is a code bug, the development engine writes a fix **plus a regression
   test reproducing the failure** on an isolated branch and runs the full suite in the sandbox. Failed attempts are
   fingerprinted per error and never re-applied; the next attempt gets the exact failures; repeated identical failures
   escalate to a reasoning model.
5. **Deploy** only through the validated update pipeline (approval, backup, health check, rollback).
6. Unresolved problems are recorded as known bugs in the development history and reported. JARVIS never claims a fix
   before tests pass.

Environment problems (for example an API returning 402) are reported with the user action needed instead of a code
change.
