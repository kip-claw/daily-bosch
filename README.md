# Daily Bosch

Turn a ranked news snapshot into a dated allegorical triptych. The toolkit checks that themes cite actual story ranks, keeps the private original separate from public previews and can recover a partially completed run without generating a second painting.

**Release candidate.** This is a Linux operator tool, not a hosted service. It contains no accounts, publication checkout, model access, pairing material or example newsroom data. Public distribution awaits licensing and source-rights review.

## Try it offline

Use Python 3.11 or newer and uv. From this checkout:

```sh
uv sync --locked
uv run --locked daily-bosch demo sample
uv run --locked daily-bosch skill
```

`sample` must not exist. Expect a synthetic 3840×2160 gradient, a 760×428 WebP, an 800×480 monochrome PNG and a deterministic direction card. This tests image handling, **not** editorial generation. No API key, TV, network or publish destination is needed once installed.

## Live operation

Copy `examples/profile.toml` outside the repository. Replace the examples and restrict the profile and credential file to their owner. Set `DAILY_BOSCH_PROFILE` to the absolute profile path. Never paste keys into commands, issue reports or the agent skill.

```sh
daily-bosch doctor                 # local checks only
daily-bosch report --date 2000-01-01  # verify an existing edition
daily-bosch archive --dry-run     # only if storage is configured
```

A live run needs a compatible website, authorized Chartbeat access, an authenticated OpenClaw CLI and an operator who has approved processing and publication. It is **not** a general publishing plugin. `daily-bosch run --publish` also requires `publish = true`. The workflow is unattended: review the data flows and grant permission only for a dedicated deployment. A model or edit can cost money. A successful Git push is not proof of deployment.

| Layer | Responsibility |
| --- | --- |
| Public package | CLI, skill, source capture, direction, model prompts, validation, rendering, publication adapter, archive and recovery |
| Private profile | Endpoints, identifiers, storage commands, delivery choices, timezone and paths |
| External systems | Credentials, site, scheduler, actual stories, images, logs, backups and device pairing |

Read [operations](docs/operations.md), [security](SECURITY.md), [development](CONTRIBUTING.md) and [releases](docs/releases.md). The software does not grant rights to newsroom data, other services, trademarks or generated artwork.
