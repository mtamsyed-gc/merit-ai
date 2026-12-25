# How to explain each model to a client

One page per model, for the person who presents a Merit AI figure (SPEC Stream 7, step 8). Each page says what the
model answers, what goes in, how it works in plain words, how to read its figure, how sure it is, what it does not
say, and the questions a client usually asks.

| Model | Page | Spec the page describes |
| --- | --- | --- |
| M1 Trend and projection | [M1.md](M1.md) | MS-M1 0.3 |
| M2 Multivariate relativities | [M2.md](M2.md) | MS-M2 0.5 |
| M3 Credibility blend and the renewal watch list | [M3.md](M3.md) | MS-M3 0.2 |
| M4 Reserve ranges | [M4.md](M4.md) | MS-M4 0.1 |
| M5 Large loss and tail | [M5.md](M5.md) | MS-M5 0.2 |

Status: drafts by Claude, 25 December 2026, for the owner to correct. The specs of M1 and M2 are signed by the owner
(25 December 2026); the others are drafts. No model is released on a real pool, so no figure of these models may be
shown to a client yet. The wording here is the builder's, not an approved client
wording. A test holds each page to its model's spec version: when a spec moves, the page is read again.

Three rules hold for every model:
- **Nothing about another insurer is ever shown.** A client sees its own figures and pooled figures that meet the
  disclosure rule (D-4). Never name, count or hint at who else is in the pool beyond what the pack states.
- **Every figure carries how sure it is**: a confidence badge and a range. Say the range, not only the middle.
- **A model figure reaches a client only inside a pack that passed gates G6 and G7**, peer reviewed.
