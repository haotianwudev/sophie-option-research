"""Option research studies: SOPHIE's shared study record (sophie_code.quant.study, the same lifecycle the factor
research plugin uses), stamped kind "options" and kept, outside a project, in SOPHIE_HOME/options/studies/.

Stages: proposed -> in_sample -> walk_forward (optional) -> holdout (scored once) -> accepted / rejected; see the
core module for the rules. STRATEGY.md for an option study is rendered by report.py.
"""

from __future__ import annotations

from pathlib import Path

from sophie_code.quant import study as _core
from sophie_code.quant.study import METRICS, NAME_RE, OPS, STAGES, StudyError  # noqa: F401 - this module's API

FALLBACK = "options/studies"


class Study(_core.Study):
    KIND = "options"


def root(settings) -> Path:
    """Where study folders live: the open project's strategies/ folder, else SOPHIE_HOME/options/studies/."""
    return _core.root(settings, FALLBACK)


def study_dirs(home: Path):
    """(id, folder) of every option study: <project>/<name> or _/<name>."""
    return _core.study_dirs(home, FALLBACK, Study.KIND)


def study_rows(home: Path, project: str = "") -> list[dict]:
    return _core.study_rows(home, FALLBACK, Study.KIND, project)
