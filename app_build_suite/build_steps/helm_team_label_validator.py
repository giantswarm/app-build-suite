"""Build step: checks that the objects the chart's own templates render carry its owning team's label."""

import argparse
import logging
from typing import Iterator, List, Optional, Set, Tuple

import yaml
from step_exec_lib.errors import ValidationError
from step_exec_lib.steps import BuildStep
from step_exec_lib.types import Context, StepType

from app_build_suite.build_steps.giant_swarm_validators.helm import (
    GS_TEAM_LABEL_KEY,
    GS_TEAM_LABEL_KEY_OCI,
    HasTeamLabel,
    chart_team,
    helpers_set_team_label,
)
from app_build_suite.build_steps.helm_consts import (
    context_key_chart_yaml,
    context_key_rendered_chart,
)
from app_build_suite.build_steps.helm_image_reference_validator import is_test_hook
from app_build_suite.build_steps.steps import STEP_VALIDATE
from app_build_suite.errors import BuildError
from app_build_suite.utils.yaml_strict import UniqueKeyLoader, find_nearest_source, mapping_value

logger = logging.getLogger(__name__)

CHECK_CODE = HasTeamLabel().get_check_code()
TEAM_LABEL_KEYS = (GS_TEAM_LABEL_KEY, GS_TEAM_LABEL_KEY_OCI)


def _scalar(node: Optional[yaml.Node]) -> Optional[str]:
    return node.value if isinstance(node, yaml.ScalarNode) else None


def _own_documents(rendered: str, chart_name: str) -> Iterator[Tuple[yaml.MappingNode, str]]:
    """The objects a release installs from the chart's own templates (a '# Source: <chart>/templates/...'
    document), with their template. A dependency chart's own templates ('<chart>/charts/...'), CRDs
    ('<chart>/crds/...') and Helm tests are left out. Objects a library chart's helpers build render from the
    chart's own templates, so they are in."""
    own_templates = f"{chart_name}/templates/"
    for document in yaml.compose_all(rendered, Loader=UniqueKeyLoader):  # nosec, safe subclass
        if not isinstance(document, yaml.MappingNode):
            continue
        source = find_nearest_source(rendered, document.start_mark.line + 1)
        if source is None or not source.startswith(own_templates) or is_test_hook(document):
            continue
        yield document, source


def own_object_count(rendered: str, chart_name: str) -> int:
    return sum(1 for _ in _own_documents(rendered, chart_name))


def find_unlabelled_objects(rendered: str, chart_name: str, team: str) -> List[str]:
    """Every object of the chart's own templates (see _own_documents) whose metadata.labels does not name 'team'
    under one of the team label keys, described with its template."""
    unlabelled: List[str] = []
    for document, source in _own_documents(rendered, chart_name):
        metadata = mapping_value(document, "metadata")
        labels = mapping_value(metadata, "labels")
        found: Set[Optional[str]] = {_scalar(mapping_value(labels, key)) for key in TEAM_LABEL_KEYS}
        if team in found:
            continue
        kind = _scalar(mapping_value(document, "kind")) or "object"
        name = _scalar(mapping_value(metadata, "name")) or "unnamed"
        got = ", ".join(sorted(value for value in found if value is not None))
        label = f"its team label is '{got}'" if got else "it has no team label"
        unlabelled.append(f"{kind} '{name}' ({source}): {label}, not '{team}'")
    return unlabelled


class HelmTeamLabelValidator(BuildStep):
    """
    The label half of Giant Swarm check C0001 (HasTeamLabel checks the Chart.yaml annotation half). The chart sets
    its team as a label in one of two ways:

    - its own templates/_helpers.yaml or _helpers.tpl has the line that sets 'application.giantswarm.io/team' from
      the team annotation;
    - or every object its own templates render (from the helm template validator's render) carries the label with
      the annotated team, which is how a chart whose labels come from a library chart's helpers passes.

    For a chart with the helpers line, objects rendered without the label are only reported as warnings.

    It follows the Giant Swarm validator's options: '--disable-giantswarm-helm-validator' turns it off, and with
    '--disable-strict-giantswarm-validator' or C0001 in '--giantswarm-validator-ignored-checks' it only warns.
    """

    @property
    def steps_provided(self) -> Set[StepType]:
        return {STEP_VALIDATE}

    def run(self, config: argparse.Namespace, context: Context) -> None:
        if config.disable_giantswarm_helm_validator:
            logger.debug("Giant Swarm validation is disabled, not checking the team label.")
            return
        chart_yaml = context.get(context_key_chart_yaml) or {}
        team = chart_team(chart_yaml)
        if team is None:
            # HasTeamLabel already reported the missing annotation under the same check code.
            return
        has_helpers_line = helpers_set_team_label(config.chart_dir)
        rendered = context.get(context_key_rendered_chart)
        if rendered is None:
            if not has_helpers_line:
                self._fail(
                    config,
                    "the chart's own _helpers file does not set the team label, and there is no rendered chart to"
                    " check the label on (the helm template validator is disabled or did not run)",
                )
            return
        try:
            chart_name = str(chart_yaml.get("name", ""))
            unlabelled = find_unlabelled_objects(rendered, chart_name, team)
            rendered_own = own_object_count(rendered, chart_name)
        except yaml.YAMLError as e:
            raise BuildError(self.name, f"Cannot parse the rendered chart: {e}")
        if has_helpers_line:
            for line in unlabelled:
                logger.warning(f"Team label missing on a rendered object: {line}.")
            return
        if rendered_own == 0:
            self._fail(
                config,
                "the chart's own _helpers file does not set the team label, and its own templates render no object"
                " to check the label on",
            )
            return
        if unlabelled:
            for line in unlabelled:
                logger.error(line)
            self._fail(
                config,
                f"the chart's own _helpers file does not set the team label, and {len(unlabelled)} of the"
                f" {rendered_own} object(s) its own templates render do not carry '{GS_TEAM_LABEL_KEY}: {team}'",
            )
            return
        logger.info(f"Every object the chart's own templates render carries team label '{team}'.")

    def _fail(self, config: argparse.Namespace, reason: str) -> None:
        msg = f"Giant Swarm check '{CHECK_CODE}': {reason}."
        ignored = {code.strip() for code in config.giantswarm_validator_ignored_checks.split(",")}
        if config.disable_strict_giantswarm_validator or CHECK_CODE in ignored:
            logger.warning(msg)
            return
        raise ValidationError(self.name, msg)
