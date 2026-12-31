# No Forgejo workflows

This repository's CI is in `.github/workflows/` and runs on GitHub-hosted runners. This
directory exists, without workflows, so that a Forgejo or Gitea host of this repository does
not pick up `.github/workflows/` and run pull requests on its own runners.
