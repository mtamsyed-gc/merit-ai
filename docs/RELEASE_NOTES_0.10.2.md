# Merit AI 0.10.2 (25 December 2026)

Documentation only: the one-page note per model that the plan asks for (Stream 7, step 8: "a one-page 'how to
explain this to a client' note per model"). No code, rule, figure or gate changed.

## New
- `docs/explain/M1.md` to `M5.md`, with `docs/explain/README.md`: for each model, in plain words, what it answers,
  what goes in, how it works, how to read its figure (with a made-up example), how sure it is, what it does not say,
  the questions a client usually asks, and what not to say.
- The page lists them under Help, Guides.
- `tests/test_ui.py` holds each note to its model's spec version: when a spec moves, the note must be read again.

## Status
Drafts by the builder for the owner to correct. No spec is signed and no model is released, so no figure of these
models may be shown to a client yet, and the wording is not an approved client wording.
