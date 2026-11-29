[project]
name = "{{CLI_DIST_NAME}}"
version = "0.1.0"
description = "{{CLI_NAME}}: command line for {{HOST_NAME}}'s REST API"
readme = "README.md"
requires-python = ">=3.12"
dependencies = ["{{REMOTE_DEP}}"]

[project.scripts]
{{CLI_NAME}} = "{{CLI_PACKAGE}}:main"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["{{CLI_PACKAGE}}"]
