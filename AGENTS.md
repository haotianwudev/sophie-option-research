# Working on sophie-option-research

A SOPHIE plugin (see README.md). Before any change:

1. Read docs/PLAN.md (what is being built and why) and docs/PROGRESS.md (where work stopped, newest first).
2. Read sophie-code's docs/DESIGN.md §0, "Rules for changing SOPHIE": they apply here too. In short:
   - every tool reply says what comes next;
   - SOPHIE's own wiki page about this plugin (`how-it-works/option-research` in `F:\workspace\sophie-wiki`,
     written through `WikiStore.write_page`) is updated when a change makes it wrong;
   - tests are offline and machine-independent (synthetic chains, no network, no real SOPHIE_HOME);
   - commit only on a green suite, files named, in one chain (`pytest && git add <paths> && git commit && git push`).
3. Any research starts with the checklist in SOPHIE's wiki, `research/rules`. Research rules this plugin exists to enforce:
   - the model never computes results: specs go to SOPHIE's engines;
   - a study's hypothesis and kill criteria come before any run;
   - the holdout runs once;
   - every number travels with its caveats.
4. Generic pieces belong in sophie-code's core, as an extension point there, not here: marking positions, cost
   models, the strategy record. Data belongs in sophie-pipeline (archive, sync, repairs).
5. Engines: bump the `/N` in `version()` when a change alters results, so old stored runs are not reused.
6. The old standalone platform (`legacy/`) and every study built on it were removed in the 2026-12-26 research reset;
   new research follows SOPHIE's wiki page `research/spx-option-writing-research-plan`.
7. Every change adds a dated entry to docs/PROGRESS.md and updates README.md where users would notice.
