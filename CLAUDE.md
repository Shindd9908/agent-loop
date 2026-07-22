# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Status

This is a fresh Python project scaffolded from the PyCharm default template. As of now it contains only a placeholder `main.py` and no dependencies, tests, or committed history. Expect to establish the real structure (packages, dependency management, tests) as the project grows.

## Environment

- Python 3.14 (CPython), managed via a local virtualenv in `.venv/`.
- Activate the venv before running anything: `source .venv/bin/activate`

## Commands

- Run the entry point: `python main.py`

There is no dependency manifest, test suite, or linter configured yet. When adding one, prefer wiring it into this file so future runs know the canonical commands (e.g. how to install deps, run all tests, and run a single test).
