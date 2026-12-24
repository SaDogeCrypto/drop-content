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

## Add a pose to the feed

The app does not read these yet. Until it does, keep them in `staging/`: current builds skip any drop that uses one.

Put the files in `shots/`, define the pose in the feed's top-level `shots`, then list its id in a drop's `shotIDs`. Built-in and feed poses can be mixed.

```json
"shots": {
  "power_stance": {
    "name": "Power Stance",
    "cue": "Feet apart, hands on hips",
    "text": "Power stance",
    "imageURL": "https://sadogecrypto.github.io/drop-content/shots/power_stance.jpg",
    "audioURL": "https://sadogecrypto.github.io/drop-content/shots/power_stance.mp3",
    "framing": "full_body"
  }
}
```

- `cue` is the spoken line. The phone speaks it when there is no `audioURL`, or when that file cannot load.
- `audioURL` is optional (mp3 or m4a). `imageURL` is required (jpg or png, portrait 1080x1920).
- `text` is what shows on screen.
- `framing` is `close_up` or `full_body`.
- To change a picture or voice line, add it under a new file name and update the URL. Phones keep the files they already have and never check them for changes.
- The id must not match a built-in shot. The check fails if a file is missing from `shots/`.

## Update the shot and template lists

`schema/builtin-shots.json` and `schema/outputs.json` mirror `AtomicShotLibrary.swift` and `OutputTemplateLibrary.swift` in the app. Update them in the same change that adds a shot or template to the app.
