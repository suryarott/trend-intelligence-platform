# Codex Project Guide

This repository contains the Trend Intelligence Platform and may include multiple products or services. Treat each product as an independent area until the repository structure and its documentation show otherwise.

## Before making changes

- Read the root `README` and inspect the relevant product's documentation, source, and package or build configuration.
- Follow the nearest `AGENTS.md` instructions for the files being changed.
- Identify the product's existing conventions and use its configured package manager and scripts. Do not assume a framework, command, or shared architecture.
- Keep changes scoped to the requested product and preserve existing behavior outside that scope.

## Safety and quality

- Never commit secrets, credentials, or populated local environment files. Use documented example configuration when available.
- Avoid editing generated output, dependency directories, or build artifacts unless the task specifically requires it.
- Before reporting completion, summarize the files changed and any checks actually run. Do not claim checks passed unless they were run successfully.
