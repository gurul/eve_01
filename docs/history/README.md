# History

Records of finished work: the checklists it was done against, one-off reports, and the raw
results they cite. They say what was true on their date, and they are not kept current. The
guides to how eve works now are in [the index](../README.md).

Files were moved here on 2026-12-15 and links were updated, including paths inside the recorded
commands and results. Nothing else in them was changed, except that the OpenRouter record was
cut out of [its guide](../openrouter.md) and given an introduction. Some name code that has since moved
([where the code lives](../code-layout.md)) or been removed, such as the Lean proofs in
`verification/`, removed on 2026-10-22, and the Holo lane, removed on 2026-09-30.

## Gate ledgers

A gate is one outcome with the command that decides it and the evidence of its run.

**A task in progress keeps its ledger at `GATES.md` in the repository root**, where the checker
looks for it. When the task is done, move the file here as `<task>-gates.md`. Before this folder
existed each task overwrote the last one, so a code comment that says "GATES.md G4" usually
means an older ledger. `git log -p -- GATES.md` has those.

| Ledger | Work |
|---|---|
| [movement-pins](movement-pins-gates.md) | Pins and Light tracking in Movement, December 2026. G11, the check on the owner's iPhone, was still open when it was filed |
| [vault](vault-gates.md) | The vault |
| [lite](lite-gates.md) | eve lite |
| [work-sessions](work-sessions-gates.md) | The first Work tab |
| [small-talk](small-talk-gates.md) | Small talk answered by Haiku |
| [phone-eyes](phone-eyes-gates.md), [more-expressions](more-expressions-gates.md) | eve's expressions on the phone |
| [laya-expressions](laya-expressions-gates.md), [laya-emotion](laya-emotion-gates.md) | The local expression model and its tuning |
| [app-registry](app-registry-gates.md) | Apps as one module and one registry line |
| [computer-protocol-eval](computer-protocol-eval-gates.md), [computer-swarm](computer-swarm-gates.md) | Computer-use evaluations, October 2026 |
| [decisions](decisions-gates.md), [decisions-live](decisions-live-gates.md) | The image-aware click loop, which the daemon no longer uses |
| [browser-delivery](browser-delivery-gates.md) | Browser permissions and pictures |
| [codex-computer-use](codex-computer-use-gates.md), [codex-permission](codex-permission-gates.md), [codex-routine-access](codex-routine-access-gates.md) | Moving computer tasks to Codex |

## Reports

- [Local Steel](local-steel.md): eve's browser from 2026-10-13 until Polar replaced it; removed on 2026-12-15
- [The chief of staff](chief-of-staff.md): multi-step jobs as cards, with checks; removed on 2026-12-15
- [Memory cues](memory-cues.md): memory lines found by code and put into each turn; removed on 2026-12-15
- [The desktop planner](desktop-planner.md): eve's own turn-by-turn Mac loop and its click lane, replaced by Codex on 2026-09-22 and deleted on 2026-12-15
- [The move to one OpenRouter key](openrouter-move.md), 2026-10-08
- [Computer-use protocol evaluation](computer-protocol-evaluation.md) and [the improvements from it](computer-swarm-improvements.md), October 2026
- [Image-aware Decisions before Codex](decisions-computer-use.md)
- [Browser delivery verification](browser-delivery-verification.md), 2026-09-23
- [Generating the project thumbnail](THUMBNAIL.md)

## Raw results

- `decisions-*.json` and the `decisions-live-demo*` folders: the Decisions runs, with their captures.
- `computer-protocol-eval/` and `computer-swarm/`: the runs behind the two computer-use reports above, with their
  captures, traces and findings. Moved here on 2026-12-15, when the visual click loop (`EVE_DECISIONS`) and the
  tools that made and checked these files were removed, so paths and commands inside them name things that are gone.
- `browser-intent-eval*.json`: the [browser intent](../browser-intent.md) runs. `browser_intent_eval.py`
  writes the first one.
