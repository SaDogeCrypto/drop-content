# drop-content

The weekly feed the Drop app downloads. Public on purpose: everything here is already visible to the app.

Served by GitHub Pages at `https://sadogecrypto.github.io/drop-content/weekly-drop-feed.json`.

| Path | What it is |
| --- | --- |
| `weekly-drop-feed.json` | The live feed. Whatever is on `main` is what the app gets. |
| `staging/` | Feeds being prepared. Validated on every pull request, never served to the app. |
| `archive/` | Past feeds, one file per week. The designer reads these so shoots do not repeat. |
| `shots/` | Server-defined shots (images and voice lines). Empty until the app reads them. |
| `schema/` | The schema, the built-in shot list, the template list and the validator. |

## Rules

- Never edit `weekly-drop-feed.json` without running `python schema/validate_feed.py weekly-drop-feed.json`. The app rejects the whole feed if one drop is invalid.
- The check runs automatically on pull requests. Do not merge a failing one.
- `bpm` must be a whole number. `beats` are seconds from the start of the sound and must increase.
- Keep secrets, pipeline code and drafts out of this repo. It is public.

## Update the shot and template lists

`schema/builtin-shots.json` and `schema/outputs.json` mirror `AtomicShotLibrary.swift` and `OutputTemplateLibrary.swift` in the app. Update them in the same change that adds a shot or template to the app.
