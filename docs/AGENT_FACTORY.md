# Agent Factory

New specialist agents are **extensions of category `agent`**, so they get the same validation, approval,
versioning, rollback and removal as any other capability, and they can never bypass the permission system.

## Pipeline

1. **Design** (`propose_agent` / *AI Agents → Design agent*): OpenAI receives the responsibility plus the list of
   existing tools and returns a spec covering key, objectives, tools to reuse, new tools (schema, risk, behaviour),
   minimal permissions, memory access, system prompt, tests and limitations. The spec becomes a **roadmap proposal**.
2. **Approve** the proposal (owner, from the desktop or an authenticated phone).
3. **Build** (`implement_proposal` / `create_agent`): the Extension Factory generates `extension.json`, `main.py`
   (`register(api)` with the new tools and `api.agent(key, name, description, system_prompt, tools, memory_access)`),
   `test_main.py` and `README.md` in an isolated workspace. It validates them in the sandbox, iterating up to 4 times
   with the failures fed back.
4. **Activate** (`install_extension` with the task id): approval per policy (generated code needs approval in mode 2;
   sensitive permissions need it in every mode, approved at the desktop). The agent is registered with the
   orchestrator, appears under *Agents* and in the capability registry, and its tools become available to chat.
5. **Use**: `delegate_to_agent` / `coordinate_agents`, or *AI Agents → Delegate / coordinate*. A delegated agent can
   only call its own tools; every call goes through the normal risk policy and approvals.
6. **Maintain**: update (new version, previous kept), roll back, disable, remove (files kept for restore).

## Verified end to end

E2E scenario 6 ([TEST_RESULTS.md](TEST_RESULTS.md)) designs a "Study Coach" agent, approves it, builds and
validates it, activates it through the approval workflow, delegates "make a 3-card flashcard deck" to it (the agent
calls its own tools), then removes it.

## Extension Factory

`create_extension` does the same for non-agent capabilities (any category). `generate_extension_tests` adds
tests to a workspace extension and keeps them only if they pass.
