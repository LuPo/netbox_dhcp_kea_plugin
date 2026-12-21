# Contributing

Contributions are welcome, and they are greatly appreciated! Every little bit
helps, and credit will always be given.

We love your input! We want to make contributing to this project as easy and transparent as possible, whether it's:

- Reporting a bug
- Discussing the current state of the code
- Submitting a fix
- Proposing new features
- Becoming a maintainer

## General Tips for Working on GitHub

* Register for a free [GitHub account](https://github.com/signup) if you haven't already.
* You can use [GitHub Markdown](https://docs.github.com/en/get-started/writing-on-github/getting-started-with-writing-and-formatting-on-github/basic-writing-and-formatting-syntax) for formatting text and adding images.
* To help mitigate notification spam, please avoid "bumping" issues with no activity. (To vote an issue up or down, use a :thumbsup: or :thumbsdown: reaction.)
* Please avoid pinging members with `@` unless they've previously expressed interest or involvement with that particular issue.
* Familiarize yourself with [this list of discussion anti-patterns](https://github.com/bradfitz/issue-tracker-behaviors) and make every effort to avoid them.

## Types of Contributions

### Report Bugs

Report bugs at https://github.com/LuPo/netbox_dhcp_kea_plugin/issues.

If you are reporting a bug, please include:

* Your operating system name and version.
* Any details about your local setup that might be helpful in troubleshooting.
* Detailed steps to reproduce the bug.

### Fix Bugs

Look through the GitHub issues for bugs. Anything tagged with "bug" and "help
wanted" is open to whoever wants to implement it.

### Implement Features

Look through the GitHub issues for features. Anything tagged with "enhancement"
and "help wanted" is open to whoever wants to implement it.

### Write Documentation

NetBox DHCP-KEA Plugin could always use more documentation, whether as part of the
official NetBox DHCP-KEA Plugin docs, in docstrings, or even on the web in blog posts,
articles, and such.

### Submit Feedback

The best way to send feedback is to file an issue at https://github.com/LuPo/netbox_dhcp_kea_plugin/issues.

If you are proposing a feature:

* Explain in detail how it would work.
* Keep the scope as narrow as possible, to make it easier to implement.
* Remember that this is a volunteer-driven project, and that contributions
  are welcome :)

## Get Started!

Ready to contribute? Here's how to set up `netbox-dhcp-kea-plugin` for local development.

1. Fork the `netbox_dhcp_kea_plugin` repo on GitHub, and clone your fork:

    ```
    $ git clone git@github.com:your_name_here/netbox_dhcp_kea_plugin.git
    ```

2. Set up a NetBox development environment, as described in [Setting up a Development Environment](https://docs.netbox.dev/en/stable/development/getting-started/). The tests need NetBox's source tree and its requirements, plus PostgreSQL and Redis.

3. Activate NetBox's virtual environment, and install the plugin in editable mode with its test and docs extras (see [Plugins Development](https://docs.netbox.dev/en/stable/plugins/development/)):

    ```
    $ source ~/.venv/netbox/bin/activate
    $ pip install -e ".[test,docs]"
    ```

4. Install the netbox-plugin-dns release that matches your NetBox version, from the compatibility table in the README. The plugin cannot load without it:

    ```
    $ pip install "netbox-plugin-dns~=1.7.0"
    ```

    The tests run with NetBox Branching, which `tests/netbox_configuration.py` enables unless `NETBOX_BRANCHING=off`:

    ```
    $ pip install "netboxlabs-netbox-branching~=1.2.5"
    ```

5. Create a branch for local development:

    ```
    $ git checkout -b name-of-your-bugfix-or-feature
    ```

6. Commit your changes, push your branch to GitHub, and open a pull request through the GitHub website. Open it as a draft while you are still pushing to it: the workflows skip a draft. Mark it ready for review to run them, and from then on they run on every push.

## Running the tests

The tests import NetBox from `NETBOX_PATH`, the `netbox/` directory of your NetBox checkout:

```
$ export NETBOX_PATH=~/netbox/netbox
$ make test                          # whole suite, reusing the test database
$ make test T=tests/test_models.py   # one file, or a node id
$ make test K=test_pool STOP=1       # pytest -k, stop at the first failure
$ make test N=8                      # on 8 workers (pytest-xdist)
$ make test-fresh                    # rebuild the test database first
$ make test-cov                      # with a coverage report in htmlcov/
```

The test database is kept between runs, because building it runs every NetBox migration and takes minutes. Rebuild it with `make test-fresh` after a migration changes, or after switching to a branch whose migrations differ. With `N=`, each worker has a database of its own, which it builds on its first run.

`make test` runs under the `configuration.py` of your NetBox checkout, so every plugin enabled there takes part. `make test-ci` runs the suite the way CI does: under `tests/netbox_configuration.py`, with only netbox-plugin-dns, NetBox Branching and this plugin enabled, in a database of its own (`test_netbox_ci`). It reads the connection from `NETBOX_DB_USER`, `NETBOX_DB_PASSWORD`, `NETBOX_DB_HOST`, `NETBOX_DB_PORT`, `NETBOX_REDIS_HOST`, `NETBOX_REDIS_PORT` and `NETBOX_REDIS_PASSWORD`, which default to user and password `netbox` on `localhost` with no Redis password:

```
$ export NETBOX_REDIS_PASSWORD=...
$ make test-ci
```

CI runs the whole suite twice: without NetBox Branching on Kea 3.0, as most installations run, and with it on Kea 3.2. `NETBOX_BRANCHING=off` runs it without, and the tests that make real branches are skipped. Give that run a database of its own, since one built with NetBox Branching keeps its tables:

```
$ NETBOX_BRANCHING=off make test-ci CI_DB_NAME=netbox_ci_nobranching
```

Some tests check a configuration with Kea itself, using `kea-dhcp4 -T` and `kea-dhcp-ddns -t`. They are marked `kea` and are skipped unless Kea is installed. `make kea-image` builds a container image with Kea, and `make test-kea` runs the marked tests against it:

```
$ make kea-image                     # once: Kea 3.0 in localhost/kea-check:kea-3-0
$ make test-kea                      # the tests marked kea
$ make kea-image test-kea KEA=kea-3-2
```

The image is built with podman, or with docker when `CONTAINER_ENGINE=docker` is set, from `tests/kea/Containerfile`. It installs Kea with `.github/scripts/install-kea.sh`, the script CI uses on its runner. To have other test runs use Kea too, point `KEA_DHCP4` and `KEA_DHCP_DDNS` at the wrappers in `tests/kea/bin/`, or have `kea-dhcp4` and `kea-dhcp-ddns` on `PATH`. `KEA_CHECK_FLAGS` adds flags.

- `tests/test_kea_config_check.py` checks every configuration the demo data renders.
- `tests/test_kea_agreement.py` gives Kea the values the plugin refuses, to show Kea refuses them too, and what the plugin renders in their place, to show Kea accepts it. A rule added to the plugin because "Kea refuses this" belongs there, with the words Kea has for it.

CI runs the marked tests on Kea 3.0 with the rest of the suite, and on Kea 3.2 on their own.

`tests/test_demo_config_snapshot.py` renders the demo data, generated with a fixed seed, and compares it with the files in `tests/snapshots/demo_data/`: one per DHCP server and remote D2 daemon, as their `kea-config` endpoints serve them, with secrets redacted. A change to the rendered configuration fails it with a diff. When the change is intended, rewrite the files and commit them with it, so the pull request shows what the configuration looks like now:

```
$ make snapshots
$ git diff tests/snapshots/
```

`make help` lists every target and variable.

## Building the docs

The documentation site is built with [Zensical](https://zensical.org) from `docs/` and `zensical.toml`:

```
$ make docs          # live preview at http://localhost:8000
$ make docs-check    # strict build that fails on broken links, as CI does on every pull request that is ready for review
```

## Formatting and lint

The code is formatted and linted with [ruff](https://docs.astral.sh/ruff/), at the release `.pre-commit-config.yaml` pins. CI runs those hooks on every file and fails on any change they would make. Install them once to have them run on each commit:

```
$ pip install pre-commit
$ pre-commit install
$ pre-commit run --all-files   # what CI runs
```

Migrations are left as `makemigrations` writes them. `.git-blame-ignore-revs` lists commits that only reformat; `git config blame.ignoreRevsFile .git-blame-ignore-revs` makes `git blame` skip them, as GitHub does.

## Pull Request Guidelines

Before you submit a pull request, check that it meets these guidelines:

1. The pull request should include tests.
2. If the pull request adds functionality, the docs should be updated, and the change described under `Unreleased` in `CHANGELOG.md`.
3. The pull request should work on every NetBox 4.7 release, with Python 3.12 or later. The [tests workflow](https://github.com/LuPo/netbox_dhcp_kea_plugin/actions/workflows/tests.yaml) runs the suite against the latest one; make sure it passes.
4. A model change comes with its migration. The tests workflow fails when `makemigrations --check` finds a change without one.
5. A migration that renames or removes a field, or changes what a field holds, declares `objectchange_migrators` for NetBox Branching. A branch made before the migration keeps change log entries with the old field, and its merge fails on them otherwise. Each one maps a model, such as `netbox_dhcp_kea_plugin.subnet`, to a function that rewrites an entry's `prechange_data` and `postchange_data`; NetBox's own `circuits/migrations/0051_virtualcircuit_group_assignment.py` has one.

## Deploying

A reminder for the maintainers on how to release:

1. Set the new version in `netbox_dhcp_kea_plugin/__init__.py`. `pyproject.toml` reads it from there.
2. Rename the `Unreleased` heading in `CHANGELOG.md` to the version and date.
3. Commit, push `main`, and wait for the tests workflow to pass.
4. Tag that commit with the bare version, and push the tag:

    ```
    $ git tag 0.10.4
    $ git push origin 0.10.4
    ```

    The publish workflow runs the tests again, builds the package and uploads it to PyPI. Then it creates the GitHub release, named after the tag, with the version's changelog section as its notes. It refuses a tag that does not match the package version, or that has no section in `CHANGELOG.md`.

    Push the one tag, never `git push --tags`: every tag pushed starts the workflow, and an old version PyPI does not have yet gets published.
