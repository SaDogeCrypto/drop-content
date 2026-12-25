# drop-content

The weekly shoots the Shootsie app downloads. Public on purpose: everything here is already visible to the app.

Served by GitHub Pages at `https://sadogecrypto.github.io/drop-content/`. **Whatever is on `main` is live.**

| Path | What it is |
| --- | --- |
| `shoots.json` | The live list: which shoot runs when. Until it exists, the app offers the shoot that comes with it. |
| `shoots/<id>/` | One whole package per shoot: `package.json` with its pictures and voices. |
| `staging/` | Test lists. They are online, but only a test build pointed at one reads it. |
| `schema/` | The rules, the checker and the rollback command. |
| `weekly-drop-feed.json` | The old format, for test builds up to build 3. Nothing checks it any more. Leave it alone. |

## Rules

- Run `python schema/validate.py` before you merge anything. It also runs on every pull request. Do not merge a failing one.
- **A published package never changes.** Phones already have it. Give a fixed version a new id.
- Keep at least last week in `shoots.json`. Phones keep it as their backup, and the rollback goes back to it.
- Keep secrets, pipeline code and drafts out of this repo. It is public. So is a package that no list mentions yet.

You need Python 3 and `pip install jsonschema`.

## Add a shoot

1. Put the package in `shoots/<id>/`. The folder name is the package's `id`.
2. Add it to `shoots.json`:

```json
{
  "format": 2,
  "updatedAt": "2027-01-07T12:00:00Z",
  "blocked": [],
  "shoots": [
    {
      "id": "sugar-rush",
      "startsAt": "2027-01-08T00:00:00Z",
      "endsAt": "2027-01-15T00:00:00Z",
      "package": "https://sadogecrypto.github.io/drop-content/shoots/sugar-rush/package.json",
      "sha256": "the fingerprint of package.json",
      "needsApp": "1.0"
    }
  ]
}
```

3. Run the checker. If the fingerprint is wrong, it prints the right one.

Dates must end in `Z` (UTC) and must not overlap. A gap is allowed, but the checker warns about it, because the app then says there is no shoot.

## What is checked

- **Package:** the recipe turns into an exact video with nothing to guess, every file is there with the right size and fingerprint, nothing extra is in the folder, no picture carries hidden details such as a name or place, and it is under 80 MB.
- **List:** dates, overlaps, gaps, addresses and fingerprints.
- **Changes:** a package that is already on `main` has not been edited.

## Pull a shoot, or require an update

Both go in `shoots.json`. The app picks them up the next time it loads the list, and keeps them for offline use.

- `"blocked": ["sugar-rush"]` stops the app offering a shoot, including its saved copy. People get their last good shoot instead.
- `"minAppVersion": "1.1"` locks older versions behind an update screen. Only set it once that version is live in the App Store, or people have nothing to update to.
- `needsApp` on one shoot is gentler: older versions skip that shoot and offer an earlier one.

## Roll back to last week

If this week's shoot is bad, one command brings back the one before it:

```
python schema/rollback.py --pr
```

It opens a pull request. **Merging it publishes the rollback.** Run it from an up-to-date `main`; it needs the `gh` command line tool.

- The earlier package comes back unchanged, on the bad one's dates.
- The bad shoot is added to `blocked`, so phones stop offering their saved copy too. A fixed version needs a new id.
- Upcoming shoots and `minAppVersion` are left alone.
- Leave out `--pr` to try it on your copy only. Add `--to ID` to pick an older shoot.
- Nothing changes if the earlier package no longer passes the checks.
