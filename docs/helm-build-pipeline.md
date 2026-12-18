# Helm build engine steps

Helm build pipeline executes in sequence the following set of steps:

1. ChartYamlLoader: loads `Chart.yaml` into memory for efficient processing by subsequent steps.
    - Validates that `Chart.yaml` is readable and parseable
    - Loads the parsed YAML into the build context as a dictionary
    - Initializes change tracking for the Chart.yaml file
    - All subsequent Chart.yaml modifications happen in-memory until ChartYamlWriter (step 7) writes to disk
    - config options: none
2. HelmBuilderValidator: validates that the build folder contains a Helm chart and that the chart name is
   valid.
    - Checks for presence of `Chart.yaml` and `values.yaml` files
    - Validates that the `name` field in `Chart.yaml` complies with
      [RFC 1123](https://kubernetes.io/docs/concepts/overview/working-with-objects/names/#dns-label-names) DNS
      label rules, which is required for Kubernetes compatibility. The name must:
        - be at most 63 characters long,
        - start with a lowercase alphanumeric character,
        - end with a lowercase alphanumeric character,
        - contain only lowercase alphanumeric characters and hyphens (`-`).

        This validator detects Unicode look-alike characters (e.g., en-dash `–`, em-dash `—`, minus sign `−`)
        that visually resemble ASCII hyphen but are invalid. Error messages include exact character positions
        to help locate issues.

    - config options: none

3. HelmVersionSetter: when enabled, this step will set `version` and/or `appVersion` in the in-memory
   `Chart.yaml` to the values provided via command line arguments.
    - Modifies the Chart.yaml dict in context (no disk I/O)
    - config options:
        - `--override-chart-version`: value to set as the `version` field in `Chart.yaml`
        - `--override-app-version`: value to set as the `appVersion` field in `Chart.yaml`
        - `--replace-chart-version-with-git`: **DEPRECATED**, has no effect; use `--override-chart-version`
        - `--replace-app-version-with-git`: **DEPRECATED**, has no effect; use `--override-app-version`
4. HelmHomeUrlSetter: automatically sets the `home` field in the in-memory `Chart.yaml` to the git remote URL.
   This ensures the home URL always points to the correct GitHub repository. Enabled by default.
    - Converts SSH URLs (e.g., `git@github.com:org/repo.git`) to HTTPS format
    - GitHub repositories only (non-GitHub remotes are silently skipped)
    - Uses the 'origin' remote
    - Adds `home` field if missing, updates if present
    - Modifies the Chart.yaml dict in context (no disk I/O)
    - config options:
        - `--disable-home-url-auto-update`: disable automatic setting of home URL from git remote
5. HelmArtifactHubMetadataSetter: injects missing [Artifact Hub](https://artifacthub.io) metadata into the
   in-memory `Chart.yaml`. Explicit values already present in `Chart.yaml` always win - only missing data is
   injected. Enabled by default.
    - Adds the `artifacthub.io/license` annotation (value `Apache-2.0`) if it's missing and the repository
      root contains a `LICENSE` file that is recognizably Apache License 2.0
    - Adds the `artifacthub.io/links` annotation if it's missing: a `Support` link pointing to the GitHub
      issues page of the chart's repository (derived from the `home` field or the git remote) and a single
      `Upstream project` link taken from the first entry in `sources` that doesn't point to the Giant Swarm
      GitHub organization
    - If the chart directory has no `README.md` but the repository root does, the root `README.md` is copied
      into the chart directory so it gets packaged; the copy is removed again after the build, leaving the
      working tree clean
    - Modifies the Chart.yaml dict in context (no disk I/O for the annotations)
    - config options:
        - `--disable-artifacthub-metadata`: disable automatic injection of Artifact Hub metadata
6. HelmChartMetadataBuilder: prepares metadata for the Giant Swarm App Platform by modifying annotations in
   the in-memory `Chart.yaml`.
    - Converts annotation format from `application.giantswarm.io/*` to `io.giantswarm.application.*`
    - Generates metadata URLs, values schema URLs, and README URLs
    - Modifies the Chart.yaml dict in context (no disk I/O)
    - config options:
        - `--generate-metadata`: enable generation of the metadata file for Giant Swarm App Platform
        - `--catalog-base-url`: Base URL of the catalog in which the app package will be stored in. Should end
          with a /
    - When metadata generation is enabled, the annotations for `application.giantswarm.io/readme` and
      `application.giantswarm.io/values-schema` are automatically rewritten to point directly to the files in
      the chart's GitHub repository using the chart version tag so that published annotations always reference
      the exact release content.
7. ChartYamlWriter: writes the modified `Chart.yaml` from memory to disk.
    - Creates a `.back` backup of the original file before writing
    - Only writes if changes were made by previous steps (HelmVersionSetter, HelmHomeUrlSetter,
      HelmArtifactHubMetadataSetter, or HelmChartMetadataBuilder)
    - Uses `yaml.dump` which may reformat the file (removes comments, reorders keys)
    - The original formatting is preserved by HelmChartYAMLRestorer (step 17) which restores from the backup
    - config options: none
8. GiantSwarmHelmValidator: runs simple validation rules against the chart source files. Checks for rules we
   want to enforce as company policy.
    - Currently, supports the following checks
      ([have a look at the code for details](../app_build_suite/build_steps/giant_swarm_validators/)):
        - `F0001` `HasValuesSchema` - checks if the `values.schema.json` file is present.
        - `C0001` `HasTeamLabel` - checks that the team annotation (`application.giantswarm.io/team` or
          `io.giantswarm.application.team`) is present in `Chart.yaml` and has a value. Whether the chart sets
          that team as a label is the second half of the check, done by HelmTeamLabelValidator (step 14) once the
          chart is rendered. Check [the example](../examples/apps/hello-world-app/templates/_helpers.yaml) here.
        - `C0002` `IconExists` - checks if the `icon` field is present in `Chart.yaml` and is not empty.
        - `C0003` `IconIsAlmostSquare` - validates that the icon image is close to a square shape (max 33%
          aspect ratio deviation). Only a well-formed http or https URL is fetched; anything else fails the
          check. Each network operation has a 10 second timeout, reading the image body is limited to 30
          seconds in total and 5 MiB, and a larger icon fails the check. If the icon host can't be reached
          (DNS, connection or TLS error, timeout, truncated or garbled response, HTTP 408, 429 or 5xx) or the
          icon isn't published yet (HTTP 404), the check is skipped with a warning naming the URL. With
          `--giantswarm-validator-require-published-icon`, HTTP 404 fails the check instead. Any other HTTP
          error, or an error writing the temp file, fails the check.
        - `C0004` `IconDomainIsValid` - validates that the `icon` URL in `Chart.yaml` uses the
          `s.giantswarm.io` domain. Skipped when no icon is set.
    - Available config options:
        - `--disable-giantswarm-helm-validator` - enabled by default, can disable the whole module
        - `--disable-strict-giantswarm-validator` - enabled by default, it means the build will fail if any
          validation rule fails; if disabled, build won't fail even if rules will
        - `--giantswarm-validator-ignored-checks` - each check has its own ID which is printed during build;
          if you want to ignore a subset of checks, put a comma separated list here
        - `--giantswarm-validator-require-published-icon` - disabled by default; when enabled, check `C0003`
          fails if the icon returns HTTP 404 instead of skipping it with a warning
    - A check that raises an error counts as a failed check, so strict mode and the ignored checks apply to it too.
9. HelmRequirementsUpdater: updates Helm chart dependencies by running `helm dependencies update`.
    - Only runs when `--override-chart-version` is set
    - Requires Chart.yaml on disk (written by ChartYamlWriter in step 7)
    - config options: none (controlled by `--override-chart-version`)
10. HelmChartToolLinter: this step runs the [`ct`](https://github.com/helm/chart-testing) (aka.
   `chart-testing`) tool. This tool runs validation and linting of YAML files included in your chart. The tool
   is configurable on its own: [config reference](https://github.com/helm/chart-testing#configuration).
    - config options:
        - `--ct-config`: path to optional `ct`'s tool config file
        - `--ct-schema`: path to optional `ct` schema file
    - If your chart is using external chart repositories for stuff like subcharts or dependencies, you might
      need to configure `ct` to point to them: set `ct-config` to something like `./ct-config.yaml`, then
      create this file and set content to (example for external "bitnami" chart repo):

    ```yaml
    ---
    chart-repos:
        - bitnami=https://charts.bitnami.com/bitnami
    ```

11. KubeLinter: this step runs [kube-linter](https://docs.kubelinter.io/) static chart verification tool. Make
    sure to check [kube-linter configuration docs](https://docs.kubelinter.io/#/configuring-kubelinter) to
    learn how to tune the verification to your taste or even
    [disable it completely](https://docs.kubelinter.io/#/configuring-kubelinter?id=disable-all-default-checks).
    If you don't pass an explicit path to `kube-linter`'s config file with option `--kubelinter-config`, `abs`
    will check if the file `.kube-linter.yaml` file exists in the chart's main directory. If it does, it will
    be passed as a command line option to `kube-linter`. If it doesn't, `kube-linter` will run with default
    configuration.
    - config options:
        - `--kubelinter-config`: path to optional 'kube-linter' config file
12. HelmTemplateValidator: renders the chart with `helm template` and validates that the rendered manifests
    are parseable YAML without duplicate mapping keys. Duplicate keys are dangerous because Helm and
    Kubernetes silently keep only the last value, dropping the earlier configuration. Error messages include
    the originating template file (from `helm template`'s `# Source:` comments) and the line of both the
    duplicate and the first occurrence of the key. Rendering happens fully offline with the chart's default
    `values.yaml` — no cluster is needed (`--validate` is not used).
    - config options:
        - `--disable-helm-template-validator`: disable this step completely
        - `--helm-template-extra-values`: path to an extra values file passed to `helm template` as
          `--values`; use it for charts that don't render with default values only (e.g. templates using
          `required`). Can be given multiple times.
13. HelmImageReferenceValidator: resolves every image reference the rendered chart (from step 12) pulls
    from `gsoci.azurecr.io` against the registry — an anonymous manifest `HEAD` through the OCI distribution
    API for each distinct `image:` value, wherever it sits in the manifests (containers, init containers, a
    custom resource's spec) — and fails the build when the registry does not carry the tag or digest, naming
    the reference and the template it renders from. A chart published with such a reference cannot start its
    pods: the image was either not pushed yet (an image this pipeline builds — the chart job must `require`
    the image job) or not mirrored yet (a third-party image the mirror has not copied). Images on other
    registries are not resolved, and neither are the images of a Helm test (a manifest whose `helm.sh/hook`
    names only `test` events): only `helm test` creates it, no install or upgrade pulls them. Only what
    renders with the default values (and `--helm-template-extra-values`) is checked.
    - config options:
        - `--disable-helm-image-reference-validator`: disable this step completely. When the helm template
          validator is disabled there is no render, and this step reports that it checked nothing.
        - `--helm-image-reference-validator-own-image`: an image the pipeline builds itself and pushes after
          the chart build, named without tag (e.g. `gsoci.azurecr.io/giantswarm/my-app`). Its reference at
          a version this build stamps (`--override-app-version`, or `--override-chart-version` for a chart
          that keeps its declared appVersion) is not resolved; every other reference is, the same image at any
          other tag or by digest included. Without either override nothing is exempt.
          Can be given multiple times (`ABS_HELM_IMAGE_REFERENCE_VALIDATOR_OWN_IMAGE` takes one name or a
          `[a, b]` list).
14. HelmTeamLabelValidator: the label half of Giant Swarm check `C0001`. The chart passes when either:
    - its own `templates/_helpers.yaml` or `templates/_helpers.tpl` has a line that sets
      `application.giantswarm.io/team` from the team annotation, for example
      `application.giantswarm.io/team: {{ index .Chart.Annotations "io.giantswarm.application.team" | quote }}`;
      objects rendered without the label are then logged as warnings;
    - or every object its own templates render (step 12's render: documents whose `# Source:` is
      `<chart>/templates/...`) carries `application.giantswarm.io/team` (or `io.giantswarm.application.team`)
      set to the annotated team, and there is at least one. This is how a chart whose labels come from a library
      chart's helpers passes. Objects of dependency charts, CRDs from `crds/` and Helm tests are not checked.
    - Without the helpers line and without a render (the helm template validator is disabled), the check fails.
    - config options: the Giant Swarm validator's (step 8). `--disable-giantswarm-helm-validator` turns it off,
      and with `--disable-strict-giantswarm-validator` or `C0001` in `--giantswarm-validator-ignored-checks` a
      failure is only a warning.
15. HelmChartBuilder: this step does the actual chart build using Helm by running `helm package`.
    - config options:
        - `--destination`: path of a directory to store the packaged Helm chart tgz
16. HelmChartMetadataFinalizer: completes and writes the metadata files gathered by HelmChartMetadataBuilder.
    - Creates the `<chart>-<version>.tgz-meta/` directory with metadata files
    - config options: none
17. HelmChartYAMLRestorer: restores the original `Chart.yaml` file from the `.back` backup created by
    ChartYamlWriter.
    - Only restores if changes were made during the build
    - Can be disabled to keep the modified Chart.yaml
    - config options:
        - `--keep-chart-changes`: if set, keeps the modified Chart.yaml instead of restoring the backup
