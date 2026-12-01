# k8s-gitops-platform

[![CI](https://github.com/darkotechops/k8s-gitops-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/darkotechops/k8s-gitops-platform/actions/workflows/ci.yml)
[![Deploy to dev](https://github.com/darkotechops/k8s-gitops-platform/actions/workflows/deploy-dev.yml/badge.svg)](https://github.com/darkotechops/k8s-gitops-platform/actions/workflows/deploy-dev.yml)

An end-to-end delivery platform for a small Python service. It covers the whole path from a commit on a laptop to a monitored deployment on Kubernetes, with automated checks and security gates at every step.

The service (a URL shortener built with FastAPI) is deliberately small. The project is about everything around it:

- **CI**: lint, tests, Dockerfile lint, secret scanning, image build, vulnerability gate, SBOM, multi-arch images.
- **Testing on a real cluster in CI**: every pull request is deployed with Helm to a throwaway Kubernetes cluster, smoke-tested and load-tested against SLO thresholds.
- **GitOps**: Argo CD deploys whatever is in Git to `dev` and `staging`, and reverts manual changes in the cluster.
- **Continuous delivery**: a bot (GitHub App) opens and auto-merges a deploy PR after every green build on `main`.
- **Observability as code**: Prometheus scraping, alert rules and a Grafana dashboard ship with the Helm chart.
- **Governance as code**: branch protection (a ruleset), Dependabot and least-privilege CI permissions are all in the repo.

Everything runs locally on a [kind](https://kind.sigs.k8s.io/) cluster and on free GitHub-hosted runners. No cloud account is needed.

I built this project end to end to practise the day-to-day work of a DevOps and platform engineer: automating delivery, securing the supply chain, running workloads on Kubernetes and keeping them observable. The [incidents section](#incidents-and-lessons-learned) lists the problems I ran into along the way and how I solved them.

### At a glance

| | |
|---|---|
| **Checks on every PR** | 5 required, including a real Kubernetes deploy and a k6 load test with SLO thresholds |
| **Path to dev** | Fully automatic after a merge: image build, a deploy PR from a GitHub App, Argo CD sync |
| **Path to staging** | A one-line promotion PR that deploys the same image bytes as dev |
| **Security alerts** | 0 open (down from 238). A fixable HIGH or CRITICAL CVE blocks the build. |
| **Secrets in Git** | None. The repository is public. |
| **Incidents documented** | 10, each with what happened, the fix and the lesson |

## Contents

- [Architecture](#architecture)
- [The life of a change](#the-life-of-a-change)
- [Repository layout](#repository-layout)
- [How each part works](#how-each-part-works)
  - [The service](#the-service)
  - [The container image](#the-container-image)
  - [Local guardrails: pre-commit](#local-guardrails-pre-commit)
  - [CI pipeline](#ci-pipeline)
  - [Supply-chain security](#supply-chain-security)
  - [Branch protection and repository settings](#branch-protection-and-repository-settings)
  - [The Helm chart](#the-helm-chart)
  - [Testing on a real cluster in CI](#testing-on-a-real-cluster-in-ci)
  - [GitOps with Argo CD](#gitops-with-argo-cd)
  - [Environments and promotion](#environments-and-promotion)
  - [The deploy bot](#the-deploy-bot)
  - [Observability](#observability)
  - [Secrets](#secrets)
- [Run it yourself](#run-it-yourself)
- [Day-2 operations](#day-2-operations)
- [Incidents and lessons learned](#incidents-and-lessons-learned)
- [Design decisions and trade-offs](#design-decisions-and-trade-offs)
- [Limitations and roadmap](#limitations-and-roadmap)
- [Versions](#versions)

## Architecture

### Delivery flow

```mermaid
flowchart LR
    dev[Developer] -->|git commit| hooks[pre-commit<br/>ruff, gitleaks, hadolint]
    hooks -->|pull request| checks

    subgraph ci [CI: GitHub Actions]
        checks[Lint and test<br/>Dockerfile lint<br/>Secret scan]
        checks --> build[Build, scan and push image<br/>Trivy gate, SARIF, SBOM]
        checks --> kindtest[Deploy to kind and smoke test<br/>Helm, smoke test, k6 SLOs]
    end

    build -->|5 required checks green| mainbranch[(main branch)]
    kindtest --> mainbranch
    mainbranch -->|push to main: multi-arch image| ghcr[(GHCR)]
    mainbranch -->|CI on main succeeded| bot[Deploy bot<br/>GitHub App]
    bot -->|PR: new image tag<br/>in values-dev.yaml| mainbranch
    mainbranch -->|Argo CD reads Git| argo[Argo CD]
    argo --> devenv[dev]
    argo --> stagingenv[staging]
    ghcr -.->|image pull| devenv
    ghcr -.->|image pull| stagingenv
```

### Inside the cluster

```mermaid
flowchart TB
    git[(GitHub repo<br/>main branch)]

    subgraph cluster [kind cluster: gitops]
        subgraph argocdns [namespace: argocd]
            root[root<br/>app of apps]
            appdev[shortener-dev]
            appstg[shortener-staging]
            appmon[monitoring]
            root --> appdev
            root --> appstg
            root --> appmon
        end

        subgraph devns [namespace: shortener]
            devdeploy[Deployment + Service<br/>ServiceMonitor, PrometheusRule<br/>dashboard ConfigMap]
        end

        subgraph stgns [namespace: shortener-staging]
            stgdeploy[Deployment + Service<br/>ServiceMonitor, PrometheusRule]
        end

        subgraph monns [namespace: monitoring]
            prom[Prometheus]
            graf[Grafana]
            am[Alertmanager]
        end
    end

    git -->|polls| root
    appdev -->|helm template + apply| devdeploy
    appstg -->|helm template + apply| stgdeploy
    appmon -->|kube-prometheus-stack| prom
    prom -->|scrapes /metrics| devdeploy
    prom -->|scrapes /metrics| stgdeploy
    prom -->|firing alerts| am
    graf -->|PromQL| prom
```

## The life of a change

This is what happens, step by step, when I change the application code.

1. **Commit on a branch.** pre-commit hooks run on my laptop: ruff (lint and format), gitleaks (secrets), hadolint (Dockerfile) and a few file hygiene checks. A commit that contains a secret never gets created.
2. **Open a pull request.** CI starts. Three check jobs run in parallel: *Lint and test*, *Dockerfile lint* and *Secret scan*.
3. **Two jobs run after the checks pass**, also in parallel:
   - *Build, scan and push image* builds the container image and scans it with Trivy. It fails on any HIGH or CRITICAL vulnerability that has a fix. It also uploads the report to the GitHub Security tab and produces an SBOM. On a pull request, nothing is pushed.
   - *Deploy to kind and smoke test* creates a temporary Kubernetes cluster inside the runner. It installs the Helm chart with the freshly built image, runs a smoke test and then a k6 load test with SLO thresholds.
4. **The ruleset decides whether the PR can merge.** All five jobs are required status checks, and the branch must be up to date with `main`. I enable auto-merge, and GitHub squash-merges the PR as soon as everything is green.
5. **CI runs again on `main`.** This time the image is built for `linux/amd64` and `linux/arm64` and pushed to GitHub Container Registry as `ghcr.io/darkotechops/shortener:sha-<7 chars>`.
6. **The deploy bot reacts.** When CI on `main` succeeds, the *Deploy to dev* workflow gets a short-lived token from a GitHub App. It opens a PR that changes one line, the image tag in `charts/shortener/values-dev.yaml`, and enables auto-merge. That PR goes through the same five required checks.
7. **Argo CD deploys it.** Argo CD watches `main`. It sees the new tag, renders the Helm chart with `values-dev.yaml` and applies it. Kubernetes does a rolling update: the new pod must pass its readiness probe before the old one is removed.
8. **Monitoring picks it up.** Prometheus discovers the new pod through the ServiceMonitor and starts scraping `/metrics`. The Grafana dashboard and the SLO alert rules cover it straight away.
9. **Promotion to staging** is a deliberate PR that copies the same tag into `values-staging.yaml`. Staging runs exactly the same image bytes that were tested in dev (*build once, deploy many*).
10. **Rollback** is `git revert` of the deploy commit. Argo CD syncs the cluster back to the previous tag.

No step needs cluster credentials in CI and no step uses `kubectl apply` from a pipeline. The cluster pulls its desired state from Git.

## Repository layout

```text
.
├── app/                            The service
│   ├── src/shortener/
│   │   ├── main.py                 FastAPI app and endpoints
│   │   ├── store.py                In-memory link store
│   │   └── metrics.py              Prometheus metrics and middleware
│   ├── tests/test_api.py           API tests (pytest)
│   ├── Dockerfile                  Multi-stage, non-root image
│   ├── .dockerignore
│   ├── requirements.txt            Runtime dependencies (pinned)
│   ├── requirements-dev.txt        Test and lint tools
│   └── pyproject.toml              pytest and ruff configuration
├── charts/shortener/               Helm chart
│   ├── Chart.yaml
│   ├── values.yaml                 Safe defaults
│   ├── values-dev.yaml             dev settings (image tag managed by the deploy bot)
│   ├── values-staging.yaml         staging settings (image tag promoted by PR)
│   ├── dashboards/shortener.json   Grafana dashboard
│   └── templates/                  Deployment, Service, ServiceMonitor,
│                                   PrometheusRule, dashboard ConfigMap
├── deploy/argocd/
│   ├── root.yaml                   App of apps (the only thing applied by hand)
│   └── apps/                       shortener-dev, shortener-staging, monitoring
├── perf/k6/load.js                 Load test with SLO thresholds
├── scripts/smoke-test.sh           End-to-end smoke test
├── .github/
│   ├── workflows/ci.yml            CI pipeline
│   ├── workflows/deploy-dev.yml    Continuous delivery to dev
│   ├── rulesets/protect-main.json  Branch protection as code
│   └── dependabot.yml              Dependency updates
├── .pre-commit-config.yaml         Local checks
└── Makefile                        Shortcuts: install, test, lint, run, build
```

If you only have five minutes, read [`ci.yml`](.github/workflows/ci.yml), [`deploy-dev.yml`](.github/workflows/deploy-dev.yml), [`deploy/argocd/`](deploy/argocd) and [`charts/shortener/templates/deployment.yaml`](charts/shortener/templates/deployment.yaml).

## How each part works

### The service

A URL shortener with an in-memory store:

| Method | Path | Response |
|---|---|---|
| `POST` | `/links` | `201` with the short `code`. `422` if the body isn't a valid URL. |
| `GET` | `/links/{code}` | `200` with the stored link, `404` if unknown |
| `GET` | `/{code}` | `307` redirect to the original URL, `404` if unknown |
| `GET` | `/healthz` | Liveness: the process is alive |
| `GET` | `/readyz` | Readiness: ready to take traffic. Also returns the app version. |
| `GET` | `/metrics` | Prometheus metrics |

Details that matter in production:

- **Input validation.** The request body is a pydantic model with an `HttpUrl` field, so invalid URLs are rejected with `422` before any of my code runs.
- **Unguessable codes.** Codes are 7 characters generated with Python's `secrets` module, which is cryptographically secure. The `random` module is predictable, so someone could guess other people's links.
- **Thread safety.** FastAPI runs synchronous endpoints in a thread pool, so the store uses a `threading.Lock` around reads and writes.
- **Route order.** The catch-all `/{code}` route is declared last. Otherwise it would match `/healthz` or `/metrics` first.
- **Liveness and readiness are separate.** Kubernetes restarts a pod that fails liveness, but only stops sending traffic to a pod that fails readiness. A pod that is slow or overloaded should be taken out of rotation, not killed in a restart loop.

**Metrics** follow the RED method (Rate, Errors, Duration):

- `http_requests_total` is a counter labelled with `method`, `route` and `status`.
- `http_request_duration_seconds` is a histogram, so Prometheus can calculate P50, P95 and P99 latency.
- A gauge tracks how many links are stored.

The `route` label is the route **template** (`/{code}`), not the real path (`/abc1234`). With real paths, every short code would create a new time series. This is called *high cardinality*, and it's one of the most common ways to overload Prometheus. The middleware also skips `/metrics` itself, so Prometheus scrapes don't show up as traffic.

**Tests** (`app/tests/test_api.py`) use FastAPI's `TestClient`. They cover health and readiness, create-then-follow, invalid input (`422`), unknown codes (`404`) and the metrics output. **ruff** runs with the `E`, `F`, `I`, `B`, `UP` and `S` rule sets. `S` is flake8-bandit, which finds common security mistakes in Python code.

### The container image

[`app/Dockerfile`](app/Dockerfile) has two stages:

1. **build**: creates a virtualenv in `/opt/venv` and installs the pinned dependencies. Then it uninstalls pip from that virtualenv.
2. **runtime**: a fresh `python:3.12-slim` that gets only the virtualenv and the source code from the build stage.

Why each choice:

| Choice | Why |
|---|---|
| Multi-stage build | Build tools and caches never reach the final image. It's smaller and gives scanners less to flag. |
| `requirements.txt` copied before the source | Docker caches the dependency layer. Changing code doesn't reinstall every package. |
| `apt-get upgrade` in the runtime stage | Picks up Debian security fixes released after the base image was built |
| pip removed from the runtime image | pip isn't needed at runtime. Its bundled libraries were the source of most scanner findings (see [incident 2](#2-238-security-alerts-down-to-0)). |
| Runs as user `10001`, not root | If the app is exploited, the attacker isn't root inside the container. The Helm chart enforces this with `runAsNonRoot`. |
| `PYTHONDONTWRITEBYTECODE=1` | Python doesn't try to write `.pyc` files, which matters because the root filesystem is read-only in Kubernetes |
| `PYTHONUNBUFFERED=1` | Logs go straight to stdout, so `kubectl logs` shows them immediately |
| OCI labels (`org.opencontainers.image.source`) | Links the GHCR package to this repository |

`.dockerignore` keeps local virtualenvs, caches and other files the image doesn't need out of the build context.

### Local guardrails: pre-commit

[`.pre-commit-config.yaml`](.pre-commit-config.yaml) runs on every `git commit`:

| Hook | Catches |
|---|---|
| `ruff-check` (with `--fix`), `ruff-format` | Lint errors and formatting |
| `gitleaks` | Secrets (API keys, tokens, private keys) before they enter Git history |
| `hadolint-docker` | Dockerfile anti-patterns |
| `check-yaml` | Broken YAML. Helm templates are excluded because they aren't valid YAML until rendered. |
| `detect-private-key` | Private keys |
| `check-added-large-files` | Files over 500 KB |
| `end-of-file-fixer`, `trailing-whitespace` | Whitespace noise in diffs |

The laptop is the cheapest place to catch problems: seconds instead of minutes in CI. A secret that is never committed never has to be rotated. CI runs the same checks again, because local hooks can be skipped with `--no-verify`.

### CI pipeline

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on every pull request, on manual runs (`workflow_dispatch`), and on pushes to `main` that change `app/**` or the workflow itself.

```text
Lint and test ────┐
Dockerfile lint ──┼──> Build, scan and push image
Secret scan ──────┤
                  └──> Deploy to kind and smoke test
```

| Job | What it does | Why |
|---|---|---|
| **Lint and test** | `ruff check`, `ruff format --check`, `pytest`. Uploads JUnit test results as an artifact. | Code quality and behaviour on every PR |
| **Dockerfile lint** | hadolint | Catches bad patterns such as running as root or unpinned packages |
| **Secret scan** | gitleaks over the **full** Git history (`fetch-depth: 0`) | A secret committed once stays in history even after the file is fixed |
| **Build, scan and push image** | Builds the image, Trivy gate, SARIF report, SBOM, and on `main` pushes a multi-arch image to GHCR | Only images that pass the security gate are published |
| **Deploy to kind and smoke test** | kind cluster, Helm install, smoke test, k6 load test | Proves the chart and image actually work on Kubernetes before merge |

Design points:

- **Fail fast.** The cheap checks run first and in parallel. The expensive jobs only start once all three pass.
- **Least privilege.** The workflow default is `permissions: contents: read`. Only the build job gets `packages: write` (to push to GHCR) and `security-events: write` (to upload SARIF). A compromised third-party action gets a read-only token everywhere else.
- **Concurrency.** Runs are grouped per branch (`ci-${{ github.ref }}`), so two runs for the same branch never overlap.
- **Images are only published from `main`.** PRs build and scan but never push. Only reviewed, merged code reaches the registry.
- **Immutable tags.** Every image gets `sha-<short commit>`. `latest` only moves on `main` and is never used for deployments. You always know which commit is running, and rollbacks are reliable.
- **Multi-arch on `main`.** QEMU and Buildx build `linux/amd64` (cloud runners) and `linux/arm64` (Apple Silicon laptops) into one manifest. PR builds stay single-arch because they're only scanned, and the build is faster that way.
- **Build cache.** BuildKit layers are cached in the GitHub Actions cache (`type=gha`).
- **Why the `paths` filter on `main`.** A push that only changes the chart (for example a deploy PR from the bot) doesn't need a new image. Without the filter, every deploy would build an image and trigger another deploy, which is a loop.

### Supply-chain security

| Control | Where | What it protects against |
|---|---|---|
| **Trivy gate** | CI, build job | Shipping an image with a known, fixable HIGH or CRITICAL vulnerability. `ignore-unfixed` means the gate only blocks on things you can actually fix. Blocking on unfixable CVEs teaches people to ignore the gate. |
| **SARIF upload** | CI → GitHub Security tab | Findings are tracked over time, and new ones show up on the PR. The report uses the same filter as the gate (HIGH and CRITICAL, fixable only). |
| **SBOM** (SPDX JSON) | CI artifact | A list of every package in the image. When a new CVE is announced, you can check whether you're affected without rebuilding anything. |
| **gitleaks** | pre-commit and CI | Secrets in code or history |
| **Secret scanning and push protection** | Repo settings | GitHub rejects a push that contains a known token format |
| **Dependabot** | [`dependabot.yml`](.github/dependabot.yml) | Weekly grouped PRs for Python packages, the Docker base image and GitHub Actions. Every update goes through the full CI before it can merge. |
| **Dependabot alerts and security updates** | Repo settings | Immediate PRs for vulnerable dependencies |
| **Private vulnerability reporting** | Repo settings | A private channel for people who find a security problem |
| **Pinned dependencies** | `requirements.txt` | Builds are reproducible. Starlette is pinned explicitly even though it comes in through FastAPI, because that's where a vulnerability was found (see [incident 1](#1-the-security-gate-blocked-the-first-image)). |

### Branch protection and repository settings

Branch protection is stored as code in [`.github/rulesets/protect-main.json`](.github/rulesets/protect-main.json) and applied with the GitHub API. It can be reviewed in a PR and recreated in seconds.

Rules on the default branch:

- **No deletion and no force pushes.** History on `main` can't be rewritten.
- **Pull request required**, with stale approvals dismissed on new pushes and all review threads resolved. Required approvals are set to 0 because this is a one-person repo and GitHub doesn't let you approve your own PR. Every change still has to go through a PR and its checks.
- **Required status checks**: the five CI jobs, with the *strict* policy. A branch must be up to date with `main` before it can merge, so the checks always ran against the code that will actually be on `main`.

Apply or update it:

```bash
REPO=darkotechops/k8s-gitops-platform

# First time
gh api -X POST "repos/$REPO/rulesets" --input .github/rulesets/protect-main.json

# Later updates
RID=$(gh api "repos/$REPO/rulesets" --jq '.[] | select(.name=="protect-main") | .id')
gh api -X PUT "repos/$REPO/rulesets/$RID" --input .github/rulesets/protect-main.json
```

Other settings: auto-merge allowed, branches deleted after merge, and the default `GITHUB_TOKEN` permission set to read-only.

### The Helm chart

[`charts/shortener`](charts/shortener) packages the service for Kubernetes.

**Values layering.** `values.yaml` holds safe defaults. `values-dev.yaml` and `values-staging.yaml` only contain what differs per environment:

| Setting | Default | dev | staging |
|---|---|---|---|
| `image.tag` | empty (required) | set by the deploy bot | promoted by PR |
| `logLevel` | `INFO` | `DEBUG` | `INFO` |
| ServiceMonitor | off | on | on |
| Alert rules | off | on | on |
| Grafana dashboard | off | on | off (one shared dashboard with a namespace selector) |

**Details in the templates:**

- **The image tag is `required`.** `helm template` fails if no tag is set. There's no silent fallback to `latest`.
- **Probes.** Readiness checks `/readyz` every 5 seconds and liveness checks `/healthz` every 10 seconds. Together they make rolling updates safe: traffic only moves to a pod that says it's ready.
- **Resources.** Requests are 50m CPU and 64Mi memory, so the scheduler can place pods properly. The memory limit is 128Mi, so a leak kills one pod instead of starving the node. There's deliberately **no CPU limit**: CPU limits cause throttling and latency spikes even when the node has spare CPU.
- **Restricted security context:** `runAsNonRoot`, UID and GID 10001, `seccompProfile: RuntimeDefault`, `allowPrivilegeEscalation: false`, a read-only root filesystem and all Linux capabilities dropped. This matches the Kubernetes *restricted* Pod Security Standard. An `emptyDir` volume is mounted at `/tmp` for the few things that need a writable directory.
- **One replica.** The store is in memory. With two replicas, each pod would have its own links, and a redirect would randomly return `404` depending on which pod answered. Scaling out needs an external store (see [roadmap](#limitations-and-roadmap)).
- **Stable pod labels.** The pod template only uses the selector labels plus the app version. The chart version label (`helm.sh/chart`) is kept off pods, because any change to the pod template restarts every pod (see [incident 5](#5-a-chart-version-bump-restarted-every-pod)).
- **Monitoring is off by default.** ServiceMonitor and PrometheusRule are custom resources from the Prometheus Operator. With the flags off, the chart installs on any cluster, including the bare kind cluster in CI.
- **Two versions.** `version` in `Chart.yaml` is the chart's own version and changes when the packaging changes. `appVersion` is the application's version. The image tag is set separately per environment.

### Testing on a real cluster in CI

The *Deploy to kind and smoke test* job answers a question unit tests can't: **does this image, with this chart, actually run on Kubernetes?**

1. Checks that the image tags in `values-dev.yaml` and `values-staging.yaml` **exist in GHCR**. A typo in a deploy or promotion PR fails here instead of breaking an environment (see [incident 9](#9-drill-deploying-an-image-that-doesnt-exist)).
2. Creates the kind cluster. It downloads a pinned kind version with retries, **verifies its checksum** before running it, and retries cluster creation up to three times. Every retry leaves a warning on the run, so flakiness stays visible (see [incident 10](#10-a-flaky-download-broke-ci-on-main)).
3. Builds the image as `shortener:ci` and loads it straight into the kind node with `kind load docker-image`. No registry is needed, and PR images are never published.
4. Runs `helm lint` and `helm template` with the dev values. It also runs a guard that **fails if the chart renders without an image tag**, because Helm 4's `lint` only warns about it (see [incident 4](#4-helm-lint-passed-a-chart-that-could-not-render)).
5. Installs the chart with `image.pullPolicy=Never` (so the node must use the loaded image) and `--wait --timeout 2m`. If the pod never becomes ready, the job fails.
6. Runs [`scripts/smoke-test.sh`](scripts/smoke-test.sh) through a port-forward. It waits for readiness, creates a link, follows the redirect, checks the `307` and the `Location` header, and checks that `/metrics` counted the request.
7. Runs the **k6 load test inside the cluster**:

   ```bash
   kubectl -n shortener run k6 -i --rm --restart=Never --quiet \
     --pod-running-timeout=3m --image=grafana/k6:${K6_VERSION} \
     --env BASE_URL=http://shortener.shortener.svc \
     -- run - < perf/k6/load.js
   ```

   The script is passed through stdin, so no ConfigMap is needed. Traffic goes through the Service's cluster DNS name, which is the same path real clients take and avoids the port-forward bottleneck.
8. On failure, it prints pods, events and logs, so the cause is in the job log.

**The k6 test** ([`perf/k6/load.js`](perf/k6/load.js)) ramps up to 10 virtual users over 20 seconds, holds for 40 seconds and ramps down. Each iteration creates a link and follows it. Redirects aren't followed (`redirects: 0`), so the test measures this service and not the target website. The SLOs are thresholds in code:

| Threshold | Limit |
|---|---|
| `http_req_failed` | under 1% |
| `http_req_duration{name:create}` p95 | under 250 ms |
| `http_req_duration{name:follow}` p95 | under 250 ms |
| `checks` | over 99% pass |

If any threshold fails, k6 exits with code 99, the step fails and the PR can't merge. **A performance regression blocks the merge just like a failing unit test.** The 250 ms limit can be changed with the `P95_MS` environment variable.

### GitOps with Argo CD

Argo CD runs in the cluster and continuously compares the cluster with Git. It **pulls** changes, so CI never needs cluster credentials and nobody runs `kubectl apply` by hand.

**App of apps.** I apply exactly one manifest by hand: [`deploy/argocd/root.yaml`](deploy/argocd/root.yaml). It's an Argo CD `Application` that points at [`deploy/argocd/apps/`](deploy/argocd/apps). Every file in that folder is another Application:

| Application | Source | Namespace |
|---|---|---|
| `shortener-dev` | `charts/shortener` with `values-dev.yaml` | `shortener` |
| `shortener-staging` | `charts/shortener` with `values-staging.yaml` | `shortener-staging` |
| `monitoring` | `kube-prometheus-stack` Helm chart, version pinned | `monitoring` |

To add an environment or a platform component, you add a file to `apps/` and open a PR. Deleting the file removes it.

**Sync policy** (on all apps):

- `automated`: Git changes are applied without anyone clicking *Sync*.
- `selfHeal: true`: changes made directly in the cluster are reverted. Scale the deployment to 3 by hand and Argo CD puts it back to 1 within seconds. Git is the only source of truth, which is what makes the setup auditable.
- `prune: true`: resources removed from Git are deleted from the cluster, so nothing is left orphaned.
- `CreateNamespace=true`: the target namespace is created if needed.

**Finalizers.** Child apps have `resources-finalizer.argocd.argoproj.io`, so deleting an Application also deletes what it deployed. The root app deliberately doesn't have one, so deleting the root by mistake doesn't take every environment down with it.

**Monitoring app specifics** (all in [`apps/monitoring.yaml`](deploy/argocd/apps/monitoring.yaml)):

- `ServerSideApply=true`: the Prometheus Operator CRDs are too large for client-side apply, which stores a copy in an annotation with a size limit.
- Scraping of kube-controller-manager, kube-scheduler, etcd and kube-proxy is disabled. On kind these only listen on localhost, so they'd show as permanently down and fire alerts nobody can fix.
- node-exporter's host root filesystem mount is disabled. Docker Desktop on macOS doesn't support the mount propagation it needs.
- `serviceMonitorSelectorNilUsesHelmValues: false` (and the same for rules): Prometheus picks up ServiceMonitors and PrometheusRules from every namespace, not only those labelled with its own Helm release.
- Retention is 2 days, with small resource requests, so it fits on a laptop.
- Grafana's admin credentials come from an existing Secret (see [Secrets](#secrets)), and its dashboard sidecar searches all namespaces.

### Environments and promotion

**Build once, deploy many.** There is one image per commit. dev and staging only differ in values files, not in images. When a tag is promoted to staging, staging runs exactly the bytes that were tested in dev.

| | dev | staging |
|---|---|---|
| Deployed by | The deploy bot, automatically after every green build on `main` | A promotion PR, deliberately |
| Values file | `values-dev.yaml` | `values-staging.yaml` |
| Log level | `DEBUG` | `INFO` |

Promotion is a one-line PR (see [Day-2 operations](#day-2-operations)). It goes through the same required checks, it's reviewable, and `git log` is the deployment history of each environment.

**Rollback** is `git revert` of the commit that changed the tag. No special tooling is needed, and the rollback itself is audited in Git.

### The deploy bot

[`.github/workflows/deploy-dev.yml`](.github/workflows/deploy-dev.yml) is the continuous delivery part.

- **Trigger.** It runs on `workflow_run` when the *CI* workflow completes on `main`. It only continues if CI **succeeded** and was triggered by a **push**. A failed or PR-triggered run never deploys.
- **Identity.** It uses a **GitHub App** (`darkotechops-deploy-bot`), not the default `GITHUB_TOKEN`. The App is installed only on this repository, with *contents* and *pull requests* write access. `actions/create-github-app-token` exchanges the App's private key (an encrypted repo secret) for a token that expires after an hour.
- **Steps.** It computes the tag from the commit (`sha-<7 chars>`, the same format CI uses) and exits early if dev already runs it. Otherwise it creates the branch `deploy/dev-<tag>`, changes the tag in `values-dev.yaml`, commits as `darkotechops-deploy-bot[bot]`, opens a PR and enables auto-merge.
- **Why a GitHub App?** GitHub doesn't start workflows for events created with `GITHUB_TOKEN`, to prevent infinite loops. A PR opened with that token gets no CI, the required checks never report, and the PR stays blocked forever. A GitHub App token is a separate identity, so its PRs trigger CI like anyone else's. It's also safer than a personal access token: it's short-lived, scoped to one repository and not tied to my account. See [incident 7](#7-the-first-deploy-bot-was-blocked-forever).
- **No loops.** The deploy PR only changes `charts/`. When it merges, the `paths` filter on `main` means CI doesn't run again, so no new `workflow_run` and no new deploy PR.

### Observability

Monitoring ships with the application. When the chart is deployed, its monitoring is deployed with it.

**ServiceMonitor** ([`servicemonitor.yaml`](charts/shortener/templates/servicemonitor.yaml)) tells Prometheus to scrape the Service's `/metrics` every 15 seconds. No Prometheus config file is edited.

**Alert rules** ([`prometheusrule.yaml`](charts/shortener/templates/prometheusrule.yaml)) alert on **symptoms users feel**, not on causes like CPU usage:

| Alert | Fires when | Why this way |
|---|---|---|
| `ShortenerDown` (critical) | No healthy scrape target for 2 minutes | Uses `absent(up == 1)`, so it also fires when the target disappears completely, not only when it reports down |
| `ShortenerHighErrorRate` | More than 5% of requests return 5xx for 5 minutes | The ratio uses `or vector(0)` so it doesn't break when there are no errors at all |
| `ShortenerHighLatencyP95` | P95 latency above 250 ms for 10 minutes | Same latency target as the k6 gate |

The `for:` durations stop alerts from firing on a single bad scrape or a short spike. The thresholds come from chart values, so each environment can tune them.

The k6 gate in CI is stricter (under 1% errors) than the runtime alert (5%). CI runs in a controlled environment where any error is a real regression. In a running cluster, alerts have to tolerate some noise or people learn to ignore them.

**Dashboard as code.** [`dashboards/shortener.json`](charts/shortener/dashboards/shortener.json) is packaged into a ConfigMap labelled `grafana_dashboard: "1"`. Grafana's sidecar finds it and loads it, so nobody builds dashboards by clicking in the UI and changes go through PRs. The dashboard (*Shortener - Service Overview*) has:

- Top row: requests per second, 5xx error ratio, P95 latency and links stored. The error and latency panels turn red at the same thresholds as the alerts.
- Request rate by route, responses by status code, and latency P50/P95/P99 over time.
- A `namespace` variable that switches between dev and staging, which is why only dev deploys the dashboard.

### Secrets

The repository is public, so **no secret is ever committed**:

| Secret | Where it lives |
|---|---|
| Grafana admin credentials | A Kubernetes Secret `grafana-admin` in `monitoring`, created by hand once. The chart only references it by name (`admin.existingSecret`). |
| Argo CD admin password | Changed after install. The generated `argocd-initial-admin-secret` is deleted. |
| GitHub App ID and private key | Encrypted GitHub Actions secrets (`DEPLOY_BOT_APP_ID`, `DEPLOY_BOT_PRIVATE_KEY`) |
| GHCR push credentials | The workflow's own short-lived `GITHUB_TOKEN` |

Creating secrets by hand doesn't scale beyond one cluster. The next step is Sealed Secrets or External Secrets Operator, so secrets can be managed through Git safely (see [roadmap](#limitations-and-roadmap)).

## Run it yourself

### Prerequisites

Docker Desktop (or another Docker runtime), plus:

```bash
brew install kind kubectl helm argocd gh
```

Python 3.12 is needed only to run the app outside a container.

> **Several clusters configured?** Pass `--context kind-gitops` to every `kubectl` and `helm` command, or check `kubectl config current-context` first. It's easy to run a command against the wrong cluster.

### Just the app

```bash
python3.12 -m venv .venv && source .venv/bin/activate
make install
make test
make run          # http://localhost:8000/docs
```

```bash
curl -s -X POST localhost:8000/links \
  -H 'content-type: application/json' \
  -d '{"url": "https://github.com/darkotechops"}'

curl -i localhost:8000/<code>     # 307 redirect
curl -s localhost:8000/metrics    # Prometheus metrics
```

Or use the published image:

```bash
docker run --rm -p 8000:8000 ghcr.io/darkotechops/shortener:latest
```

### The whole platform on kind

If you fork the repo, change `repoURL` in `deploy/argocd/root.yaml` and in the files in `deploy/argocd/apps/` to your fork first. Argo CD deploys whatever that URL points to.

**1. Create the cluster**

```bash
kind create cluster --name gitops
kubectl config use-context kind-gitops
```

**2. Install Argo CD**

```bash
kubectl create namespace argocd
kubectl apply -n argocd --server-side --force-conflicts \
  -f https://raw.githubusercontent.com/argoproj/argo-cd/v3.6.3/manifests/install.yaml
kubectl -n argocd rollout status deploy/argocd-server --timeout=5m
```

**3. Create the Grafana admin secret.** It's created out of band, so the password never touches Git or your shell history:

```bash
kubectl create namespace monitoring
printf 'Grafana admin password: '; read -rs GRAFANA_PW; echo
kubectl -n monitoring create secret generic grafana-admin \
  --from-literal=admin-user=admin \
  --from-literal=admin-password="$GRAFANA_PW"
unset GRAFANA_PW
```

**4. Bootstrap everything else from Git**

```bash
kubectl apply -n argocd -f deploy/argocd/root.yaml
kubectl -n argocd get applications -w
```

After a few minutes (the monitoring stack has the most images to pull), all four Applications show `Synced` and `Healthy`: `root`, `monitoring`, `shortener-dev` and `shortener-staging`.

**5. Open the Argo CD UI**

```bash
kubectl -n argocd port-forward svc/argocd-server 9091:80
```

Open http://localhost:9091. Argo CD redirects to HTTPS with a self-signed certificate, so accept the browser warning. Log in as `admin` with the generated password:

```bash
argocd admin initial-password -n argocd
```

Change it right away (*User Info → Update Password*), then delete the generated secret:

```bash
kubectl -n argocd delete secret argocd-initial-admin-secret
```

**6. Open Grafana**

```bash
kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80
```

Open http://localhost:3000, log in with the credentials from step 3 and open **Shortener - Service Overview**.

A port-forward is tied to one pod. When that pod is replaced (for example after a deploy), the forward stops working. To keep one running, restart it in a loop:

```bash
while true; do kubectl --context kind-gitops -n monitoring port-forward svc/monitoring-grafana 3000:80; sleep 2; done
```

**7. Generate traffic.** Run the same k6 test as CI, inside the cluster, against dev:

```bash
kubectl --context kind-gitops -n shortener run k6 -i --rm --restart=Never --quiet \
  --pod-running-timeout=3m --image=grafana/k6:2.4.0 \
  --env BASE_URL=http://shortener.shortener.svc \
  -- run - < perf/k6/load.js
```

Watch the dashboard while it runs. To stop k6 early, press **Ctrl+C**, not Ctrl+Z (Ctrl+Z only suspends it and leaves the pod behind).

## Day-2 operations

### Check what's running

```bash
kubectl -n argocd get applications
kubectl -n shortener get deploy shortener -o jsonpath='{.spec.template.spec.containers[0].image}'; echo
grep -A3 '^image:' charts/shortener/values-dev.yaml charts/shortener/values-staging.yaml
```

The `argocd` CLI can talk to the cluster directly through your kubeconfig, without a port-forward or a login to the API server:

```bash
kubectl config set-context --current --namespace argocd
argocd login --core
argocd app list
argocd app get shortener-dev
```

### Deploy to dev

Merge an app change to `main`. Everything else is automatic: CI publishes the image, the bot opens and merges the deploy PR, and Argo CD rolls it out. To follow along:

```bash
gh run watch                       # CI on main
gh pr list --author "app/darkotechops-deploy-bot"
kubectl -n shortener get pods -w
```

### Promote to staging

```bash
git switch main && git pull
TAG=$(awk '/^  tag:/ {print $2}' charts/shortener/values-dev.yaml)
git switch -c "promote/staging-$TAG"
sed -i '' "s/^  tag: .*/  tag: $TAG/" charts/shortener/values-staging.yaml   # macOS; on Linux use sed -i
git commit -am "Promote $TAG to staging"
git push -u origin HEAD
gh pr create --fill
gh pr merge --auto --squash
```

### Roll back

Find the commit that changed the tag, then revert it through a PR (`main` is protected, so there are no direct pushes):

```bash
git switch main && git pull
git log --oneline -5 -- charts/shortener/values-dev.yaml
git switch -c rollback/dev
git revert --no-edit <commit>
git push -u origin HEAD
gh pr create --fill
gh pr merge --auto --squash
```

Argo CD syncs back to the previous tag. The rollback holds until the next app change merges to `main`, which then deploys as usual. That's the moment to ship the fix.

### See self-healing

```bash
kubectl -n shortener scale deploy/shortener --replicas=3
kubectl -n shortener get pods -w        # Argo CD scales it back to 1
```

Deleting the Deployment works the same way: Argo CD recreates it from Git.

### Re-run a flaky CI job

```bash
gh run list --workflow ci.yml --branch main --limit 5
gh run rerun <run-id> --failed      # re-runs only the failed jobs
```

### Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `curl: Empty reply from server` or `connection refused` on a port-forward | The forwarded pod was replaced (a deploy or a restart) | Restart the port-forward, or use the loop from [Run it yourself](#run-it-yourself). `lsof -i :<port>` shows what holds the port. |
| Argo CD: `values-dev.yaml: no such file or directory` | The change is only on a branch | Argo CD reads `main`. Merge the PR first. |
| Argo CD shows `OutOfSync` for a moment after a manual change | Self-heal is working | Nothing to do. Git wins. |
| Grafana rejects the admin login | The Secret and the password you're typing don't match (or the browser autofilled an old password) | Recreate the `grafana-admin` Secret, then `kubectl -n monitoring rollout restart deploy/monitoring-grafana` |
| A PR says *This branch is out-of-date with the base branch* | The strict status-check policy: something else merged to `main` first | `gh pr update-branch <number>`. This includes the deploy bot's PRs. For Dependabot PRs, comment `@dependabot rebase`. |
| `git commit` fails and files are modified | A pre-commit hook fixed something (for example a missing final newline) | `git add` the files and commit again |
| k6 exits with code 99 | An SLO threshold failed | Check the `THRESHOLDS` section of the k6 output |

## Incidents and lessons learned

Real problems I hit while building this, and what each one taught me.

### 1. The security gate blocked the first image

**What happened.** The first image failed the Trivy gate with 4 HIGH vulnerabilities, all with fixes available. They were in Starlette, which FastAPI pulls in as a dependency, and in Debian packages of the base image.

**Fix.** I upgraded FastAPI and pinned Starlette explicitly to a fixed version. I added `apt-get upgrade` to the runtime stage for the OS packages, and moved the SARIF upload to the current major version of the CodeQL action.

**Lesson.** Most vulnerabilities come from code you didn't write: transitive dependencies and the base image. The gate did exactly its job, which was to stop a vulnerable image before it was published.

### 2. 238 security alerts down to 0

**What happened.** The first SARIF report uploaded every finding at every severity, including ones with no fix. The Security tab showed 238 open alerts. Most came from pip's bundled libraries in the image, plus LOW and MEDIUM OS findings that nobody can fix.

**Fix.** I removed pip from the runtime image, since it isn't needed at runtime. I made the report use the same filter as the gate: HIGH and CRITICAL, fixable only. The Security tab dropped to 0 open alerts, and 248 alerts were closed.

**Lesson.** Alert fatigue is a security risk. A list of 238 alerts gets ignored, and then the one that matters is missed too. Every alert should be something someone can act on.

### 3. The image didn't run on Apple Silicon

**What happened.** CI built `linux/amd64` only. Pulling the image on an M-series Mac failed because there was no `linux/arm64` variant.

**Fix.** Images published from `main` are built with QEMU and Buildx for both platforms. PR builds stay single-arch, because they're only scanned. The extra `unknown/unknown` entries in the manifest are build attestations, not broken images.

### 4. Helm lint passed a chart that could not render

**What happened.** The image tag is `required` in the chart. In Helm 4, `helm lint` without a tag only printed a warning and still passed, so the check didn't prove anything.

**Fix.** CI renders the chart with `helm template` without a tag and **expects it to fail**. If it renders, the guard fails the job.

**Lesson.** Test your safety checks themselves. Make sure a check fails when it should, not only that it passes.

### 5. A chart version bump restarted every pod

**What happened.** Bumping only the chart version (no app change) restarted the pods. The `helm.sh/chart` label, which contains the chart version, was on the pod template. Any change to the pod template counts as a new rollout.

**Fix.** Pod labels are now the selector labels plus the app version. Chart metadata stays on the Deployment and Service only.

### 6. A multi-arch image couldn't be loaded into kind

**What happened.** CI pre-loaded the k6 image into the kind node with `kind load docker-image` to save time. It failed with `ctr: content digest not found`, because the image is multi-arch and the runner only had one platform's layers locally.

**Fix.** I removed the pre-load and let the kind node pull the image itself, with `--pod-running-timeout=3m` to allow for the download.

### 7. The first deploy bot was blocked forever

**What happened.** The first version of the deploy workflow opened PRs with the default `GITHUB_TOKEN`. GitHub doesn't start workflows for events created with that token, so the deploy PR never got CI. The required checks never reported, and the PR sat in *blocked* forever. Starting CI with `workflow_dispatch` didn't help: those runs don't count as the PR's required checks.

**Fix.** I created a GitHub App for the bot and used `actions/create-github-app-token`. PRs opened by the App trigger CI like anyone else's, and auto-merge does the rest.

**Lesson.** The `GITHUB_TOKEN` rule exists to prevent infinite workflow loops. Automation that needs to trigger other automation needs its own identity. A GitHub App is the safest kind: scoped to one repository, short-lived tokens and not tied to a person.

### 8. A second PR merged without running CI

**What happened.** While testing auto-merge, a second PR pointing at a commit that had already passed CI merged instantly, without a new CI run.

**Lesson.** GitHub attaches check results to the **commit SHA**, not to the PR. A commit that has passed once counts as passed in every PR that contains it.

### 9. Drill: deploying an image that doesn't exist

**What happened.** On purpose, I merged a PR that set dev's image tag to `sha-doesnotexist`, while a loop sent a request to the service every 2 seconds. **CI passed**, because nothing checked that the tag existed. Argo CD applied the change. The new pod went into `ErrImagePull` / `ImagePullBackOff` (`...:sha-doesnotexist: not found`) and never became ready, so the rolling update never removed the old pod. Argo CD reported the app as `Synced` but `Progressing`, and `kubectl rollout status` kept waiting on *1 old replicas are pending termination*. The traffic loop ran for about 20 minutes, through the broken rollout and the rollback, and every request returned `200`.

**Fix.** I rolled back with `git revert` through a PR. Argo CD synced the previous tag, and Kubernetes deleted the broken pod. The old pod wasn't even restarted: the reverted Deployment matched the ReplicaSet that was still running. Then I closed the gap. CI now checks that every image tag in the values files exists in GHCR, so this PR would have been blocked.

**Lesson.** Readiness probes plus rolling updates turn a bad deploy into a stuck rollout instead of an outage, and with GitOps the rollback is just another reviewed commit. But "no downtime" isn't the same as "no problem". A drill is a cheap way to find the checks that should have existed.

### 10. A flaky download broke CI on main

**What happened.** A push to `main` failed in *Deploy to kind and smoke test* before any of my code was tested. The `helm/kind-action` step downloads the kind binary and its checksum file from GitHub. One of those downloads didn't come back properly, so the checksum check found nothing to compare against (`sha256sum: no properly formatted checksum lines found`) and the step stopped. The image had already been published, but the deploy bot correctly didn't deploy it, because CI on `main` hadn't fully passed.

**Fix.** Re-running the failed job fixed that run. To stop it from happening again, I replaced the action with a short script: it downloads a pinned kind version with `curl --retry`, still verifies the checksum, and retries cluster creation up to three times. Each retry writes a warning annotation on the run.

**Lesson.** Retry the steps that depend on the network, never the tests themselves: a retried test hides real bugs, a retried download doesn't. Keep the checksum check, too. It failed closed, which is exactly what it should do. And make retries visible, or you'll never notice when something gets worse.

## Design decisions and trade-offs

| Decision | Alternative | Why this one |
|---|---|---|
| Argo CD pulls from Git | CI runs `helm upgrade` against the cluster | No cluster credentials in CI. Drift is corrected automatically, and Git is the audit log. |
| Image tag is the commit SHA | `latest` or semantic version tags | Immutable and traceable to the exact code, and rollbacks are exact. `latest` changes under you. |
| Values file per environment in this repo | A separate config repository | Simplest for one service. The `paths` filter prevents deploy loops. A separate repo becomes worth it with many services or teams. |
| Promotion to staging by PR | Automatic promotion | Staging should be a deliberate step. The PR is the approval and the record. |
| GitHub App for the bot | Personal access token or `GITHUB_TOKEN` | Triggers CI, short-lived, scoped to one repository, not tied to a person |
| Trivy with `ignore-unfixed` | Block on everything | A gate people can act on stays respected |
| kind in CI | Mocks only, or a shared test cluster | Real Kubernetes, free, isolated per run and gone afterwards |
| k6 inside the cluster | k6 on the runner through a port-forward | Tests the real Service path and avoids the port-forward bottleneck |
| No CPU limit, but a memory limit | Both limits | CPU limits throttle even on idle nodes. Memory has to be bounded. |
| Monitoring templates off by default | Always on | The chart installs on clusters without Prometheus Operator CRDs, including CI |
| Single replica | Several replicas | The store is in memory, and correctness comes before availability |

## Limitations and roadmap

This is a portfolio platform on a laptop, so some production pieces are deliberately missing:

- [ ] **Persistent store** (Redis or PostgreSQL). Then: several replicas, a PodDisruptionBudget and a HorizontalPodAutoscaler.
- [ ] **Ingress or Gateway API** instead of port-forwards.
- [ ] **Secrets through Git**, safely, with Sealed Secrets or External Secrets Operator.
- [ ] **Alert routing**: Alertmanager receivers for Slack or e-mail.
- [ ] **Automated promotion to staging**: a workflow that opens the promotion PR after dev has been healthy.
- [ ] **Keep deploy PRs up to date automatically.** With the strict up-to-date rule, any merge to `main` leaves an open deploy PR behind, and today I update it by hand. A merge queue, or a small workflow that updates the bot's branches, would remove that step.
- [ ] **Publish only what was tested**: push the image after the kind test passes, and test the exact digest that gets published.
- [ ] **Image signing** with cosign (keyless) and signature verification in the cluster.
- [ ] **Pin GitHub Actions to commit SHAs** instead of tags. Tags can be moved, as the 2025 `tj-actions/changed-files` compromise showed.
- [ ] **A real cloud cluster** provisioned with Terraform. That's the next project.

## Versions

At the time of writing:

| Component | Version |
|---|---|
| Python | 3.12 |
| Kubernetes (kind node) | v1.37.0 |
| Helm | 4 |
| Argo CD | v3.6.3 |
| kube-prometheus-stack | 94.3.0 (Grafana 13.3.2) |
| k6 | 2.4.0 |

Application and Actions dependencies are updated weekly by Dependabot.

---

Built by **Darko Kostovski** · [GitHub](https://github.com/darkotechops) · [LinkedIn](https://www.linkedin.com/in/darkokostovski9/)
