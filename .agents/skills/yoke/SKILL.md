---
name: yoke
description: "Your operating system for software delivery: plan with the user in strategy docs, then steer the work to done."
argument-hint: "{subcommand} [args]"
---

# Yoke — Command Router

Apply the plan-mode guard, then read `{subcommand}/SKILL.md` and pass the remaining arguments. Unknown: [help](help/SKILL.md).

<!-- BEGIN GENERATED: skill-registry -->
Operator: `/yoke blitz` · `/yoke charge` · `/yoke conduct` · `/yoke curate` · `/yoke dash` · `/yoke doctor` · `/yoke feed` · `/yoke help` · `/yoke idea` · `/yoke implement` · `/yoke models` · `/yoke onboard` · `/yoke outside` · `/yoke polish` · `/yoke refine` · `/yoke resync` · `/yoke shepherd` · `/yoke simulate` · `/yoke steer` · `/yoke strategize` · `/yoke usher` · `/yoke wrapup`

Outside every Yoke project (no `.yoke/` folder at or above this session's folder): `/yoke outside`.

Internal: [amend](amend/SKILL.md) · [approve](approve/SKILL.md) · [implementing](implement/implementing/SKILL.md)

**Plan-mode guard.** Exit plan mode before `/yoke blitz` · `/yoke conduct` · `/yoke dash` · `/yoke implement` · `/yoke polish` · `/yoke usher`, before an `/yoke idea` write or after `/yoke refine` Gate 0 (call `ExitPlanMode` when available, then say `Plan mode auto-exited — Yoke work item is the plan.`); every other step preserves plan mode.
<!-- END GENERATED: skill-registry -->
