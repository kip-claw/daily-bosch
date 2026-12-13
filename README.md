# Daily Bosch

Turn a ranked news snapshot into a dated allegorical triptych. The toolkit checks that themes cite actual story ranks, keeps the private original separate from public previews and can recover a partially completed run without generating a second painting.

Daily Bosch is an [MIT-licensed](LICENSE) Linux command-line tool and agent skill, not a hosted service. It includes no accounts, model access, publishing site or newsroom data.

## Install a release

With Python 3.11+ and uv, download the wheel and checksums from the [release](https://github.com/kip-claw/daily-bosch/releases/tag/v0.1.0) into an empty directory. With GitHub CLI:

```sh
gh release download v0.1.0 -R kip-claw/daily-bosch -p '*.whl' -p SHA256SUMS
sha256sum --check --ignore-missing SHA256SUMS
uv tool install ./daily_bosch-0.1.0-py3-none-any.whl
daily-bosch demo sample
daily-bosch skill
```

Stop if verification fails. The last command prints the installed `SKILL.md` path. Review it before linking its containing directory into your agent's skills directory. Keep deployment settings separate. For scheduled use, follow the [locked installation and rollback guide](docs/releases.md).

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
