# {{CLI_NAME}}

Command line for {{HOST_NAME}}'s REST API, built on `simple_module_remote`.

## Install

In this checkout (after `make install`):

```bash
{{CLI_RUN_CMD}}
```

As a standalone tool on your machine:

```bash
uv tool install ./cli
```

## First run

```bash
{{CLI_NAME}} env use local
{{CLI_NAME}} login
{{CLI_NAME}} whoami
{{CLI_NAME}} doctor
```

If multi-tenancy (`SM_MULTI_TENANT=true`) is enabled, create or switch to an
organisation in the web UI before minting your first API token.

## Refreshing the bundled schema

After changing API routes or modules, regenerate and commit the bundled schema:

```bash
make cli-schema
```
