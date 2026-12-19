---
title: Git workflow
type: note
permalink: acme/conventions/git-workflow
tags: [acme, conventions]
---

# Git workflow

- Trunk-based work: short branches from `main`, named `feat/<ticket>-<short-name>` or `fix/<ticket>-<short-name>`.
- A pull request needs one approval and a green CI. Merge with squash. The title names the ticket.
- Commit messages follow Conventional Commits.
- Nobody pushes to `main` directly. Only the mobile app uses release tags.
