# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

All repository rules, commands and architecture are in AGENTS.md (shared with other AI agents):

@AGENTS.md

## Claude Code specifics

- Restart Claude Code after installing or updating the plugin `atlas`; nothing applies before.
- Test it locally with `claude plugin marketplace add "$PWD" --scope local`, then remove the
  registration with `claude plugin marketplace remove okf-atlas`.
