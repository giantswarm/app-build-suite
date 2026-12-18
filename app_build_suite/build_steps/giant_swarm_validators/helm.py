"""
General idea for naming validation checks:
- comply to 1 letter + 4 digits pattern
- check types and first letters:
  - file system layout and structure: "F"
  - Chart.yaml related problems "C"
"""

import argparse
import logging
import os
import re
from typing import Any, Optional

from app_build_suite.build_steps.giant_swarm_validators.mixins import UseChartYaml

from app_build_suite.build_steps.helm_consts import (
    VALUES_SCHEMA_JSON,
    CHART_YAML,
    TEMPLATES_DIR,
    HELPERS_YAML,
    HELPERS_TPL,
)

logger = logging.getLogger(__name__)


ANNOTATIONS_KEY = "annotations"
GS_TEAM_LABEL_KEY = "application.giantswarm.io/team"
GS_TEAM_LABEL_KEY_OCI = "io.giantswarm.application.team"


class HasValuesSchema:
    def get_check_code(self) -> str:
        return "F0001"

    def validate(self, config: argparse.Namespace) -> bool:
        return os.path.exists(os.path.join(config.chart_dir, VALUES_SCHEMA_JSON))


def chart_team(chart_yaml: Any) -> Optional[str]:
    """The owning team the chart's Chart.yaml annotates, or None when the annotation is missing or has no value."""
    annotations = chart_yaml.get(ANNOTATIONS_KEY) if isinstance(chart_yaml, dict) else None
    if not isinstance(annotations, dict):
        return None
    for key in (GS_TEAM_LABEL_KEY, GS_TEAM_LABEL_KEY_OCI):
        team = annotations.get(key)
        if team is not None:
            return str(team)
    return None


_ESCAPED_LABEL_KEYS = "(" + re.escape(GS_TEAM_LABEL_KEY) + "|" + re.escape(GS_TEAM_LABEL_KEY_OCI) + ")"
HELPERS_TEAM_LABEL_REGEXP = re.compile(
    r"[ \t]*"
    + _ESCAPED_LABEL_KEYS
    + r':[ \t]+{{[ \t]*index[ \t]+\.Chart\.Annotations[ \t]+"'
    + _ESCAPED_LABEL_KEYS
    + r'"[ \t]*(\|[ \t]*default[ \t]+\"[a-zA-Z0-9]+\"[ \t]+){0,1}\|[ \t]*quote[ \t]*}}[ \t]*'
)


def helpers_set_team_label(chart_dir: str) -> bool:
    """Whether the chart's own templates/_helpers.yaml (or _helpers.tpl) has a line that sets the team label from
    the team annotation."""
    for helpers in (HELPERS_YAML, HELPERS_TPL):
        path = os.path.join(chart_dir, TEMPLATES_DIR, helpers)
        if os.path.exists(path):
            try:
                with open(path, "r") as stream:
                    return any(HELPERS_TEAM_LABEL_REGEXP.match(line) for line in stream)
            except OSError as exc:
                logger.warning(f"Error reading file '{path}'. Error: {exc}.")
                return False
    return False


class HasTeamLabel(UseChartYaml):
    """The chart names its owning team in a Chart.yaml annotation. HelmTeamLabelValidator checks, under the same
    check code, that the chart sets that team as a label."""

    def get_check_code(self) -> str:
        return "C0001"

    def validate(self, config: argparse.Namespace) -> bool:
        if chart_team(self.get_chart_yaml(config)) is None:
            logger.info(
                f"'{GS_TEAM_LABEL_KEY}' or '{GS_TEAM_LABEL_KEY_OCI}' annotation is missing or has no value in '{CHART_YAML}'."
            )
            return False
        return True
