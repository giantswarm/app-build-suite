import pathlib
from typing import Any, Dict, Optional

import configargparse
import pytest
from step_exec_lib.errors import ValidationError

from app_build_suite.build_steps.giantswarm_helm_validator import GiantSwarmHelmValidator
from app_build_suite.build_steps.helm import HelmBuildFilteringPipeline
from app_build_suite.build_steps.helm_consts import context_key_chart_yaml, context_key_rendered_chart
from app_build_suite.build_steps.helm_team_label_validator import (
    HelmTeamLabelValidator,
    find_unlabelled_objects,
)
from app_build_suite.build_steps.helm_template_validator import HelmTemplateValidator
from tests.build_steps.helpers import get_test_config_parser

CHART_YAML: Dict[str, Any] = {
    "name": "my-app",
    "annotations": {"io.giantswarm.application.team": "honeybadger"},
}

LABELLED = """---
# Source: my-app/templates/deployment.yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: my-app
  labels:
    application.giantswarm.io/team: "honeybadger"
---
# Source: my-app/templates/service.yaml
apiVersion: v1
kind: Service
metadata:
  name: my-app
  labels:
    io.giantswarm.application.team: honeybadger
"""

NOT_THE_CHARTS_OWN = """---
# Source: my-app/charts/upstream/templates/deployment.yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: upstream
---
# Source: my-app/crds/things.yaml
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata:
  name: things.example.com
---
# Source: my-app/templates/tests/test-connection.yaml
apiVersion: v1
kind: Pod
metadata:
  name: my-app-test
  annotations:
    helm.sh/hook: test
"""

UNLABELLED = """---
# Source: my-app/templates/configmap.yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: my-app-config
---
# Source: my-app/templates/secret.yaml
apiVersion: v1
kind: Secret
metadata:
  name: my-app-secret
  labels:
    application.giantswarm.io/team: broccoli
"""


HELPERS_LINE = 'application.giantswarm.io/team: {{ index .Chart.Annotations "io.giantswarm.application.team" | quote }}'


def config_for(chart_dir: pathlib.Path, *args: str, helpers: str = "") -> configargparse.Namespace:
    templates = chart_dir / "templates"
    templates.mkdir(exist_ok=True)
    (templates / "_helpers.tpl").write_text(helpers)
    parser = get_test_config_parser()
    GiantSwarmHelmValidator().initialize_config(parser)
    HelmTeamLabelValidator().initialize_config(parser)
    config = parser.parse_known_args(list(args))[0]
    config.chart_dir = str(chart_dir)
    return config


def context_for(rendered: Optional[str], chart_yaml: Dict[str, Any] = CHART_YAML) -> Dict[str, Any]:
    context: Dict[str, Any] = {context_key_chart_yaml: chart_yaml}
    if rendered is not None:
        context[context_key_rendered_chart] = rendered
    return context


def test_find_unlabelled_objects_passes_labelled_and_foreign_objects() -> None:
    assert find_unlabelled_objects(LABELLED + NOT_THE_CHARTS_OWN, "my-app", "honeybadger") == []


def test_find_unlabelled_objects_names_each_object_and_its_template() -> None:
    assert find_unlabelled_objects(LABELLED + UNLABELLED, "my-app", "honeybadger") == [
        "ConfigMap 'my-app-config' (my-app/templates/configmap.yaml): it has no team label, not 'honeybadger'",
        "Secret 'my-app-secret' (my-app/templates/secret.yaml): its team label is 'broccoli', not 'honeybadger'",
    ]


def test_find_unlabelled_objects_matches_the_chart_name_exactly() -> None:
    rendered = UNLABELLED.replace("my-app/templates/", "my-app-extra/templates/")
    assert find_unlabelled_objects(rendered, "my-app", "honeybadger") == []


@pytest.mark.parametrize(
    "rendered",
    [LABELLED + UNLABELLED, NOT_THE_CHARTS_OWN, None],
    ids=["unlabelled objects", "no own objects", "no render"],
)
def test_run_passes_a_chart_whose_helpers_set_the_label(rendered: Optional[str], tmp_path: pathlib.Path) -> None:
    HelmTeamLabelValidator().run(config_for(tmp_path, helpers=HELPERS_LINE), context_for(rendered))


def test_run_passes_a_chart_without_the_helpers_line_when_every_own_object_is_labelled(tmp_path: pathlib.Path) -> None:
    HelmTeamLabelValidator().run(config_for(tmp_path), context_for(LABELLED + NOT_THE_CHARTS_OWN))


@pytest.mark.parametrize(
    "rendered,match",
    [
        (LABELLED + UNLABELLED, "C0001.*2 of the 4 object"),
        (NOT_THE_CHARTS_OWN, "C0001.*render no object"),
        (None, "C0001.*no rendered chart"),
    ],
    ids=["unlabelled objects", "no own objects", "no render"],
)
def test_run_fails_a_chart_without_the_helpers_line(
    rendered: Optional[str], match: str, tmp_path: pathlib.Path
) -> None:
    with pytest.raises(ValidationError, match=match):
        HelmTeamLabelValidator().run(config_for(tmp_path), context_for(rendered))


@pytest.mark.parametrize(
    "args",
    [
        ["--giantswarm-validator-ignored-checks", "F0001, C0001"],
        ["--disable-strict-giantswarm-validator"],
        ["--disable-giantswarm-helm-validator"],
    ],
    ids=["C0001 ignored", "not strict", "Giant Swarm validator disabled"],
)
def test_run_does_not_fail_when_the_giant_swarm_options_say_so(args: list[str], tmp_path: pathlib.Path) -> None:
    HelmTeamLabelValidator().run(config_for(tmp_path, *args), context_for(UNLABELLED))


def test_run_leaves_a_chart_without_team_annotation_to_has_team_label(tmp_path: pathlib.Path) -> None:
    HelmTeamLabelValidator().run(config_for(tmp_path), context_for(UNLABELLED, {"name": "my-app"}))


def test_the_pipeline_runs_the_validator_after_the_render() -> None:
    names = [type(step).__name__ for step in HelmBuildFilteringPipeline()._pipeline]
    assert names.index(HelmTeamLabelValidator.__name__) > names.index(HelmTemplateValidator.__name__)
