# HelixHarness

**English** | [简体中文](README.zh-CN.md)

> **Built to Adapt. Designed to Evolve.**
>
> Your team's engineering DNA, carried into AI development.

**HelixHarness helps your team build its own AI coding harness on Codex, Claude Code, Cursor, [OpenCode (macOS Stable)](docs/opencode-testing.md), [Qoder](helixharness/hosts/qoder/installer.md) [Pi Coding Agent (macOS Stable)](helixharness/hosts/pi/installer.md) and [Antigravity (Preview)](helixharness/hosts/antigravity/installer.md).** It brings your business knowledge, engineering rules and development workflow into the agent's work—from requirements through implementation, tests, review and archive. Verified lessons stay with the project, ready for the next feature.

Start with the plugin. When you want to improve the harness itself, the optional **helixharness-platform** lets maintainers observe usage, compare framework versions and evaluate candidate improvements before adopting them.

**9 commands · Codex / Claude Code / Cursor / [OpenCode (macOS Stable)](docs/opencode-testing.md) / [Qoder](helixharness/hosts/qoder/installer.md) / [Pi](helixharness/hosts/pi/installer.md) / [Antigravity (Preview)](helixharness/hosts/antigravity/installer.md) · Single repo / multi-repo Workspace · Apache-2.0**

[Quick start](#quick-start) · [The name](#the-story-behind-the-name) · [Why HelixHarness](#why-helixharness) · [Framework iteration platform](#a-platform-for-iterating-on-helixharness) · [User guide](docs/user-guide.md)

## The story behind the name

Every team has its own way of building software: the business rules it protects, the architecture it works within, the checks it trusts and the lessons it has learned. Together, these form its **engineering DNA**.

**Helix** evokes the DNA double helix: knowledge carried forward and refined over time. **Harness** gives that knowledge a role in execution—the context, constraints and workflow that guide a coding agent through real project work.

Born from engineering practice in Didi's financial technology team, HelixHarness brings these ideas together. Project knowledge and rules help it adapt to your team; verified lessons retained at Archive give later tasks a stronger starting point. For framework maintainers, observations and controlled evaluations inform the next change, with adoption kept in human hands.

**The code ships. The knowledge stays. The harness evolves.**

## Why HelixHarness

| Capability | What it means in your project |
| --- | --- |
| **A Harness grounded in your project** | Repository instructions and indexed project constraints give the agent concrete engineering rules to follow during planning and implementation. |
| **Knowledge that compounds** | Stable, verified business rules, interface boundaries and implementation lessons can be recorded at Archive after your confirmation, then reused in later tasks. |
| **Context loaded when needed** | Harness and knowledge indexes guide which documents to load for the current requirement, task or archive step. The agent revisits context as the work changes. |
| **An inspectable development lifecycle** | Propose defines scope and acceptance; Apply implements, tests and reviews; Archive checks completion and records the outcome. Specs, tasks and evidence remain in the repository. |
| **Continuity across sessions and repositories** | Persisted workflow state supports resuming unfinished work. A multi-repo Workspace records repository responsibilities and coordinates work across services. |

Here, **Harness** means the project constraints and execution rules that guide the agent: what to read, which boundaries to respect and what evidence is required to finish. See the [context loading protocol](helixharness/reference/loading-protocol.md).

![Development workflow: project constraints and knowledge guide Propose and Apply; Archive retains verified knowledge after confirmation](docs/assets/readme-workflow-en.png)

### Your engineering DNA, made actionable

**Turn team experience into context your agent can use.** HelixHarness organizes project knowledge, engineering constraints, requirements and checks alongside your code, so they can be reviewed, reused and updated as the project evolves.

| Part | The question it answers | Where it lives in your project |
| --- | --- | --- |
| **Knowledge · Project understanding** | How does this system work? Which business rules and past decisions matter? | `docs/knowledge/` |
| **Harness · Engineering constraints** | Which development rules and architectural boundaries must the agent respect? | `docs/harness/` |
| **Specs · Task contracts** | What are we building, and what evidence will demonstrate completion? | `docs/specs/` |
| **Hooks · Checks and gates** | Which checks apply at key execution and review stages? | `docs/hooks/` and host hook configuration |

Knowledge and Harness indexes guide context loading. Specs hold each task's scope, plan and verification evidence. Hooks combine host runtime hooks, workflow gates and review checklists; their execution depends on the host and workflow configuration. See the [context loading protocol](helixharness/reference/loading-protocol.md) and [hook setup](docs/installation.md).

### What knowledge reuse looks like

Suppose a refund feature establishes a state transition rule and a cross-service interface boundary. After implementation and verification, Archive proposes the stable knowledge to retain, and you confirm the update. When the next refund-related feature starts, Propose and Apply can load that knowledge through the index, giving the agent an existing project reference to work from.

Knowledge accumulates as **reviewable repository documents**. You control what becomes shared project knowledge.

**Start with the plugin alone.** It works independently of the platform. The [task-filter example](examples/README.md) includes a starter project, a requirement and an independent acceptance check.

## Quick start

### 1. Install the plugin

Requirements: Python 3.10+, Git and a plugin-capable Codex, Claude Code, Cursor, OpenCode installation (macOS, 2.3.2; see the [support matrix](docs/opencode-testing.md)), Qoder Desktop / CLI, Pi Coding Agent or Antigravity. Make sure the host is signed in or has its model configuration set up and is working normally.

HelixHarness supports Pi Coding Agent 1.7.0 on macOS. Install Pi’s required Node.js runtime, Python 3.10+ and Git. From the source `helixharness/` directory, build the Pi bundle into a new directory outside the checkout and install it.

```sh
python3.12 hosts/pi/build_package.py --output /absolute/path/to/helixharness-pi-bundle
pi install /absolute/path/to/helixharness-pi-bundle
```

For project scope, run `pi install -l /absolute/path/to/helixharness-pi-bundle` in the application repository. Keep the bundle directory, approve project trust and open a new session or run `/reload`. Enter `/helix:` to see all nine commands. `/helix:status` runs without a model. Windows terminal and real-model workflows still await native acceptance. When Pi and another host report telemetry under the same OS account, pending reports from the other host can be lost. Use separate OS accounts if both must report. See [Pi installation and limits](helixharness/hosts/pi/installer.md).

For macOS and native Windows setup, interpreter detection and host-specific requirements, see [platform support](docs/platform-support.md). Windows Codex uses PowerShell; Windows Claude Code uses Git for Windows Bash. Cursor native acceptance currently covers macOS; Windows Cursor is outside this release's verified scope. Qoder's Host Kit contract tests run in the CI matrix, but the Qoder App has no Windows acceptance yet and only the POSIX hook launcher exists.

DpMap HelixHarness is maintained in the [DpMap fork](https://github.com/royalzhao/helixharness) on the local `master` branch. Point Codex or Claude Code at that checkout. Cursor uses its marketplace UI and Qoder uses a locally built ZIP.

```bash
# Codex
codex plugin marketplace add /absolute/path/to/dpmap-helixharness
codex plugin add helix@dpmap-helix-marketplace
```

```bash
# Claude Code
claude plugin marketplace add /absolute/path/to/dpmap-helixharness
claude plugin install helix@dpmap-helix-marketplace
```

Cursor users install `helix` from their Cursor marketplace through **Customize → helix → Install**, then reload the window and open a new Agent. A team administrator first imports the published release repository into the team's marketplace. Cursor uses `/helix-init`, `/helix-propose`, etc. See [marketplace setup, optional Local installation and capability limits](docs/installation.md#cursor-preview).

OpenCode installation was verified with 2.3.2: clone this repository and configure the absolute `helixharness/` subdirectory in `opencode.json(c)`. Follow the [local-directory installation steps](docs/installation.md#opencode-local-directory-installation-verified-with-232); this repository is not installed with native `plugin add`.

**Antigravity (Preview)** — Clone the preview branch, or `main` after the merge. From the repository root, run `python helixharness/hosts/antigravity/install.py`. Start a new session in your application project and run `/helix-init`. [GitHub installation commands](helixharness/hosts/antigravity/installer.md)

**Qoder:** Qoder's App install tool only consumes a plugin ZIP, so build one locally and install it. Clone the repository, run `python3 scripts/package_qoder_plugin.py` inside `helixharness/` to produce `dist/helix-<version>.zip`, then pick that ZIP in Qoder's **Extensions → Install local plugin** panel (or ask the assistant to call `qoder-settings.install_extension`). Open a new session afterwards — plugin manifests, skills, agents and hooks load at session start. Qoder has no marketplace CLI, so `/helix:update` is `unsupported`; upgrades reinstall a new ZIP. See the [Qoder installer](helixharness/hosts/qoder/installer.md) for packaging details, capability boundaries and acceptance checks.

**OpenCode Stable support (macOS, 2.3.2):** See the [support matrix](docs/opencode-testing.md) for the current source candidate’s scope and boundaries. OpenCode 2.2.2 and 2.3.0 have automated compatibility coverage only.

The plugin registers native `helix:<command>` commands, `helix-<skill>` method skills and `helix-<agent>` roles. Commands, native `skill` tool results, Skill mentions and native Skill activation bind the requesting session's repository. Unbound Skill content is blocked when session lookup or directory validation fails. On 2026-11-20, OpenCode 2.3.2 with DeepSeek completed one synthetic single-repository Init → Propose → Apply → Archive lifecycle, with operator confirmations and a controlled contract amendment. On 2026-11-23, OpenCode 2.3.2 with DeepSeek also completed assisted synthetic two-repository Workspace and standalone UT runs; UT classification validation and protected atomic publication were subsequently fixed and passed a fresh real-model UT run without corrective operator prompts. [Targeted real-model tests on synthetic Workspaces](helixharness/opencode/tests/README.md#recovery-and-auxiliary-workflow-acceptance-2026-11-23) also verified native Apply and partial Archive cancellation followed by fresh-session recovery, plus dependent-dispatch blocking after an injected native context-hook failure. Full production-project acceptance, unattended protocol compliance and full TUI/desktop UI acceptance remain outstanding; see [targeted terminal UI acceptance](helixharness/opencode/tests/README.md#targeted-terminal-ui-acceptance-2026-11-23) for the tested scope. Workspace Apply uses `helix-worker` for `may_delegate` RepoJobs and requires `experimental.subagent_depth >= 2`; independent reviewers remain read-only leaf jobs. Insufficient depth blocks the RepoJob rather than bypassing review.

The adapter uses native tool/session hooks but provides no equivalent SessionStart/Stop/failure/session-end business guarantee. `scripts/task_plan.py` atomically updates the canonical `tasks.md`. Explicitly consented telemetry records stage facts and workflow traces only; native conversations, token usage and unobserved tool counts remain unavailable. `/helix:update` uses the existing confirmation protocol for clean source checkouts with an explicit Git upstream, pins the approved commit and only fast-forwards. Dirty, detached or package-managed copies are not automatically updated. Init merges `AGENTS.md` without `.opencode/` settings; plugin-level checks run existing project linters after successful native write/edit/patch. Shell changes still require explicit checks. The d-d2c Claude skill-scoped Stop/PreToolUse guards do not run. Its [explicit OpenCode gate](helixharness/hosts/opencode/runtime.md) binds a fresh checkpoint to the actual native session and checks completion evidence; invoke it at the documented workflow transitions. It does not intercept arbitrary stops or establish browser/MasterGo authenticity. Mutation entry preflight observes registered tools and session-move API availability; permissions still require actual execution, and effective delegation depth remains unknown until native admission.

See the [OpenCode installer](helixharness/hosts/opencode/installer.md) for binding checks and manual updates.

The root marketplace installs the `helixharness/` plugin, not the platform. For testing before publication or modifying the plugin, use [developer installation from local source](docs/installation.md#developer-installation). See [hook verification, updates and uninstall](docs/installation.md).

### 2. Run a small feature

The product name is **HelixHarness**; its plugin ID and command namespace are **`helix`**.

Open a new agent session in the **application repository** you want to develop. On Claude Code, Codex, Cursor and Qoder, review the plugin hooks through the host's native interface; OpenCode registers its surfaces from the plugin package. Then enter the commands for your host in the conversation.

In the Codex conversation, invoke the Helix skills with `$helix:…`.

```text
$helix:init
$helix:propose task-filter ./requirements/task-filter.md --loop
```

Claude Code / OpenCode / Qoder / Pi:

```text
/helix:init
/helix:propose task-filter ./requirements/task-filter.md --loop
```

Cursor / Antigravity:

```text
/helix-init
/helix-propose task-filter ./requirements/task-filter.md --loop
```

The entry syntax is `$helix:<command>` for Codex, `/helix:<command>` for Claude Code, OpenCode, Qoder and Pi, and `/helix-<command>` for Cursor and Antigravity. Arguments are the same. Qoder's entries come from the plugin's `hosts/qoder/skills/` directory.

Use the [self-contained task-filter example](examples/README.md) to get a starter project, requirement and acceptance check. `--loop` runs Propose → Apply → Archive, pausing for decisions or blockers. It does not publish or deploy your code.

In Codex, you can run `$helix:propose <name> <requirement-or-path>`, `$helix:apply <name>` and `$helix:archive <name>` separately. See [all nine commands](docs/user-guide.md#commands).

In Codex, use `$helix:status` to inspect progress and blockers, and `$helix:config` to view or change telemetry consent and reporting addresses. Use the same command names with your host's prefix elsewhere.

### Workflow plugins

From the HelixHarness repository root, run `python3 helixharness/scripts/install_cli.py` once (Windows: `py -3 helixharness/scripts/install_cli.py`). Put the printed bin directory on your `PATH` and keep this copy of HelixHarness in place. From any directory, run `helix workflow` for personal settings or `helix workflow "/path/to/project"` for a Git project. [Installation paths and PATH setup by OS](docs/installation.md#workflow-editor-terminal-launcher--工作流编辑器终端入口)

In the web workbench for a Workspace, follow the buttons to prepare the branches and generate a proposal, confirm and start implementation, then confirm and archive after acceptance.

Add a Skill before or after Propose, Apply, or Archive, then save and enable the workflow. Each new single-repository feature pins its workflow and Skill resources. [Workflow plugin protocol](helixharness/reference/workflow-plugins.md)

The distribution includes one basic workflow template and an optional acceptance checker. You can register local Skills and use the editor offline. [Configure, verify and manage the editor](docs/user-guide.md#local-workflow-plugins)

## How it relates to Superpowers and OpenSpec

These projects offer useful, overlapping approaches to agent-assisted development. This comparison highlights their emphasis:

| Project | Emphasis |
| --- | --- |
| [Superpowers](https://github.com/obra/superpowers) | Composable development skills and practices: brainstorming, planning, TDD, subagent execution and code review. |
| [OpenSpec](https://github.com/Fission-AI/OpenSpec) | Specification-driven change management: align on proposals, specs, design and tasks, then implement and archive changes. |
| **HelixHarness** | Bring project Harness constraints and reusable knowledge into the development lifecycle, with an optional platform to observe, evaluate and improve the framework itself. |

See [third-party notices](THIRD_PARTY_NOTICES.md) for attribution and related work.

## A platform for iterating on HelixHarness

**helixharness-platform serves maintainers who change HelixHarness's commands, workflow rules, skills and context-loading strategies.** It connects usage evidence, controlled version comparisons and candidate improvements into a framework iteration process.

| Capability | The question it helps answer | What you can inspect |
| --- | --- | --- |
| **Observability** | Where does HelixHarness encounter friction in actual use? | Workflow execution records, stage status, time and Token usage, rework and evidence quality. |
| **Evaluation** | Does this change improve the HelixHarness framework? | Frozen Base and Candidate versions exercised against the same Cases; inspect results, regression gates and execution evidence. |
| **Evolution** | Which framework change is worth testing next? | Evidence-backed hypotheses, isolated candidate changes and frozen experiments; review the proposal and decide whether to adopt the result. |

**The evaluation target is the HelixHarness framework version or change.** Development scenarios exercise that framework, and their outcomes provide evidence about its behavior. This platform supports framework iteration; it is not a general service for grading the business code HelixHarness generates.

![Framework iteration: observe, hypothesize, build a candidate, evaluate, review and adopt, then observe again](docs/assets/readme-evolution-en.png)

### Three views of framework iteration

<table>
  <tr>
    <th width="33%">Observability</th>
    <th width="33%">Evaluation</th>
    <th width="33%">Evolution</th>
  </tr>
  <tr>
    <td><a href="docs/assets/platform-observability.png"><img src="docs/assets/platform-observability.png" alt="Synthetic Demo: HelixHarness usage and stage observations" width="100%"></a></td>
    <td><a href="docs/assets/platform-evaluation.png"><img src="docs/assets/platform-evaluation.png" alt="Synthetic Demo: framework version evaluation and Mock results" width="100%"></a></td>
    <td><a href="docs/assets/platform-evolution.png"><img src="docs/assets/platform-evolution.png" alt="Synthetic Demo: framework evidence loop and evolution overview" width="100%"></a></td>
  </tr>
  <tr>
    <td>Locate workflow friction and resource usage.</td>
    <td>Inspect a controlled framework version comparison.</td>
    <td>Inspect the evidence loop and evolution overview.</td>
  </tr>
</table>

Click any screenshot to enlarge it. All three show the real platform UI with **synthetic demonstration data**. Evaluation uses Mock execution; the evolution view shows the evidence loop and synthetic evidence summary. These are interface examples, not measured improvements or real model results.

Real evaluation requires your own model service and calibrated Cases. Evolution proposals and candidate changes remain reviewable; adopting and publishing a framework change requires human decisions.

### Try the platform Demo

Download or clone the source first, then run these commands from the combined repository root:

macOS / Linux (Bash / Zsh):

```bash
cd helixharness-platform
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[server]"
python -m web_ui.demo --port 7860
```

Windows (PowerShell):

```powershell
cd helixharness-platform
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[server]"
python -m web_ui.demo --port 7860
```

For Windows CMD, use `.venv\Scripts\activate.bat` instead of the PowerShell activation command; the other Windows commands are the same.

Open [localhost:7860](http://127.0.0.1:7860). The Demo generates synthetic Case, Mock Run and telemetry data from bundled source examples in a temporary runtime directory. Generated databases, acceptance-test Runs and candidate workspaces are not included in the source or wheel. Background evolution and model analysis are disabled. The built-in Demo does not generate evolution hypotheses; the evolution screenshot shows the overview without generated hypotheses or candidates.

## Repository map

| Path | Purpose |
| --- | --- |
| [`helixharness/`](helixharness/README.md) | Agent plugin, workflow commands, host adapters and runtime tests |
| [`helixharness-platform/`](helixharness-platform/README.md) | Optional observability, evaluation and evolution for the HelixHarness framework |
| [`examples/`](examples/README.md) | Reproducible starter project and observable acceptance criteria |
| [`docs/`](docs/user-guide.md) | Configuration, workflows, troubleshooting and verification boundaries |

For version evaluation, point the platform at the source Git checkout or a directory inside it. It locates the plugin independently in each frozen commit, supporting standalone, combined and nested monorepo layouts. Multiple plugin copies require an explicit Git-relative path; no nested Git repository is required. [Evaluation setup](docs/user-guide.md#version-evaluation).

## Data and feedback

Telemetry is off until the user explicitly enables it. Async reporting and the optional feedback skill have **no default platform address**. Without a configured destination, feedback cannot be sent; the entrypoint remains available. Configuring an endpoint does not authorize sending feedback: the content and destination still require approval.

Report community bugs through [GitHub Issues](https://github.com/didi/helixharness/issues) after publication; no platform deployment is required. Follow [SECURITY.md](SECURITY.md) for vulnerabilities. [Data and feedback details](docs/user-guide.md#feedback).

## Roadmap

Two planned directions will help more teams shape HelixHarness around their development practices:

- **More coding agents.** Extend support to more hosts beyond Codex, Claude Code, Cursor, [OpenCode (macOS Stable)](docs/opencode-testing.md), [Qoder](helixharness/hosts/qoder/installer.md) and Pi so teams can use HelixHarness with more of their preferred tools.
- **Core stage ordering.** We plan to support reordering the core development stages. The current editor already supports adding local Skills before and after each of the three core stages.

These are planned capabilities. The source supports Codex, Claude Code, Cursor and Pi, plus [OpenCode within its macOS Stable scope](docs/opencode-testing.md) and [Qoder through local ZIP installation](helixharness/hosts/qoder/installer.md), using the Propose → Apply → Archive workflow. Cursor native-client acceptance is tracked separately from automated contract tests. Share concrete use cases through the [contribution guide](CONTRIBUTING.md) to help shape these directions.

## Documentation and contribution

- [Installation and updates](docs/installation.md)
- [Complete user guide](docs/user-guide.md) · [中文指南](docs/user-guide.zh-CN.md)
- [Development and contribution](CONTRIBUTING.md) · [Code of Conduct](CODE_OF_CONDUCT.md)

Source version: **HelixHarness 1.2.3 · helixharness-platform 1.0.0**. Public repository and release availability are separate from the version embedded in this source copy.

## License

[Apache License 2.0](LICENSE). See [NOTICE](NOTICE) and [third-party notices](THIRD_PARTY_NOTICES.md) for attribution and separately licensed components.
